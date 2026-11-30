#!/usr/bin/env python3
"""
Simulated DCGM-style GPU / NVLink exporter for Kubernetes nodes WITHOUT any GPU.

Modes
-----
http (default) : serve Prometheus exposition on ${LISTEN_ADDR}:${LISTEN_PORT}/metrics
file           : if TEXTFILE_DIR is set, atomically rewrite ${TEXTFILE_DIR}/${TEXTFILE_NAME}
                 in a loop -> feed node_exporter --collector.textfile.directory=...

Pure standard library (no pip install needed on the node).

Everything that a dashboard talks about lives in four places near the top of this
file, so you can rename anything to match your panel expectations in ONE place:
  METRICS          - GPU / host metric names + types + help text
  NVLINK_METRICS   - NVLink metric names + types + help text
  BASE_LABELS      - the label set attached to every GPU series (Hostname/gpu/UUID/
                     modelName/... plus pod attribution and compatibility aliases)
  MODEL_* defaults - fake hardware limits (clocks, framebuffer size, power limit,
                     NVLink link count / bandwidth)
"""

import os
import random
import signal
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def env(name, default):
    val = os.environ.get(name)
    return default if val is None or val == "" else val


def env_num(name, default, cast=float):
    raw = env(name, default)
    try:
        return cast(raw)
    except (TypeError, ValueError):
        sys.stderr.write("bad number for %s=%r, using default %r\n" % (name, raw, default))
        return cast(default)


def clamp(value, lo, hi):
    return lo if value < lo else (hi if value > hi else value)


def walk(rng, current, step, lo, hi):
    """Random walk with clamping - keeps series smooth instead of white noise."""
    return clamp(current + rng.uniform(-step, step), lo, hi)


def move_toward(rng, current, target, pull, lo, hi):
    """Move a fraction of the way toward a target, plus a little noise."""
    return clamp(current + (target - current) * pull + rng.uniform(-1.0, 1.0), lo, hi)


