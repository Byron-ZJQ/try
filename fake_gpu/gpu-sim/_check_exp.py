"""Static assertions for the exporter-derived DCGM_EXP_* families."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "gpu_metrics_sim.py")
text = open(SRC, encoding="utf-8").read()

fails = []


def want(needle, why):
    if needle not in text:
        fails.append("%s missing: %s" % (why, needle))


want('emit_events("DCGM_EXP_XID_ERRORS_TOTAL", gpu.xid_totals, labels)', "xid total wiring")
want('emit_events("DCGM_EXP_CLOCK_EVENTS_TOTAL", gpu.clock_totals, labels)', "clock total wiring")
want('emit("DCGM_EXP_XID_ERRORS_COUNT", labels, gpu.xid_window)', "xid window wiring")
want('emit("DCGM_EXP_CLOCK_EVENTS_COUNT", labels, gpu.clock_window)', "clock window wiring")
want('{"DCGM_EXP_XID_ERRORS_TOTAL": "xid", "DCGM_EXP_CLOCK_EVENTS_TOTAL": "clock_event"}', "event label map")
want('self.xid_totals[self.xid] = self.xid_totals.get(self.xid, 0) + 1', "xid event increment")
want('if self.throttle_active is None:', "first-run initialization guard")
want('labels["gpu_uuid"] = self.uuid', "gpu_uuid alias")
want('"DCGM_FI_DEV_NVLINK_TX_BYTES_TOTAL"', "4.x nvlink tx total name")
want('"DCGM_FI_PROF_NVLINK_TX_BYTES"', "4.x nvlink prof tx name")

# Every catalogued family must actually be emitted, or exposition silently drops it.
# Checked dynamically now that names are generated in loops (the 3.x/4.9 alias tables and
# the per-lane NVLink rows), so a regex over the source can no longer see them.
want("RENAMES_49", "4.9 alias table")
want('"DCGM_FI_DEV_GPU_UTIL_RATIO"', "4.9 gpu util alias")
want('"DCGM_FI_DEV_BOARD_POWER_WATTS"', "4.9 power alias")
want('"DCGM_FI_DEV_GPU_TEMP_CELSIUS"', "4.9 temperature alias")
want('"DCGM_FI_SYSTEM_DRIVER_VERSION"', "4.9 driver version host row")
want('"DCGM_FI_DEV_NVLINK_THROUGHPUT_BYTES_PER_SECOND"', "4.9 nvlink aggregate throughput")
want('"DCGM_FI_DEV_NVLINK_CRC_FLIT_ERROR_TOTAL"', "4.9 nvlink crc flit alias")

sys.path.insert(0, HERE)
import gpu_metrics_sim as g

samples = g.Cluster().collect()
emitted = set(samples)
catalog = set(g.METRIC_ORDER)
links = len(g.Cluster().gpus[0].nvlink)


def lane_index(name):
    match = re.search(r"_L(\d+)_", name)
    return int(match.group(1)) if match else None


# ..._L<n>_... families are only emitted for the links the simulator actually fakes.
expected = {n for n in catalog if lane_index(n) is None or lane_index(n) < links}
# Event-driven families carry a series only after the event has actually happened
# (emit_events skips empty event maps), exactly like the exporter's own counters.
event_driven = {"DCGM_EXP_XID_ERRORS_TOTAL", "DCGM_EXP_CLOCK_EVENTS_TOTAL"}
missing = sorted(expected - emitted - event_driven)
extra = sorted(emitted - catalog)
if missing:
    fails.append("in catalog but never emitted: %s" % ", ".join(missing))
if extra:
    fails.append("emitted but not in catalog: %s" % ", ".join(extra))

print("catalog families: %d (faked nvlink links: %d)" % (len(catalog), links))
print("families with series: %d" % len(emitted))
print("event label values: %s" % ("ok" if "EVENT_LABELS" in text else "missing"))
if fails:
    for line in fails:
        print("FAIL: " + line)
    sys.exit(1)
print("RESULT: ALL OK")
