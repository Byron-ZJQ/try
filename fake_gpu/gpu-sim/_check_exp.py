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

# every name in the catalog must be emitted, or exposition silently drops it
catalog = set(re.findall(r'^\s+\("(DCGM_[A-Z0-9_]+|GPU_SIM_INFO)", "(?:gauge|counter)"', text, re.M))
emitted = set(re.findall(r'emit\("(DCGM_[A-Z0-9_]+|GPU_SIM_INFO)"', text))
emitted |= {"DCGM_EXP_XID_ERRORS_TOTAL", "DCGM_EXP_CLOCK_EVENTS_TOTAL"}
missing = sorted(catalog - emitted)
extra = sorted(emitted - catalog)
if missing:
    fails.append("in catalog but never emitted: %s" % ", ".join(missing))
if extra:
    fails.append("emitted but not in catalog: %s" % ", ".join(extra))

print("catalog families: %d" % len(catalog))
print("event label values: %s" % ("ok" if "EVENT_LABELS" in text else "missing"))
if fails:
    for line in fails:
        print("FAIL: " + line)
    sys.exit(1)
print("RESULT: ALL OK")
