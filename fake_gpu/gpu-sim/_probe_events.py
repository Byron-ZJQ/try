"""Behavior probe for the DCGM_EXP_* derived counters (event-driven, monotonic)."""
import io
import os
import re
import sys

os.environ["INTERVAL"] = "1"
os.environ["GPU_COUNT"] = "4"
os.environ["SIM_EVENTS"] = "true"
os.environ["XID_PROB"] = "0.05"

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gpu_metrics_sim as sim  # noqa: E402

cluster = sim.Cluster()
before = cluster.collect()
state_before = {id(g): dict(xid_totals=dict(g.xid_totals), clock_totals=dict(g.clock_totals)) for g in cluster.gpus}

samples_before = cluster.collect()
samples_after = cluster.collect()

# step() is what mutates state; two scrapes with steps in between must not decrease.
for _ in range(400):
    for gpu in cluster.gpus:
        gpu.step()

after = cluster.collect()


def series(samples, name):
    out = {}
    for labels, value in samples.get(name, []):
        key = (labels.get("gpu"), labels.get("xid", labels.get("clock_event", "")))
        out[key] = value
    return out


fails = []
xid_before = series(before, "DCGM_EXP_XID_ERRORS_TOTAL")
xid_after = series(after, "DCGM_EXP_XID_ERRORS_TOTAL")
clk_before = series(before, "DCGM_EXP_CLOCK_EVENTS_TOTAL")
clk_after = series(after, "DCGM_EXP_CLOCK_EVENTS_TOTAL")

print("xid_total series: before=%d after=%d" % (len(xid_before), len(xid_after)))
print("clock_total series: before=%d after=%d" % (len(clk_before), len(clk_after)))
for key in sorted(set(xid_before) | set(xid_after)):
    if xid_before.get(key, 0) > xid_after.get(key, 0):
        fails.append("xid total decreased on %s: %s -> %s" % (key, xid_before.get(key), xid_after.get(key)))
for key in sorted(set(clk_before) | set(clk_after)):
    if clk_before.get(key, 0) > clk_after.get(key, 0):
        fails.append("clock total decreased on %s: %s -> %s" % (key, clk_before.get(key), clk_after.get(key)))
if not xid_after:
    fails.append("no xid events observed in 400 steps at XID_PROB=0.05 x 4 gpus")
if not clk_after:
    print("NOTE: no clock-event activations in this run (throttle conditions not hit)")

# the per-event label must be present, and xid 0 must never show up
if any(key[1] in ("", "0") for key in xid_after):
    fails.append("xid label missing or xid 0 counted: %s" % sorted(xid_after)[:5])
if any(not key[1] for key in clk_after):
    fails.append("clock_event label empty: %s" % sorted(clk_after)[:5])

# exposition must render both families with HELP/TYPE and one line per event label
text_out = cluster.exposition()
present = {"DCGM_EXP_XID_ERRORS_TOTAL": bool(xid_after), "DCGM_EXP_CLOCK_EVENTS_TOTAL": bool(clk_after),
           "DCGM_EXP_XID_ERRORS_COUNT": True, "DCGM_EXP_CLOCK_EVENTS_COUNT": True}
for name, typ in (("DCGM_EXP_XID_ERRORS_TOTAL", "counter"), ("DCGM_EXP_CLOCK_EVENTS_TOTAL", "counter"),
                  ("DCGM_EXP_XID_ERRORS_COUNT", "gauge"), ("DCGM_EXP_CLOCK_EVENTS_COUNT", "gauge")):
    if not re.search(r"^# TYPE %s %s$" % (name, typ), text_out, re.M):
        fails.append("exposition missing TYPE line for %s %s" % (name, typ))
    has_sample = bool(re.search(r"^%s\{" % name, text_out, re.M))
    if has_sample != present[name]:
        fails.append("exposition sample presence for %s is %s, expected %s" % (name, has_sample, present[name]))
sample = [ln for ln in text_out.splitlines() if ln.startswith("DCGM_EXP_XID_ERRORS_TOTAL{")]
if sample:
    print("sample: " + sample[0][:220])
sample = [ln for ln in text_out.splitlines() if ln.startswith("DCGM_EXP_CLOCK_EVENTS_TOTAL{")]
if sample:
    print("sample: " + sample[0][:220])

# no client-side timestamps anywhere (textfile collector would skip the whole file)
if re.search(r"^[A-Za-z0-9_]+{[^}]*}\s+\S+\s+-?\d", text_out, re.M):
    fails.append("a sample line carries a client-side timestamp")

# per-link 4.x names must exist and match the 3.x counters byte-for-byte
tx3 = {(l.get("gpu"), l.get("link")): v for l, v in after["DCGM_FI_DEV_NVLINK_COUNT_TX_BYTES"]}
tx4 = {(l.get("gpu"), l.get("nvlink")): v for l, v in after["DCGM_FI_DEV_NVLINK_TX_BYTES_TOTAL"]}
if tx3 != tx4:
    fails.append("3.x and 4.x NVLink tx counters disagree (link identity mismatch)")
# An idle link legitimately reports 0 bytes/s, so only a negative rate (or an
# all-zero run) is a bug.
prof = [v for _l, v in after.get("DCGM_FI_PROF_NVLINK_TX_BYTES", [])]
if not prof:
    fails.append("DCGM_FI_PROF_NVLINK_TX_BYTES has no samples")
else:
    if any(v < 0 for v in prof):
        fails.append("DCGM_FI_PROF_NVLINK_TX_BYTES gauge went negative")
    if not any(v > 0 for v in prof):
        fails.append("DCGM_FI_PROF_NVLINK_TX_BYTES is zero on every link after 400 steps")
if any(l.get("gpu_uuid") != l.get("UUID") for l, _v in after["DCGM_FI_DEV_NVLINK_TX_BYTES_TOTAL"]):
    fails.append("gpu_uuid alias does not mirror UUID on link series")

for line in fails:
    print("FAIL: " + line)
print("RESULT: " + ("ALL OK" if not fails else "PROBLEMS"))
sys.exit(1 if fails else 0)
