"""Throwaway consistency check: dashboard.json metric names/variables vs what the exporter actually emits."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["GPU_COUNT"] = "4"
os.environ["NVLINK_LINKS"] = "12"

import gpu_metrics_sim as sim  # noqa: E402

dash = json.load(open(os.path.join(HERE, "dashboard.json"), encoding="utf-8"))

strings = []


def walk(node, key=None):
    if isinstance(node, dict):
        for k, v in node.items():
            walk(v, k)
    elif isinstance(node, list):
        for item in node:
            walk(item, key)
    elif isinstance(node, str):
        strings.append((key, node))


walk(dash)

exprs = [text for key, text in strings if key == "expr"]
queries = [text for key, text in strings if "query" in str(key)]
metric_re = re.compile(r"\b(DCGM_[A-Z0-9_]+|GPU_SIM_INFO)\b")

used = set()
for text in exprs + queries:
    used.update(metric_re.findall(text))

cluster = sim.Cluster()
emitted = set(cluster.collect().keys()) | set(sim.METRIC_ORDER)

missing = sorted(used - emitted)
unused = sorted(emitted - used - {"GPU_SIM_INFO"})

var_names = {item["name"] for item in dash["templating"]["list"]}
dollar_re = re.compile(r"\$([a-zA-Z_][a-zA-Z0-9_]*)")
undefined = sorted({name for text in exprs for name in dollar_re.findall(text)} - var_names - {"__all"})

no_datasource = [panel["id"] for panel in dash["panels"]
                 if panel.get("type") != "text" and panel.get("datasource", {}).get("uid") != "${datasource}"]
bad_targets = [panel["id"] for panel in dash["panels"]
               if panel.get("type") != "text" and not panel.get("targets")]
# Only datasource objects may carry "${datasource}". The dashboard's own top-level "uid"
# (here: gpu-sim-dcgm) is a stable import id and must NOT count as a hardcoded datasource uid.
datasource_uids = set()


def collect_datasources(node):
    if isinstance(node, dict):
        ref = node.get("datasource")
        if isinstance(ref, dict) and isinstance(ref.get("uid"), str):
            datasource_uids.add(ref["uid"])
        for value in node.values():
            collect_datasources(value)
    elif isinstance(node, list):
        for item in node:
            collect_datasources(item)


collect_datasources(dash.get("panels", []))
hardcoded_uids = sorted(u for u in datasource_uids if u not in ("${datasource}", "-- Grafana --"))

print("dashboard panels:", len(dash["panels"]), "| exprs:", len(exprs), "| variables:", sorted(var_names))
print("metrics referenced by dashboard:", len(used))
print("referenced but NOT emitted by exporter:", missing if missing else "none")
print("emitted but not on this dashboard (ok):", unused)
print("undefined $vars in exprs:", undefined if undefined else "none")
print("panels missing datasource=${datasource}:", no_datasource if no_datasource else "none")
print("panels with no targets:", bad_targets if bad_targets else "none")
print("hardcoded datasource uids:", hardcoded_uids if hardcoded_uids else "none")
print("dashboard uid (import id, not a datasource):", repr(dash.get("uid", "")))

# gridPos sanity: every panel has one, ids unique
ids = [panel["id"] for panel in dash["panels"]]
print("panel ids unique:", "OK" if len(ids) == len(set(ids)) else "DUPLICATES",
      "| all have gridPos:", all("gridPos" in panel for panel in dash["panels"]))

# Aggregate verdict so the sweep loop can grep a single token. Each condition above already
# printed its detail line, so the summary only needs to say which ones went red.
_problems = []
if missing:
    _problems.append("dashboard queries metrics the exporter does not emit")
if undefined:
    _problems.append("undefined template variables in expressions")
if no_datasource:
    _problems.append("panels without datasource=$datasource")
if bad_targets:
    _problems.append("panels with no targets")
if hardcoded_uids:
    _problems.append("panels with a hardcoded datasource uid")
if len(ids) != len(set(ids)):
    _problems.append("duplicate panel ids")
if not all("gridPos" in panel for panel in dash["panels"]):
    _problems.append("panels without gridPos")
if not re.fullmatch(r"[a-zA-Z0-9\-]+", str(dash.get("uid", ""))):
    _problems.append("dashboard uid missing or not URL-safe ([a-zA-Z0-9-]+)")
print("checks run: 8, failing: %d" % len(_problems))
for _p in _problems:
    print("  -", _p)
print("RESULT: ALL OK" if not _problems else "RESULT: %d FAILING" % len(_problems))
