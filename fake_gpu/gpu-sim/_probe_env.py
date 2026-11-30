"""Throwaway: prove env overrides actually reach the emitted values."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

os.environ["GPU_COUNT"] = "1"
os.environ["NVLINK_LINKS"] = "1"
os.environ["MODEL_BAR1_TOTAL_MIB"] = "123"
os.environ["MODEL_FB_TOTAL_MIB"] = "456"
os.environ["MODEL_POWER_LIMIT_W"] = "789"
os.environ["MODEL_THERMAL_LIMIT_C"] = "44"
os.environ["MODEL_SM_CLOCK_MAX"] = "1111"
os.environ["MODEL_NAME"] = "FAKE MODEL X"
os.environ["DRIVER_VERSION"] = "1.2.3"
os.environ["NVLINK_GBPS_PER_LINK"] = "0"

import gpu_metrics_sim as sim  # noqa: E402

ex = sim.Cluster().exposition()
text = ex if isinstance(ex, str) else "\n".join(ex)
lines = text.split("\n")


def samples(name):
    return [line for line in lines if line.startswith(name + "{") or line.startswith(name + " ")]


def check_value(name, expect):
    hits = samples(name)
    ok = bool(hits) and all(line.rsplit(" ", 1)[1] == expect for line in hits)
    print("%-30s value %-8s %s | %s" % (name, expect, "OK" if ok else "FAIL", (hits or ["<not emitted>"])[:1]))


def check_label(name, needle):
    hits = samples(name)
    ok = bool(hits) and any(needle in line for line in hits)
    print("%-30s label %-8s %s | %s" % (name, needle, "OK" if ok else "FAIL", (hits or ["<not emitted>"])[:1]))


check_value("DCGM_FI_DEV_BAR1_TOTAL", "123")
check_value("DCGM_FI_DEV_FB_TOTAL", "456")
check_value("DCGM_FI_DEV_POWER_LIMIT", "789")
check_label("DCGM_FI_DEV_GPU_NAME", "FAKE MODEL X")
check_label("DCGM_FI_DRIVER_VERSION", "1.2.3")

clocks = samples("DCGM_FI_DEV_SM_CLOCK")
ok = bool(clocks) and all(float(line.rsplit(" ", 1)[1]) <= 1111 for line in clocks)
print("%-30s cap<=1111 %s | %s" % ("DCGM_FI_DEV_SM_CLOCK", "OK" if ok else "FAIL", (clocks or ["<not emitted>"])[:1]))

nvtx = samples("DCGM_FI_DEV_NVLINK_COUNT_TX_BYTES")
zero = bool(nvtx) and all(line.rsplit(" ", 1)[1] == "0.000" for line in nvtx)
print("%-30s zero-rate %s | %s" % ("NVLINK TX with GBPS=0", "OK" if zero else "FAIL", (nvtx or ["<not emitted>"])[:1]))
print("families in exposition:", sum(1 for line in lines if line.startswith("# TYPE ")))
