"""Throwaway end-to-end test: HTTP mode + textfile (node_exporter) mode of gpu_metrics_sim.py."""
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "gpu_metrics_sim.py")
PY = sys.executable

SAMPLE = re.compile(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)\{([^{}]*)\}\s+(-?[0-9.eE+]+)$")


def scrape(url):
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.status, resp.headers.get("Content-Type"), resp.read().decode("utf-8")


def families(text):
    counts = {}
    for line in text.split("\n"):
        match = SAMPLE.match(line)
        if match:
            counts[match.group(1)] = counts.get(match.group(1), 0) + 1
    return counts


def counters(text, name):
    out = {}
    for line in text.split("\n"):
        match = SAMPLE.match(line)
        if match and match.group(1) == name:
            out[match.group(2)] = float(match.group(3))
    return out


results = []

# ---- HTTP mode ----
http_env = dict(os.environ, HOSTNAME="node-a.example.local", LISTEN_PORT="19202", GPU_COUNT="2",
                NVLINK_LINKS="4", INTERVAL="2", XID_PROB="0.9", TEXTFILE_DIR="")
proc = subprocess.Popen([PY, SCRIPT], env=http_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(3.5)
try:
    status, ctype, body = scrape("http://127.0.0.1:19202/metrics")
    counts = families(body)
    results.append("HTTP status=%s ctype=%s families=%d lines=%d" % (status, ctype, len(counts), len(body.split("\n"))))
    results.append("HTTP per-GPU util series=%d (expect 2), nvlink tx series=%d (expect 8), driver=%d"
                   % (counts.get("DCGM_FI_DEV_GPU_UTIL", 0), counts.get("DCGM_FI_DEV_NVLINK_COUNT_TX_BYTES", 0),
                      counts.get("DCGM_FI_DRIVER_VERSION", 0)))
    first_tx = counters(body, "DCGM_FI_DEV_NVLINK_COUNT_TX_BYTES")
    hstatus, _, hbody = scrape("http://127.0.0.1:19202/healthz")
    results.append("healthz status=%s body=%r" % (hstatus, hbody.strip()))
    try:
        scrape("http://127.0.0.1:19202/nope")
        results.append("404 check: FAILED (no error raised)")
    except urllib.error.HTTPError as exc:
        results.append("404 check: status=%d" % exc.code)
    time.sleep(4.5)
    _, _, body2 = scrape("http://127.0.0.1:19202/metrics")
    second_tx = counters(body2, "DCGM_FI_DEV_NVLINK_COUNT_TX_BYTES")
    grew = sum(1 for key in first_tx if second_tx.get(key, -1) > first_tx[key])
    stable_identity = set(first_tx) == set(second_tx)
    results.append("NVLink counters grew on %d/%d series across 4.5s; series identity stable=%s"
                   % (grew, len(first_tx), stable_identity))
finally:
    proc.terminate()
    proc.wait(timeout=10)

# ---- textfile mode (node_exporter --collector.textfile.directory) ----
dir_path = tempfile.mkdtemp(prefix="textfile-", dir=HERE)
file_path = os.path.join(dir_path, "gpu-sim.prom")
try:
    text_env = dict(os.environ, HOSTNAME="node-b.example.local", TEXTFILE_DIR=dir_path, INTERVAL="2",
                    GPU_COUNT="1", NVLINK_LINKS="2", LISTEN_PORT="19203")
    proc2 = subprocess.Popen([PY, SCRIPT], env=text_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(4.0)
    with open(file_path) as handle:
        text1 = handle.read()
    time.sleep(3.0)
    with open(file_path) as handle:
        text2 = handle.read()
    proc2.terminate()
    proc2.wait(timeout=10)

    counts1 = families(text1)
    tx1 = counters(text1, "DCGM_FI_DEV_NVLINK_COUNT_TX_BYTES")
    tx2 = counters(text2, "DCGM_FI_DEV_NVLINK_COUNT_TX_BYTES")
    leftovers = [name for name in os.listdir(dir_path) if name.endswith(".tmp")]
    mode = oct(os.stat(file_path).st_mode & 0o777)
    results.append("TEXTFILE created=%s bytes=%d mode=%s families=%d util_series=%d"
                   % (os.path.exists(file_path), len(text1), mode, len(counts1),
                      counts1.get("DCGM_FI_DEV_GPU_UTIL", 0)))
    results.append("TEXTFILE counters grew on %d/%d series; identity stable=%s; .tmp leftovers=%s"
                   % (sum(1 for k in tx1 if tx2.get(k, -1) > tx1[k]), len(tx1), set(tx1) == set(tx2), leftovers))
finally:
    import shutil

    shutil.rmtree(dir_path, ignore_errors=True)

print("\n".join("[E2E] " + item for item in results))
