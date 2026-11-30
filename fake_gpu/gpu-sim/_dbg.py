"""Throwaway: why do the 3.x values not show up in collect() after the alias edit?"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gpu_metrics_sim as g

c = g.Cluster()
samples = c.collect()
print("catalog:", len(g.METRIC_ORDER))
print("families with series:", len(samples))
print("GPU_UTIL series:", len(samples.get("DCGM_FI_DEV_GPU_UTIL", [])))
print("catalog w/o series:", len([n for n in g.METRIC_ORDER if n not in samples]))
print("emitted not in catalog:", sorted(set(samples) - set(g.METRIC_ORDER)))

src = open(os.path.join(HERE, "gpu_metrics_sim.py"), encoding="utf-8").read()
for match in re.finditer(r"def collect|values3x|for gpu in self\.gpus|RENAMES_49", src):
    print("line %4d  %s" % (src[:match.start()].count("\n") + 1, match.group()))
