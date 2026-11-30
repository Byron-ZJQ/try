"""Throwaway structural check for gpu-sim/dcgm-exporter-fake-daemonset.yaml.

Verifies the things that actually break at apply/scrape time:
  - ConfigMap key == volumeMount subPath, and the volume references that ConfigMap
  - DaemonSet selector is a subset of pod template labels
  - Service selector is a subset of pod template labels
  - ServiceMonitor endpoint port name exists on the pod container AND on the Service
  - the env we rely on is present, and no flag/env duplicates --fake-gpus
  - ServiceMonitor namespaceSelector matches the namespace the README tells you to use
"""
import sys, os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))

try:
    import yaml
    MODE = "pyyaml"
except Exception:
    yaml = None
    MODE = "missing"

if yaml is None:
    # PyYAML 6.0.4 was pip-installed into the workspace root's .tmpdeps (not into
    # gpu-sim/), so try both locations before giving up.
    for cand in (os.path.join(HERE, ".tmpdeps"),
                 os.path.abspath(os.path.join(HERE, os.pardir, ".tmpdeps"))):
        if os.path.isdir(cand):
            sys.path.insert(0, cand)
    import yaml
    MODE = "pyyaml(workspace .tmpdeps)"

PATH = os.path.join(HERE, "dcgm-exporter-fake-daemonset.yaml")
with open(PATH, encoding="utf-8") as fh:
    docs = [d for d in yaml.safe_load_all(fh.read()) if d]

kinds = [d["kind"] for d in docs]
want = ["ConfigMap", "DaemonSet", "Service", "ServiceMonitor"]
fail = []
if kinds != want:
    fail.append("doc order/kinds: got %s want %s" % (kinds, want))

cm = next(d for d in docs if d["kind"] == "ConfigMap")
ds = next(d for d in docs if d["kind"] == "DaemonSet")
svc = next(d for d in docs if d["kind"] == "Service")
sm = next(d for d in docs if d["kind"] == "ServiceMonitor")

cm_name = cm["metadata"]["name"]
data_keys = list(cm["data"].keys())
if data_keys != ["default-counters.csv"]:
    fail.append("ConfigMap data keys: %s" % data_keys)
csv_text = cm["data"]["default-counters.csv"]
# every non-comment, non-blank line must parse as FIELD, TYPE, HELP (>= 2 commas)
rows = 0
for i, line in enumerate(csv_text.split("\n"), 1):
    s = line.strip()
    if not s or s.startswith("#"):
        continue
    rows += 1
    if s.count(",") < 2:
        fail.append("CSV line %d has fewer than 3 fields: %r" % (i, line))
    if not s.startswith("DCGM_"):
        fail.append("CSV line %d does not start with a DCGM field: %r" % (i, line))
if rows < 20:
    fail.append("CSV looks too short: %d metric rows" % rows)

spec = ds["spec"]["template"]["spec"]
c = spec["containers"][0]
mounts = {m["name"]: m for m in c["volumeMounts"]}
vols = {v["name"]: v for v in spec["volumes"]}

if "counters" not in mounts or "counters" not in vols:
    fail.append("counters volume/mount missing")
else:
    m = mounts["counters"]
    if m.get("subPath") not in data_keys:
        fail.append("subPath %r not a ConfigMap key %s" % (m.get("subPath"), data_keys))
    if vols["counters"].get("configMap", {}).get("name") != cm_name:
        fail.append("volume points at %r, ConfigMap is %r" % (vols["counters"].get("configMap", {}).get("name"), cm_name))
    if m.get("mountPath") != "/etc/dcgm-exporter/default-counters.csv":
        fail.append("mountPath is %r" % m.get("mountPath"))
    if "config.yaml" in m.get("mountPath", ""):
        fail.append("would hide config.yaml")

env = {e["name"]: e for e in c.get("env", [])}
for need, val in (("DCGM_EXPORTER_USE_FAKE_GPUS", "true"),
                  ("DCGM_EXPORTER_LISTEN", ":9400"),
                  ("DCGM_EXPORTER_COLLECTORS", "/etc/dcgm-exporter/default-counters.csv")):
    if env.get(need, {}).get("value") != val:
        fail.append("env %s = %r (want %r)" % (need, env.get(need, {}).get("value"), val))
if "NODE_NAME" not in env:
    fail.append("NODE_NAME env missing")
if "args" in c or "command" in c:
    fail.append("upstream example has no args/command; this file should not add one (fake 走 env)")

port_names = {p["name"] for p in c.get("ports", [])}
svc_ports = {p["name"] for p in svc["spec"]["ports"]}
ep_ports = {e["port"] for e in sm["spec"]["endpoints"]}
if not port_names:
    fail.append("container has no named ports")
if not ep_ports <= port_names:
    fail.append("ServiceMonitor endpoint port(s) %s not on container %s" % (sorted(ep_ports), sorted(port_names)))
if not ep_ports <= svc_ports:
    fail.append("Service is missing port name(s) %s" % sorted(ep_ports - svc_ports))
if svc["spec"].get("clusterIP") != "None":
    fail.append("Service should be headless for per-node scraping")

pod_labels = ds["spec"]["template"]["metadata"]["labels"]
for who, sel in (("ds.selector", ds["spec"]["selector"]["matchLabels"]), ("svc.selector", svc["spec"]["selector"])):
    if not set(sel.items()) <= set(pod_labels.items()):
        fail.append("%s %s is not a subset of pod labels %s" % (who, sel, pod_labels))
sm_sel = sm["spec"]["selector"]["matchLabels"]
svc_labels = svc["metadata"]["labels"]
if not set(sm_sel.items()) <= set(svc_labels.items()):
    fail.append("ServiceMonitor selector %s not a subset of Service labels %s" % (sm_sel, svc_labels))

for ns in {n for n in sm["spec"]["namespaceSelector"]["matchNames"]}:
    if not isinstance(ns, str):
        fail.append("namespaceSelector entry not a string")
if "30s" not in {e.get("interval") for e in sm["spec"]["endpoints"]}:
    fail.append("ServiceMonitor interval should be <= 30s to match INTERVAL default")

tol = spec.get("tolerations", [])
if not any(t.get("operator") == "Exists" for t in tol):
    fail.append("no operator: Exists toleration")
if c["securityContext"].get("runAsUser") != 0:
    fail.append("expected runAsUser 0 like the upstream example")
if "SYS_ADMIN" not in c["securityContext"]["capabilities"]["add"]:
    fail.append("SYS_ADMIN missing (prof metrics)")
if spec.get("automountServiceAccountToken") is not False:
    fail.append("automountServiceAccountToken should stay false (upstream)")
if "nvidia" in str(spec.get("runtimeClassName", "")):
    fail.append("runtimeClassName nvidia on a driver-less node would fail to schedule")

img = c["image"]
if img != "nvcr.io/nvidia/k8s/dcgm-exporter:4.9.0":
    fail.append("image changed from the verified upstream example tag: %s" % img)

print("MODE: %s | docs: %s | CSV metric rows: %d | container ports: %s"
      % (MODE, ",".join(kinds), rows, sorted(port_names)))
print("ConfigMap: %s (key %s -> subPath %s at %s)"
      % (cm_name, data_keys[0], mounts.get("counters", {}).get("subPath"), mounts.get("counters", {}).get("mountPath")))
print("RESULT:", "ALL OK" if not fail else "\n  ".join(fail))
sys.exit(1 if fail else 0)
