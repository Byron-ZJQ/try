"""Throwaway smoke test for gpu_metrics_sim.py (validates syntax + exposition format)."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

os.environ["HOSTNAME"] = "ip-10-0-31-7.eu-west-1.compute.internal"
os.environ["GPU_COUNT"] = "3"
os.environ["NVLINK_LINKS"] = "4"
os.environ["INTERVAL"] = "10"

import gpu_metrics_sim as sim  # noqa: E402

cluster = sim.Cluster()
for _ in range(6):
    for gpu in cluster.gpus:
        gpu.step()

text = cluster.exposition()
lines = [line for line in text.split("\n") if line]

sample_re = re.compile(r'^(?P<name>[a-zA-Z_:][a-zA-Z0-9_:]*)\{(?P<labels>[^{}]*)\}\s+(-?[0-9.eE+]+)$')
label_re = re.compile(r'^[a-zA-Z_][a-zA-Z0-9_]*="[^"\\]*(?:\\.[^"\\]*)*"$')

type_lines = {}
seen_help = set()
samples = 0
problems = []
for line in lines:
    if line.startswith("# HELP "):
        name = line.split(" ", 3)[2]
        if name in seen_help:
            problems.append("duplicate HELP for %s" % name)
        seen_help.add(name)
    elif line.startswith("# TYPE "):
        _, _, name, typ = line.split(" ", 3)
        type_lines[name] = typ
    else:
        match = sample_re.match(line)
        if not match:
            problems.append("unparsable line: %.120s" % line)
            continue
        name = match.group("name")
        if name not in type_lines:
            problems.append("sample %s has no # TYPE declaration" % name)
        for pair in match.group("labels").split(","):
            if pair and not label_re.match(pair):
                problems.append("bad label %r on %s" % (pair, name))
        value = line.rsplit(" ", 1)[1]
        if "nan" in value.lower() or "inf" in value.lower():
            problems.append("bad value %s on %s" % (value, name))
        samples += 1

names = sorted(set(name for name in type_lines))
nvlink = [name for name in names if "NVLINK" in name]
missing_expected = [
    expected for expected in (
        "DCGM_FI_DEV_GPU_UTIL", "DCGM_FI_DEV_FB_USED", "DCGM_FI_DEV_GPU_TEMP",
        "DCGM_FI_DEV_POWER_USAGE", "DCGM_FI_DEV_XID_ERRORS",
        "DCGM_FI_DEV_NVLINK_COUNT_TX_BYTES", "DCGM_FI_DRIVER_VERSION",
    ) if expected not in type_lines
]

print("SYNTAX/EXPOSITION PROBLEMS:", problems if problems else "none")
print("metric families:", len(names), "| sample lines:", samples, "| total lines:", len(lines))
print("nvlink families:", nvlink)
print("missing expected families:", missing_expected if missing_expected else "none")

# determinism + monotonicity checks across two consecutive scrapes
first = cluster.collect()
for _ in range(3):
    for gpu in cluster.gpus:
        gpu.step()
second = cluster.collect()
for metric in ("DCGM_FI_DEV_NVLINK_COUNT_TX_BYTES", "DCGM_FI_DEV_PCIE_REPLAY_COUNTER", "DCGM_FI_DEV_ECC_DBE_AGG_TOTAL"):
    before = {tuple(sorted(labels.items())): value for labels, value in first.get(metric, [])}
    after = {tuple(sorted(labels.items())): value for labels, value in second.get(metric, [])}
    regressed = [key for key in before if after.get(key, -1) < before[key]]
    print("monotonic", metric, "OK" if not regressed else "REGRESSED %s" % regressed[:3])

labels0 = cluster.gpus[0].labels()
print("sample label set:", sorted((k, v) for k, v in labels0.items() if v))


def keyset(sample):
    return set(tuple(sorted(labels.items())) for series in sample.values() for labels, _ in series)


keys_before, keys_after = keyset(first), keyset(second)
print("series identity stable across scrapes:",
      "OK (%d series)" % len(keys_before) if keys_before == keys_after
      else "UNSTABLE new=%s gone=%s" % (list(keys_after - keys_before)[:2], list(keys_before - keys_after)[:2]))
print("GPUs simulated:", len(cluster.gpus))
print()
print("\n".join(lines[:14]))