def esc(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def fmt(value):
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    return "%.3f" % value


def crc32(text):
    import zlib

    return zlib.crc32(text.encode("utf-8")) & 0xFFFFFFFF


# ---------------------------------------------------------------------------
# configuration
# ---------------------------------------------------------------------------

LISTEN_ADDR = env("LISTEN_ADDR", "0.0.0.0")
LISTEN_PORT = int(env_num("LISTEN_PORT", 9101, int))
INTERVAL = max(1.0, env_num("INTERVAL", 10, float))

# Hostname label: in Kubernetes we pass the node name via the downward API.
HOSTNAME = env("HOSTNAME", socket.gethostname())
SHORT_HOSTNAME = HOSTNAME.split(".")[0]

MODEL_NAME = env("MODEL_NAME", "NVIDIA A100-SXM4-80GB")
DRIVER_VERSION = env("DRIVER_VERSION", "550.90.07")
DCGM_VERSION = env("DCGM_VERSION", "3.3.9")

# Fake hardware limits (A100-SXM4-80GB-ish defaults).
MODEL_SM_CLOCK_MAX = int(env_num("MODEL_SM_CLOCK_MAX", 1410, int))     # MHz
MODEL_MEM_CLOCK_MAX = int(env_num("MODEL_MEM_CLOCK_MAX", 1593, int))    # MHz
MODEL_FB_TOTAL_MIB = int(env_num("MODEL_FB_TOTAL_MIB", 81920, int))     # MiB
MODEL_BAR1_TOTAL_MIB = int(env_num("MODEL_BAR1_TOTAL_MIB", 81920, int))  # MiB
MODEL_POWER_LIMIT_W = int(env_num("MODEL_POWER_LIMIT_W", 400, int))      # W
MODEL_THERMAL_LIMIT_C = int(env_num("MODEL_THERMAL_LIMIT_C", 85, int))   # C

# NVLink: A100 SXM has 12 NVLink links; set NVLINK_LINKS=0 to drop NVLink metrics.
NVLINK_LINKS = int(env_num("NVLINK_LINKS", 12, int))
NVLINK_GBPS_PER_LINK = env_num("NVLINK_GBPS_PER_LINK", 600, float)

SIM_EVENTS = env("SIM_EVENTS", "true").lower() in ("1", "true", "yes", "on")
XID_PROB = env_num("XID_PROB", 0.004)                 # per GPU per interval
NVLINK_ERR_PROB = env_num("NVLINK_ERR_PROB", 0.01)    # per link per interval

# GPU count: an integer, or "auto" to derive a plausible heterogeneous count.
GPU_COUNT_SPEC = env("GPU_COUNT", "4")

TEXTFILE_DIR = env("TEXTFILE_DIR", "")
TEXTFILE_NAME = env("TEXTFILE_NAME", "gpu-sim.prom")

# Pod attribution reported by the real exporter (it derives it from the process
# -> GPU mapping). Here we invent it, and Prometheus additionally attaches the
# real exporter pod's own namespace/pod/service labels during relabeling.
FAKE_CONSUMER_NAMESPACE = env("FAKE_CONSUMER_NAMESPACE", "default")
FAKE_CONSUMER_POD_PREFIX = env("FAKE_CONSUMER_POD_PREFIX", "gpu-workload")
FAKE_CONSUMER_CONTAINER = env("FAKE_CONSUMER_CONTAINER", "main")

# The label set attached to every per-GPU series. Aliases exist on purpose so
# both dcgm-exporter label generations work against community Grafana dashboards
# without editing the dashboard JSON:
#   3.x  : Hostname / PodName / NamespaceName / ContainerName (+ exported_* to
#          dodge Prometheus' automatic pod/namespace/container labels)
#   4.9+ : hostname (lower case) / pod / namespace / container
#          (internal/pkg/transformation/const.go: podAttribute="pod",
#           namespaceAttribute="namespace", containerAttribute="container";
#           -o/--use-old-namespace switches them to pod_name/pod_namespace/
#           container_name -- it renames those three labels only, never the
#           metric names). internal/pkg/metriclabels/labels.go lists "hostname"
#           and "modelName" as built-in GPU labels.
# All of these are constant per pod, so the aliases add no series cardinality.
BASE_LABELS = {
    "Hostname": HOSTNAME,
    "hostname": HOSTNAME,
    "ShortHostname": SHORT_HOSTNAME,
    "UUID": "",  # filled per GPU
    "gpu": "",   # filled per GPU
    "DCGM_FI_DRIVER_VERSION": DRIVER_VERSION,
    "DCGM_FI_SYSTEM_DRIVER_VERSION": DRIVER_VERSION,
    "modelName": MODEL_NAME,
    "DCGM_FI_DEV_GPU_NAME": MODEL_NAME,
    "NamespaceName": FAKE_CONSUMER_NAMESPACE,
    "namespace": FAKE_CONSUMER_NAMESPACE,
    "PodName": "",               # filled per GPU
    "pod": "",                   # filled per GPU
    "ContainerName": FAKE_CONSUMER_CONTAINER,
    "container": FAKE_CONSUMER_CONTAINER,
    "exported_namespace": FAKE_CONSUMER_NAMESPACE,
    "exported_pod": "",          # filled per GPU
    "exported_container": FAKE_CONSUMER_CONTAINER,
}

# ---------------------------------------------------------------------------
# metric catalog: (name, type, help)
# ---------------------------------------------------------------------------

METRICS = [
    ("DCGM_FI_DEV_GPU_UTIL", "gauge", "GPU utilization (%)"),
    ("DCGM_FI_DEV_MEM_COPY_UTIL", "gauge", "GPU memory copy utilization (%)"),
    ("DCGM_FI_DEV_ENC_UTIL", "gauge", "GPU encoder utilization (%)"),
    ("DCGM_FI_DEV_DEC_UTIL", "gauge", "GPU decoder utilization (%)"),
    ("DCGM_FI_DEV_GPU_TEMP", "gauge", "GPU temperature (C)"),
    ("DCGM_FI_DEV_MEMORY_TEMP", "gauge", "GPU memory temperature (C)"),
    ("DCGM_FI_DEV_POWER_USAGE", "gauge", "GPU power usage (W)"),
    ("DCGM_FI_DEV_POWER_LIMIT", "gauge", "GPU power limit (W)"),
    ("DCGM_FI_DEV_SM_CLOCK", "gauge", "SM clock (MHz)"),
    ("DCGM_FI_DEV_MEM_CLOCK", "gauge", "Memory clock (MHz)"),
    ("DCGM_FI_DEV_FAN_SPEED", "gauge", "Fan speed (%)"),
    ("DCGM_FI_DEV_FB_TOTAL", "gauge", "Framebuffer total (MiB)"),
    ("DCGM_FI_DEV_FB_USED", "gauge", "Framebuffer used (MiB)"),
    ("DCGM_FI_DEV_FB_FREE", "gauge", "Framebuffer free (MiB)"),
    ("DCGM_FI_DEV_BAR1_TOTAL", "gauge", "BAR1 total (MiB)"),
    ("DCGM_FI_DEV_BAR1_USED", "gauge", "BAR1 used (MiB)"),
    ("DCGM_FI_DEV_BAR1_FREE", "gauge", "BAR1 free (MiB)"),
    ("DCGM_FI_DEV_XID_ERRORS", "gauge", "Last XID error code (0 = none)"),
    ("DCGM_FI_DEV_ECC_SBE_VOL_TOTAL", "gauge", "Volatile single-bit ECC errors"),
    ("DCGM_FI_DEV_ECC_DBE_VOL_TOTAL", "gauge", "Volatile double-bit ECC errors"),
    ("DCGM_FI_DEV_ECC_SBE_AGG_TOTAL", "gauge", "Aggregate single-bit ECC errors"),
    ("DCGM_FI_DEV_ECC_DBE_AGG_TOTAL", "gauge", "Aggregate double-bit ECC errors"),
    ("DCGM_FI_DEV_CORRECTABLE_REMAPPED_ROWS", "gauge", "Correctable remapped rows"),
    ("DCGM_FI_DEV_UNCORRECTABLE_REMAPPED_ROWS", "gauge", "Uncorrectable remapped rows"),
    ("DCGM_FI_DEV_ROW_REMAP_PENDING", "gauge", "Row remap pending (0/1)"),
    ("DCGM_FI_DEV_ROW_REMAP_FAILURE", "gauge", "Row remap failure (0/1)"),
    ("DCGM_FI_DEV_PCIE_REPLAY_COUNTER", "counter", "PCIe replay counter"),
    ("DCGM_FI_DEV_GPU_COUNT", "gauge", "Number of GPUs visible on this host"),
    ("DCGM_FI_DRIVER_VERSION", "gauge", "Driver / DCGM version as labels (value 1)"),
    ("GPU_SIM_INFO", "gauge", "Simulated exporter metadata (value 1, not a DCGM field)"),
    # Exporter-derived counters (DCGM_EXP_*): these are NOT DCGM fields, they are the
    # exporter's own state derived from the DCGM_FI_* fields above. Verbatim from the
    # dcgm-exporter README (4.6.0-4.8.3 body, recovered from the 4.8.4 release patch):
    #   "DCGM_EXP_XID_ERRORS_TOTAL, counter, cumulative XID errors observed since exporter start"
    #   "DCGM_EXP_CLOCK_EVENTS_TOTAL, counter, cumulative clock events observed since exporter start (edge-counted)"
    #   "`DCGM_EXP_XID_ERRORS_COUNT` and `DCGM_EXP_CLOCK_EVENTS_COUNT` report events observed
    #    during the last collection window."
    #   "`DCGM_EXP_XID_ERRORS_TOTAL` watches `DCGM_FI_DEV_XID_ERRORS` and emits a separate
    #    series for each observed `xid` label. XID value `0` is treated as no error and is not counted."
    #   "These counters are commented out in the default CSV."
    # The _TOTAL families are monotonic since process start and reset on restart / hot
    # reload, which is exactly what increase()/rate() wants. The label names `xid` and
    # `clock_event` are taken from the README quote; the *values* of `clock_event` are
    # my own naming (see CLOCK_EVENT_NAMES) because DCGM's own spelling is unverified.
    ("DCGM_EXP_XID_ERRORS_TOTAL", "counter", "XID errors observed since exporter start (per xid label)"),
    ("DCGM_EXP_XID_ERRORS_COUNT", "gauge", "XID errors observed during the last collection window"),
    ("DCGM_EXP_CLOCK_EVENTS_TOTAL", "counter", "Clock throttle activations since exporter start (per clock_event label)"),
    ("DCGM_EXP_CLOCK_EVENTS_COUNT", "gauge", "Clock throttle activations observed during the last collection window"),
]

NVLINK_METRICS = [
    ("DCGM_FI_DEV_NVLINK_COUNT_TX_BYTES", "counter", "NVLink TX bytes"),
    ("DCGM_FI_DEV_NVLINK_COUNT_RX_BYTES", "counter", "NVLink RX bytes"),
    ("DCGM_FI_DEV_NVLINK_BANDWIDTH_TOTAL", "gauge", "NVLink current bandwidth (MB/s)"),
    ("DCGM_FI_DEV_NVLINK_CRC_FLIT_ERROR_COUNT_TOTAL", "counter", "NVLink CRC flit errors"),
    ("DCGM_FI_DEV_NVLINK_CRC_DATA_ERROR_COUNT_TOTAL", "counter", "NVLink CRC data errors"),
    ("DCGM_FI_DEV_NVLINK_REPLAY_ERROR_COUNT_TOTAL", "counter", "NVLink replay errors"),
    ("DCGM_FI_DEV_NVLINK_RECOVERY_ERROR_COUNT_TOTAL", "counter", "NVLink recovery errors"),
    ("DCGM_FI_DEV_NVLINK_FAILED_RECOVERY_ERROR_COUNT_TOTAL", "counter", "NVLink failed recoveries"),
    # Same two byte streams under the 4.9-generation names, verbatim from
    # tests/k8s/nvlink_fabric_contract_test.go (nvlinkFabricLinkFamilies and that
    # scenario's customMetrics rows):
    #   "DCGM_FI_DEV_NVLINK_TX_BYTES_TOTAL, counter, NVLink transmitted bytes."
    #   "DCGM_FI_DEV_NVLINK_RX_BYTES_TOTAL, counter, NVLink received bytes."
    #   "DCGM_FI_PROF_NVLINK_TX_BYTES, gauge, NVLink transmit bytes per second."
    #   "DCGM_FI_PROF_NVLINK_RX_BYTES, gauge, NVLink receive bytes per second."
    # Emitting both generations lets this one simulator feed both the 3.x-name
    # dashboard and NVIDIA's current one. Caveats from the same comment block: the
    # PROF pair needs DCGM profiling support, and "DCGM documents the byte totals as
    # NVLink 5 only".
    ("DCGM_FI_DEV_NVLINK_TX_BYTES_TOTAL", "counter", "NVLink transmitted bytes"),
    ("DCGM_FI_DEV_NVLINK_RX_BYTES_TOTAL", "counter", "NVLink received bytes"),
    ("DCGM_FI_PROF_NVLINK_TX_BYTES", "gauge", "NVLink transmit bytes per second"),
    ("DCGM_FI_PROF_NVLINK_RX_BYTES", "gauge", "NVLink receive bytes per second"),
]

# Same values under the DCGM 4.7 / dcgm-exporter 4.9.0 names. In the 4.9.0 release
# the whole default CSV was renamed to unit-suffixed names (verified line by line
# from the 4.9.0 release commit's diff of etc/default-counters.csv):
#   GPU_UTIL -> GPU_UTIL_RATIO          (percent  -> ratio,   x0.01)
#   SM_CLOCK -> SM_CLOCK_HERTZ          (MHz      -> hertz,   x1e6)
#   FB_USED  -> FB_USED_BYTES           (MiB      -> bytes,   x1048576)
#   GPU_TEMP -> GPU_TEMP_CELSIUS        (unit already C, x1)
#   XID_ERRORS -> XID_ERROR             (singular; the chart's own README says the
#                                        alert patterns match BOTH spellings)
# The code-level names of these conversions are in internal/pkg/signalcatalog/types.go:
#   ConversionPercentToRatio "percent-to-ratio", ConversionMegahertzToHertz
#   "megahertz-to-hertz", ConversionMebibytesToBytes "mebibytes-to-bytes",
#   ConversionIdentity "identity".
# help text below is copied verbatim from 4.9.0's etc/default-counters.csv unless the
# row is commented out there, in which case the name is still valid but the help is ours.
METRICS_49 = [
    ("DCGM_FI_DEV_GPU_UTIL_RATIO", "gauge", "GPU utilization as a ratio."),
    ("DCGM_FI_DEV_MEMORY_UTIL_RATIO", "gauge", "Memory utilization as a ratio."),
    ("DCGM_FI_DEV_ENC_UTIL_RATIO", "gauge", "Encoder utilization as a ratio."),
    ("DCGM_FI_DEV_DEC_UTIL_RATIO", "gauge", "Decoder utilization as a ratio."),
    ("DCGM_FI_DEV_GPU_TEMP_CELSIUS", "gauge", "GPU temperature (in C)."),
    ("DCGM_FI_DEV_MEMORY_TEMP_CELSIUS", "gauge", "Memory temperature (in C)."),
    ("DCGM_FI_DEV_BOARD_POWER_WATTS", "gauge", "Power draw (in W)."),
    ("DCGM_FI_DEV_BOARD_POWER_LIMIT_REQUESTED_WATTS", "gauge", "Configured board power limit (in W)."),
    ("DCGM_FI_DEV_SM_CLOCK_HERTZ", "gauge", "SM clock frequency in hertz."),
    ("DCGM_FI_DEV_MEMORY_CLOCK_HERTZ", "gauge", "Memory clock frequency in hertz."),
    ("DCGM_FI_DEV_FAN_SPEED_RATIO", "gauge", "Fan speed as a ratio of its maximum speed."),
    ("DCGM_FI_DEV_FB_CAPACITY_BYTES", "gauge", "Total framebuffer capacity in bytes."),
    ("DCGM_FI_DEV_FB_FREE_BYTES", "gauge", "Free framebuffer memory in bytes."),
    ("DCGM_FI_DEV_FB_USED_BYTES", "gauge", "Used framebuffer memory in bytes."),
    ("DCGM_FI_DEV_BAR1_CAPACITY_BYTES", "gauge", "BAR1 total capacity in bytes (simulated help text)."),
    ("DCGM_FI_DEV_BAR1_USED_BYTES", "gauge", "BAR1 used in bytes (simulated help text)."),
    ("DCGM_FI_DEV_BAR1_FREE_BYTES", "gauge", "BAR1 free in bytes (simulated help text)."),
    ("DCGM_FI_DEV_XID_ERROR", "gauge", "Value of the last XID error encountered."),
    ("DCGM_FI_DEV_ROW_REMAP_UNCORRECTABLE_TOTAL", "counter", "Number of remapped rows for uncorrectable errors"),
    ("DCGM_FI_DEV_ROW_REMAP_CORRECTABLE_TOTAL", "counter", "Number of remapped rows for correctable errors"),
    ("DCGM_FI_DEV_ROW_REMAP_FAILED", "gauge", "Whether remapping of rows has failed"),
    ("DCGM_FI_DEV_PCIE_REPLAY_TOTAL", "counter", "Total number of PCIe retries."),
    # 4.9.0 renamed the static driver row into the DCGM_FI_SYSTEM_* namespace and spells it
    # "label" in its CSV (labels are attached to the other metrics). We have no other
    # host-scoped family to hang it on, so it is exposed here as a valueless host gauge;
    # the same information is available as the DCGM_VERSION label on every host-level series.
    ("DCGM_FI_SYSTEM_DRIVER_VERSION", "gauge", "Driver Version"),
]

# name, source 3.x family, scale factor
RENAMES_49 = [
    ("DCGM_FI_DEV_GPU_UTIL_RATIO", "DCGM_FI_DEV_GPU_UTIL", 0.01),
    ("DCGM_FI_DEV_MEMORY_UTIL_RATIO", "DCGM_FI_DEV_MEM_COPY_UTIL", 0.01),
    ("DCGM_FI_DEV_ENC_UTIL_RATIO", "DCGM_FI_DEV_ENC_UTIL", 0.01),
    ("DCGM_FI_DEV_DEC_UTIL_RATIO", "DCGM_FI_DEV_DEC_UTIL", 0.01),
    ("DCGM_FI_DEV_GPU_TEMP_CELSIUS", "DCGM_FI_DEV_GPU_TEMP", 1.0),
    ("DCGM_FI_DEV_MEMORY_TEMP_CELSIUS", "DCGM_FI_DEV_MEMORY_TEMP", 1.0),
    ("DCGM_FI_DEV_BOARD_POWER_WATTS", "DCGM_FI_DEV_POWER_USAGE", 1.0),
    ("DCGM_FI_DEV_BOARD_POWER_LIMIT_REQUESTED_WATTS", "DCGM_FI_DEV_POWER_LIMIT", 1.0),
    ("DCGM_FI_DEV_SM_CLOCK_HERTZ", "DCGM_FI_DEV_SM_CLOCK", 1.0e6),
    ("DCGM_FI_DEV_MEMORY_CLOCK_HERTZ", "DCGM_FI_DEV_MEM_CLOCK", 1.0e6),
    ("DCGM_FI_DEV_FAN_SPEED_RATIO", "DCGM_FI_DEV_FAN_SPEED", 0.01),
    ("DCGM_FI_DEV_FB_CAPACITY_BYTES", "DCGM_FI_DEV_FB_TOTAL", 1048576.0),
    ("DCGM_FI_DEV_FB_FREE_BYTES", "DCGM_FI_DEV_FB_FREE", 1048576.0),
    ("DCGM_FI_DEV_FB_USED_BYTES", "DCGM_FI_DEV_FB_USED", 1048576.0),
    ("DCGM_FI_DEV_BAR1_CAPACITY_BYTES", "DCGM_FI_DEV_BAR1_TOTAL", 1048576.0),
    ("DCGM_FI_DEV_BAR1_USED_BYTES", "DCGM_FI_DEV_BAR1_USED", 1048576.0),
    ("DCGM_FI_DEV_BAR1_FREE_BYTES", "DCGM_FI_DEV_BAR1_FREE", 1048576.0),
    ("DCGM_FI_DEV_XID_ERROR", "DCGM_FI_DEV_XID_ERRORS", 1.0),
    ("DCGM_FI_DEV_ROW_REMAP_UNCORRECTABLE_TOTAL", "DCGM_FI_DEV_UNCORRECTABLE_REMAPPED_ROWS", 1.0),
    ("DCGM_FI_DEV_ROW_REMAP_CORRECTABLE_TOTAL", "DCGM_FI_DEV_CORRECTABLE_REMAPPED_ROWS", 1.0),
    ("DCGM_FI_DEV_ROW_REMAP_FAILED", "DCGM_FI_DEV_ROW_REMAP_FAILURE", 1.0),
    ("DCGM_FI_DEV_PCIE_REPLAY_TOTAL", "DCGM_FI_DEV_PCIE_REPLAY_COUNTER", 1.0),
]

NVLINK_METRICS_49 = [
    ("DCGM_FI_DEV_NVLINK_THROUGHPUT_BYTES_PER_SECOND", "gauge",
     "Total NVLink throughput across all lanes in bytes per second."),
    # 4.9.0 drops COUNT from these names (verbatim in
    # tests/host/testdata/latest-value-batching-counters.csv).
    ("DCGM_FI_DEV_NVLINK_CRC_FLIT_ERROR_TOTAL", "counter", "Total number of NVLink CRC flit errors."),
    ("DCGM_FI_DEV_NVLINK_CRC_DATA_ERROR_TOTAL", "counter", "Total number of NVLink CRC data errors."),
    ("DCGM_FI_DEV_NVLINK_REPLAY_ERROR_TOTAL", "counter", "Total number of NVLink replay errors."),
    ("DCGM_FI_DEV_NVLINK_RECOVERY_ERROR_TOTAL", "counter", "Total number of NVLink recovery errors."),
]
# 4.9.0 still spells individual lanes inside the metric name (rows 113-130 of its
# default-counters.csv, all commented out): DCGM_FI_DEV_NVLINK_THROUGHPUT_L<n>_BYTES_PER_SECOND.
NVLINK_METRICS_49 += [
    ("DCGM_FI_DEV_NVLINK_THROUGHPUT_L%d_BYTES_PER_SECOND" % n, "gauge",
     "NVLink lane %d throughput in bytes per second." % n)
    for n in range(18)
]

CATALOG = METRICS + METRICS_49 + NVLINK_METRICS + NVLINK_METRICS_49
METRIC_TYPES = dict((name, typ) for name, typ, _ in CATALOG)
METRIC_HELP = dict((name, help_text) for name, _, help_text in CATALOG)
METRIC_ORDER = [name for name, _, _ in CATALOG]

XID_CODES = (63, 64, 48, 79, 94, 95, 13)

# clock_event label values for DCGM_EXP_CLOCK_EVENTS_TOTAL. UNVERIFIED against DCGM:
# DCGM_FI_DEV_CLOCKS_EVENT_REASONS is a bitmask and I have not seen how the real
# exporter spells the per-reason label value. These three are the usual NVML /
# nvidia-smi throttle-reason names, snake-cased; rename them here if you have a real
# GPU to compare against.
CLOCK_EVENT_NAMES = ("SW_POWER_CAP", "HW_THERMAL_SLOWDOWN", "HW_POWER_BRAKE")


# ---------------------------------------------------------------------------
# simulated state
# ---------------------------------------------------------------------------


def gpu_count():
    if GPU_COUNT_SPEC.strip().lower() == "auto":
        return 2 + int(crc32(HOSTNAME) % 7)  # 2..8 GPUs, stable per host name
    try:
        return max(1, int(GPU_COUNT_SPEC))
    except ValueError:
        sys.stderr.write("bad GPU_COUNT=%r, using 4\n" % GPU_COUNT_SPEC)
        return 4


def gpu_uuid(rng, index):
    hexchars = "0123456789abcdef"
    body = "".join(rng.choice(hexchars) for _ in range(12))
    return "GPU-%s-%s-%s" % (body[:8], body[8:10], body[10:12])


class Gpu(object):
    def __init__(self, index):
        self.index = index
        self.rng = random.Random("%s-gpu-%d" % (HOSTNAME, index))
        rng = self.rng
        self.util = rng.uniform(10.0, 70.0)
        self.mem_copy_util = rng.uniform(5.0, 60.0)
        self.enc_util = rng.uniform(0.0, 30.0)
        self.dec_util = rng.uniform(0.0, 30.0)
        self.gpu_temp = 35.0 + 0.45 * self.util
        self.mem_temp = 33.0 + 0.5 * self.util
        self.power = 0.25 * MODEL_POWER_LIMIT_W + 0.5 * MODEL_POWER_LIMIT_W * self.util / 100.0
        self.fan = clamp(20.0 + 0.5 * self.gpu_temp, 15.0, 100.0)
        self.sm_clock = MODEL_SM_CLOCK_MAX
        self.mem_clock = MODEL_MEM_CLOCK_MAX
        self.fb_used = rng.uniform(0.1, 0.6) * MODEL_FB_TOTAL_MIB
        self.bar1_used = self.fb_used
        self.ecc_sbe_vol = int(rng.uniform(0, 40))
        self.ecc_dbe_vol = 0
        self.ecc_sbe_agg = self.ecc_sbe_vol + int(rng.uniform(0, 2000))
        self.ecc_dbe_agg = int(rng.uniform(0, 2))
        self.correctable_rows = int(rng.uniform(0, 3))
        self.uncorrectable_rows = 0
        self.remap_pending = 0
        self.remap_failure = 0
        self.xid = 0
        self.xid_hold = 0
        # Exporter-derived state (see the DCGM_EXP_* comment block in METRICS).
        self.xid_totals = {}
        self.clock_totals = {}
        self.xid_window = 0
        self.clock_window = 0
        # None = collector has not run yet; the first step initializes active reasons
        # without counting them, matching the README's "a reason that is already active
        # when the collector starts initializes the collector state without adding".
        self.throttle_active = None
        self.pcie_replay = int(rng.uniform(0, 20))
        # Fixed once at construction: a UUID that changed per scrape would fork new
        # series every time and break rate()/increase() continuity.
        self.uuid = gpu_uuid(rng, index)
        self.nvlink = []
        for link in range(NVLINK_LINKS):
            self.nvlink.append({
                "tx": 0,
                "rx": 0,
                "bw": 0.0,
                "tx_rate": 0.0,
                "rx_rate": 0.0,
                "crc_flit": 0,
                "crc_data": 0,
                "replay": 0,
                "recovery": 0,
                "failed_recovery": 0,
            })

    def labels(self):
        labels = dict(BASE_LABELS)
        labels["gpu"] = str(self.index)
        labels["UUID"] = self.uuid
        # 4.9+ spells the UUID label "gpu_uuid" on link-bearing fields, and the
        # upstream NVLink contract test correlates a link with gpu_uuid + nvlink
        # (tests/k8s/nvlink_fabric_contract_test.go:
        #   key := nvlinkFabricLinkKey{uuid: link.GPUUUID, link: strconv.Itoa(link.Link)})
        # so a per-link series needs the UUID under that spelling as well.
        labels["gpu_uuid"] = self.uuid
        pod = "%s-%d" % (FAKE_CONSUMER_POD_PREFIX, self.index)
        labels["PodName"] = pod
        labels["pod"] = pod
        labels["exported_pod"] = pod
        return labels

    def step(self):
        rng = self.rng

        # Utilization: smooth, load-like random walk (bursty occasionally).
        burst = 35.0 if rng.random() < 0.03 else 8.0
        self.util = walk(rng, self.util, burst, 0.0, 100.0)
        self.mem_copy_util = walk(rng, self.mem_copy_util, burst * 0.8, 0.0, 100.0)
        self.enc_util = walk(rng, self.enc_util, 12.0, 0.0, 100.0)
        self.dec_util = walk(rng, self.dec_util, 12.0, 0.0, 100.0)

        # Temperature and power follow utilization, so spikes look physical.
        self.gpu_temp = move_toward(rng, self.gpu_temp, 33.0 + 0.55 * self.util, 0.35, 28.0, 95.0)
        self.mem_temp = move_toward(rng, self.mem_temp, self.gpu_temp + rng.uniform(-4.0, 8.0), 0.3, 26.0, 100.0)
        self.power = move_toward(rng, self.power, 0.2 * MODEL_POWER_LIMIT_W + 0.72 * MODEL_POWER_LIMIT_W * self.util / 100.0,
                                 0.4, 0.05 * MODEL_POWER_LIMIT_W, 1.12 * MODEL_POWER_LIMIT_W)
        self.fan = move_toward(rng, self.fan, clamp(20.0 + 0.7 * (self.gpu_temp - 40.0), 15.0, 100.0), 0.3, 10.0, 100.0)

        # Events observed in this window (DCGM_EXP_*_COUNT resets every step).
        self.xid_window = 0
        self.clock_window = 0

        # Clock throttling when power-limited or hot. The same conditions feed
        # DCGM_EXP_CLOCK_EVENTS_*: only a transition into an active reason counts.
        throttle = 1.0
        reasons = set()
        if self.power > 0.95 * MODEL_POWER_LIMIT_W:
            throttle -= 0.12
            reasons.add(CLOCK_EVENT_NAMES[0])
        if self.gpu_temp > MODEL_THERMAL_LIMIT_C:
            throttle -= 0.15
            reasons.add(CLOCK_EVENT_NAMES[1])
        if self.power > 1.05 * MODEL_POWER_LIMIT_W:
            reasons.add(CLOCK_EVENT_NAMES[2])
        if self.throttle_active is None:
            self.throttle_active = dict((name, name in reasons) for name in CLOCK_EVENT_NAMES)
        else:
            for name in CLOCK_EVENT_NAMES:
                active = name in reasons
                if active and not self.throttle_active.get(name):
                    self.clock_totals[name] = self.clock_totals.get(name, 0) + 1
                    self.clock_window += 1
                self.throttle_active[name] = active
        self.sm_clock = move_toward(rng, self.sm_clock, MODEL_SM_CLOCK_MAX * clamp(throttle, 0.55, 1.0), 0.5,
                                    0.30 * MODEL_SM_CLOCK_MAX, MODEL_SM_CLOCK_MAX)
        self.mem_clock = move_toward(rng, self.mem_clock, MODEL_MEM_CLOCK_MAX * (0.97 + 0.03 * (self.util / 100.0)),
                                     0.6, 0.9 * MODEL_MEM_CLOCK_MAX, MODEL_MEM_CLOCK_MAX)

        # Memory occupancy drifts with utilization (allocation is mostly sticky).
        self.fb_used = walk(rng, self.fb_used, 400.0 + 3000.0 * (self.util / 100.0), 128.0, MODEL_FB_TOTAL_MIB - 128)
        self.bar1_used = clamp(self.fb_used * 1.02, 128.0, MODEL_BAR1_TOTAL_MIB)

        # Slow background bit flips.
        if rng.random() < 0.15:
            self.ecc_sbe_vol += int(rng.uniform(1, 3))
            self.ecc_sbe_agg += int(rng.uniform(1, 20))
        if rng.random() < 0.05:
            self.pcie_replay += int(rng.uniform(1, 4))

        # Optional injected hardware faults for alerting / runbook rehearsal.
        if SIM_EVENTS:
            if self.xid_hold > 0:
                self.xid_hold -= 1
                if self.xid_hold == 0:
                    self.xid = 0
            elif rng.random() < XID_PROB:
                self.xid = rng.choice(XID_CODES)
                self.xid_hold = int(rng.uniform(3, 12))
                # One XID event = one increment, even though DCGM_FI_DEV_XID_ERRORS
                # (a gauge) keeps the code visible for several intervals.
                self.xid_totals[self.xid] = self.xid_totals.get(self.xid, 0) + 1
                self.xid_window += 1
                if self.xid in (48, 63, 64, 94, 95):
                    self.ecc_dbe_vol += 1
                    self.ecc_dbe_agg += int(rng.uniform(1, 3))
                if self.xid in (63, 64, 48):
                    if rng.random() < 0.6:
                        self.correctable_rows += 1
                    else:
                        self.uncorrectable_rows += 1
                    self.remap_pending = 1
                    if rng.random() < 0.05:
                        self.remap_failure = 1
                        self.remap_pending = 0
                elif self.remap_pending == 1 and rng.random() < 0.5:
                    self.remap_pending = 0

        # NVLink traffic scales with utilization; errors are rare and monotonic.
        bytes_per_sec_max = NVLINK_GBPS_PER_LINK * 1.0e9 / 8.0
        for link in self.nvlink:
            efficiency = clamp((self.util / 100.0) * rng.uniform(0.4, 1.0), 0.0, 1.0)
            delta = bytes_per_sec_max * efficiency * INTERVAL
            tx_delta = int(delta * rng.uniform(0.85, 1.0))
            rx_delta = int(delta * rng.uniform(0.85, 1.0))
            link["tx"] += tx_delta
            link["rx"] += rx_delta
            link["bw"] = delta / INTERVAL / 1.0e6  # MB/s
            # Per-second rates feed the DCGM_FI_PROF_NVLINK_*_BYTES gauges.
            link["tx_rate"] = tx_delta / INTERVAL
            link["rx_rate"] = rx_delta / INTERVAL
            if SIM_EVENTS and rng.random() < NVLINK_ERR_PROB:
                link["crc_flit"] += int(rng.uniform(1, 5))
            if SIM_EVENTS and rng.random() < NVLINK_ERR_PROB * 0.6:
                link["crc_data"] += int(rng.uniform(1, 3))
            if SIM_EVENTS and rng.random() < NVLINK_ERR_PROB * 0.4:
                link["replay"] += int(rng.uniform(1, 4))
            if SIM_EVENTS and rng.random() < NVLINK_ERR_PROB * 0.15:
                link["recovery"] += int(rng.uniform(1, 2))
                if rng.random() < 0.1:
                    link["failed_recovery"] += 1


class Cluster(object):
    def __init__(self):
        self.gpus = [Gpu(i) for i in range(gpu_count())]
        self.started = time.time()

    def collect(self):
        samples = {}

        def emit(name, labels, value):
            samples.setdefault(name, []).append((labels, value))

        def emit_events(name, events, labels):
            # One series per label value (xid / clock_event), like the real exporter.
            # Counterfamilies stay absent until the first event: the real exporter
            # creates the series when it observes the event, too.
            for key in sorted(events):
                emit(name, dict(labels, **{EVENT_LABELS[name]: str(key)}), events[key])

        EVENT_LABELS = {"DCGM_EXP_XID_ERRORS_TOTAL": "xid", "DCGM_EXP_CLOCK_EVENTS_TOTAL": "clock_event"}

        for gpu in self.gpus:
            labels = gpu.labels()
            values3x = [
                ("DCGM_FI_DEV_GPU_UTIL", gpu.util),
                ("DCGM_FI_DEV_MEM_COPY_UTIL", gpu.mem_copy_util),
                ("DCGM_FI_DEV_ENC_UTIL", gpu.enc_util),
                ("DCGM_FI_DEV_DEC_UTIL", gpu.dec_util),
                ("DCGM_FI_DEV_GPU_TEMP", gpu.gpu_temp),
                ("DCGM_FI_DEV_MEMORY_TEMP", gpu.mem_temp),
                ("DCGM_FI_DEV_POWER_USAGE", gpu.power),
                ("DCGM_FI_DEV_POWER_LIMIT", MODEL_POWER_LIMIT_W),
                ("DCGM_FI_DEV_SM_CLOCK", gpu.sm_clock),
                ("DCGM_FI_DEV_MEM_CLOCK", gpu.mem_clock),
                ("DCGM_FI_DEV_FAN_SPEED", gpu.fan),
                ("DCGM_FI_DEV_FB_TOTAL", MODEL_FB_TOTAL_MIB),
                ("DCGM_FI_DEV_FB_USED", gpu.fb_used),
                ("DCGM_FI_DEV_FB_FREE", max(0.0, MODEL_FB_TOTAL_MIB - gpu.fb_used)),
                ("DCGM_FI_DEV_BAR1_TOTAL", MODEL_BAR1_TOTAL_MIB),
                ("DCGM_FI_DEV_BAR1_USED", gpu.bar1_used),
                ("DCGM_FI_DEV_BAR1_FREE", max(0.0, MODEL_BAR1_TOTAL_MIB - gpu.bar1_used)),
                ("DCGM_FI_DEV_XID_ERRORS", gpu.xid),
                ("DCGM_FI_DEV_ECC_SBE_VOL_TOTAL", gpu.ecc_sbe_vol),
                ("DCGM_FI_DEV_ECC_DBE_VOL_TOTAL", gpu.ecc_dbe_vol),
                ("DCGM_FI_DEV_ECC_SBE_AGG_TOTAL", gpu.ecc_sbe_agg),
                ("DCGM_FI_DEV_ECC_DBE_AGG_TOTAL", gpu.ecc_dbe_agg),
                ("DCGM_FI_DEV_CORRECTABLE_REMAPPED_ROWS", gpu.correctable_rows),
                ("DCGM_FI_DEV_UNCORRECTABLE_REMAPPED_ROWS", gpu.uncorrectable_rows),
                ("DCGM_FI_DEV_ROW_REMAP_PENDING", gpu.remap_pending),
                ("DCGM_FI_DEV_ROW_REMAP_FAILURE", gpu.remap_failure),
                ("DCGM_FI_DEV_PCIE_REPLAY_COUNTER", gpu.pcie_replay),
            ]
            for name, value in values3x:
                emit(name, labels, value)
            # Same numbers under the 4.9-generation names, so one simulator feeds both
            # the 3.x-name dashboards and NVIDIA's current dashboard
            # (grafana/dcgm-exporter-dashboard.json @4.9.0 queries
            # DCGM_FI_DEV_GPU_TEMP_CELSIUS / DCGM_FI_DEV_FB_USED_BYTES).
            values3x = dict(values3x)
            for new, old, scale in RENAMES_49:
                emit(new, labels, values3x[old] * scale)

            for index, link in enumerate(gpu.nvlink):
                link_labels = dict(labels)
                link_labels["link"] = str(index)
                # 4.9+ spells the per-link label "nvlink" (internal/pkg/metriclabels/
                # labels.go: FE_LINK = GPU_CI_ID/GPU_I_ID/GPU_I_PROFILE/device/gpu/
                # gpu_uuid/hostname/model_name/nvlink/nvswitch/pci_bus_id), and the
                # link number lives in the label *value*, not in the metric name
                # (no "..._L0" fields). Whether that value is "0" or "NVLink_0" is
                # still being checked upstream, so this alias is the safe subset.
                link_labels["nvlink"] = str(index)
                emit("DCGM_FI_DEV_NVLINK_COUNT_TX_BYTES", link_labels, link["tx"])
                emit("DCGM_FI_DEV_NVLINK_COUNT_RX_BYTES", link_labels, link["rx"])
                emit("DCGM_FI_DEV_NVLINK_BANDWIDTH_TOTAL", link_labels, link["bw"])
                emit("DCGM_FI_DEV_NVLINK_CRC_FLIT_ERROR_COUNT_TOTAL", link_labels, link["crc_flit"])
                emit("DCGM_FI_DEV_NVLINK_CRC_DATA_ERROR_COUNT_TOTAL", link_labels, link["crc_data"])
                emit("DCGM_FI_DEV_NVLINK_REPLAY_ERROR_COUNT_TOTAL", link_labels, link["replay"])
                emit("DCGM_FI_DEV_NVLINK_RECOVERY_ERROR_COUNT_TOTAL", link_labels, link["recovery"])
                emit("DCGM_FI_DEV_NVLINK_FAILED_RECOVERY_ERROR_COUNT_TOTAL", link_labels, link["failed_recovery"])
                emit("DCGM_FI_DEV_NVLINK_TX_BYTES_TOTAL", link_labels, link["tx"])
                emit("DCGM_FI_DEV_NVLINK_RX_BYTES_TOTAL", link_labels, link["rx"])
                emit("DCGM_FI_PROF_NVLINK_TX_BYTES", link_labels, link["tx_rate"])
                emit("DCGM_FI_PROF_NVLINK_RX_BYTES", link_labels, link["rx_rate"])

            # 4.9-generation NVLink spellings of the same numbers. Evidence:
            #   DCGM_FI_DEV_NVLINK_THROUGHPUT_BYTES_PER_SECOND = the only ACTIVE NVLink
            #     row in 4.9.0's default-counters.csv (row 112, "Total NVLink throughput
            #     across all lanes in bytes per second.");
            #   DCGM_FI_DEV_NVLINK_{CRC_FLIT,CRC_DATA,REPLAY,RECOVERY}_ERROR_TOTAL and
            #     DCGM_FI_DEV_NVLINK_THROUGHPUT_TOTAL appear verbatim (COUNT dropped) in
            #     tests/host/testdata/latest-value-batching-counters.csv;
            #   per-lane throughput is spelled inside the metric name in 4.9.0
            #     (DCGM_FI_DEV_NVLINK_THROUGHPUT_L<n>_BYTES_PER_SECOND, rows 113-130,
            #     commented out) and per-lane error counters as
            #     DCGM_FI_DEV_NVLINK_CRC_FLIT_ERROR_L<n>_TOTAL in the same fixture.
            # MB/s -> bytes/s is x1e6.
            if gpu.nvlink:
                emit("DCGM_FI_DEV_NVLINK_THROUGHPUT_BYTES_PER_SECOND", labels,
                     sum(l["bw"] for l in gpu.nvlink) * 1.0e6)
                emit("DCGM_FI_DEV_NVLINK_CRC_FLIT_ERROR_TOTAL", labels,
                     sum(l["crc_flit"] for l in gpu.nvlink))
                emit("DCGM_FI_DEV_NVLINK_CRC_DATA_ERROR_TOTAL", labels,
                     sum(l["crc_data"] for l in gpu.nvlink))
                emit("DCGM_FI_DEV_NVLINK_REPLAY_ERROR_TOTAL", labels,
                     sum(l["replay"] for l in gpu.nvlink))
                emit("DCGM_FI_DEV_NVLINK_RECOVERY_ERROR_TOTAL", labels,
                     sum(l["recovery"] for l in gpu.nvlink))
                for index, link in enumerate(gpu.nvlink):
                    if index < 18:
                        emit("DCGM_FI_DEV_NVLINK_THROUGHPUT_L%d_BYTES_PER_SECOND" % index,
                             labels, link["bw"] * 1.0e6)

        for gpu in self.gpus:
            labels = gpu.labels()
            emit("DCGM_EXP_XID_ERRORS_COUNT", labels, gpu.xid_window)
            emit("DCGM_EXP_CLOCK_EVENTS_COUNT", labels, gpu.clock_window)
            emit_events("DCGM_EXP_XID_ERRORS_TOTAL", gpu.xid_totals, labels)
            emit_events("DCGM_EXP_CLOCK_EVENTS_TOTAL", gpu.clock_totals, labels)

        host_labels = {"Hostname": HOSTNAME, "ShortHostname": SHORT_HOSTNAME, "modelName": MODEL_NAME}
        emit("DCGM_FI_DEV_GPU_COUNT", host_labels, len(self.gpus))
        # Labels must stay low-cardinality and constant: put changing numbers in the
        # value, never in a label (otherwise every scrape creates brand new series).
        emit("GPU_SIM_INFO", dict(host_labels, driver_version=DRIVER_VERSION, dcgm_version=DCGM_VERSION,
                                  simulated="true", gpu_count=str(len(self.gpus)),
                                  nvlink_links=str(NVLINK_LINKS)), 1)
        emit("DCGM_FI_DRIVER_VERSION", dict(host_labels, DriverVersion=DRIVER_VERSION, DCGM_VERSION=DCGM_VERSION), 1)
        # 4.9.0 deleted DCGM_FI_DRIVER_VERSION from its default CSV and shipped
        # DCGM_FI_SYSTEM_DRIVER_VERSION instead (new DCGM_FI_SYSTEM_* namespace).
        emit("DCGM_FI_SYSTEM_DRIVER_VERSION", dict(host_labels, DriverVersion=DRIVER_VERSION, DCGM_VERSION=DCGM_VERSION), 1)
        return samples

    def exposition(self):
        samples = self.collect()
        lines = []
        for name in METRIC_ORDER:
            series = samples.get(name)
            if not series:
                continue
            lines.append("# HELP %s %s" % (name, METRIC_HELP[name]))
            lines.append("# TYPE %s %s" % (name, METRIC_TYPES[name]))
            for labels, value in series:
                rendered = ",".join("%s=\"%s\"" % (key, esc(value)) for key, value in sorted(labels.items()) if value != "")
                lines.append("%s{%s} %s" % (name, rendered, fmt(value)))
        lines.append("")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# drivers: HTTP server and textfile writer
# ---------------------------------------------------------------------------


def make_handler(cluster):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _reply(self, code, body, content_type):
            payload = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/metrics":
                self._reply(200, cluster.exposition(), "text/plain; version=0.0.4; charset=utf-8")
            elif path in ("/healthz", "/healthz/"):
                self._reply(200, "ok\n", "text/plain; charset=utf-8")
            elif path in ("/", "/index.html"):
                self._reply(200, "<html><head><title>GPU metrics simulator</title></head>"
                                 "<body><h1>GPU metrics simulator (no real GPU)</h1>"
                                 "<a href=\"/metrics\">/metrics</a></body></html>\n", "text/html; charset=utf-8")
            else:
                self._reply(404, "not found\n", "text/plain; charset=utf-8")

        do_HEAD = do_GET

        def log_message(self, fmt_str, *args):
            if os.environ.get("HTTP_LOG", "false").lower() in ("1", "true", "yes", "on"):
                sys.stderr.write("%s - %s\n" % (self.address_string(), fmt_str % args))

    return Handler


def run_http(cluster):
    server = ThreadingHTTPServer((LISTEN_ADDR, LISTEN_PORT), make_handler(cluster))
    server.daemon_threads = True
    sys.stderr.write("gpu-metrics-sim: serving %s:%d/metrics (http)\n" % (LISTEN_ADDR, LISTEN_PORT))

    def stop(signum, frame):
        sys.stderr.write("gpu-metrics-sim: shutting down\n")
        threading.Thread(target=server.shutdown).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    def tick():
        while True:
            time.sleep(INTERVAL)
            for gpu in cluster.gpus:
                gpu.step()

    threading.Thread(target=tick, daemon=True).start()
    server.serve_forever()


def run_textfile(cluster):
    path = os.path.join(TEXTFILE_DIR, TEXTFILE_NAME)
    tmp = os.path.join(TEXTFILE_DIR, "." + TEXTFILE_NAME + ".tmp")
    sys.stderr.write("gpu-metrics-sim: writing %s every %.1fs (textfile mode)\n" % (path, INTERVAL))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    signal.signal(signal.SIGINT, lambda *_: sys.exit(0))
    while True:
        for gpu in cluster.gpus:
            gpu.step()
        body = cluster.exposition()
        with open(tmp, "w") as handle:
            handle.write(body)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)  # atomic swap: node_exporter never sees a partial file
        time.sleep(INTERVAL)


def main():
    cluster = Cluster()
    sys.stderr.write(
        "gpu-metrics-sim: host=%s gpus=%d model=%s driver=%s nvlink_links=%d\n"
        % (HOSTNAME, len(cluster.gpus), MODEL_NAME, DRIVER_VERSION, NVLINK_LINKS)
    )
    if TEXTFILE_DIR:
        if not os.path.isdir(TEXTFILE_DIR):
            sys.stderr.write("gpu-metrics-sim: TEXTFILE_DIR %s is not a directory\n" % TEXTFILE_DIR)
            return 1
        return run_textfile(cluster)
    run_http(cluster)
    return 0


if __name__ == "__main__":
    sys.exit(main())
