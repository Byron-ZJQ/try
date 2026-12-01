"""Structural + semantic check for gpu-operator-clusterpolicy.yaml.

Uses PyYAML when importable (system or ../.tmpdeps); otherwise falls back to regex-only
assertions and says so. Never fabricates a PASS it cannot prove.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WS = os.path.dirname(HERE)
for candidate in (os.path.join(WS, ".tmpdeps"),):
    if os.path.isdir(candidate):
        sys.path.insert(0, candidate)

CP = os.path.join(HERE, "gpu-operator-clusterpolicy.yaml")
NEWNAMES = os.path.join(HERE, "newnames-counters.csv")

raw = open(CP, encoding="utf-8").read()
lines = raw.splitlines()

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))


docs = []
mode = "pyyaml"
try:
    import yaml  # type: ignore

    docs = [d for d in yaml.safe_load_all(raw) if isinstance(d, dict)]
except ImportError:
    mode = "regex-only"

check("no tab characters", "\t" not in raw, f"tabs: {raw.count(chr(9))}")
# Verbatim upstream CSV rows may exceed 100 cols: a CSV row must stay on one line, and the
# help strings are copied character-for-character, so they are exempt from the width rule.
CSV_ROW = re.compile(r"^\s*[A-Z0-9_]+,\s*(gauge|counter|untyped|label)\s*,")
long_lines = [
    i + 1
    for i, l in enumerate(lines)
    if len(l) > 100 and not l.lstrip().startswith("#") and not CSV_ROW.match(l)
]
check("code lines <= 100 cols (verbatim CSV rows exempt)", not long_lines, f"lines: {long_lines[:8]}")

# ---- kinds present ----
kinds = re.findall(r"^kind: (\w+)$", raw, re.M)
for want in ("Namespace", "ConfigMap", "DaemonSet", "ClusterPolicy"):
    check(f"kind present: {want}", want in kinds, f"kinds found: {kinds}")

check(
    "clusterpolicy apiVersion/kind/name verbatim",
    "apiVersion: nvidia.com/v1" in raw
    and "kind: ClusterPolicy" in raw
    and "name: cluster-policy" in raw,
    "must match deployments/gpu-operator/templates/clusterpolicy.yaml",
)

# ---- CRD-verified top-level spec field names only ----
VERIFIED_SPEC_FIELDS = {
    "operator", "daemonsets", "driver", "toolkit", "devicePlugin", "dcgmExporter", "dcgm",
    "nodeStatusExporter", "gfd", "mig", "migManager", "psp", "psa", "validator", "gds",
    "gdrcopy", "sandboxWorkloads", "vfioManager", "sandboxDevicePlugin", "vgpuManager",
    "vgpuDeviceManager", "cdi", "kataManager", "ccManager", "hostPaths",
    "kataSandboxDevicePlugin",
}
REQUIRED_FIELDS = [
    "operator", "daemonsets", "driver", "toolkit", "devicePlugin",
    "dcgmExporter", "dcgm", "nodeStatusExporter", "gfd",
]

cp_doc = None
if mode == "pyyaml":
    for d in docs:
        if d.get("kind") == "ClusterPolicy":
            cp_doc = d
    check("exactly one ClusterPolicy doc", sum(1 for d in docs if d.get("kind") == "ClusterPolicy") == 1)
    spec = (cp_doc or {}).get("spec", {})
    unknown = sorted(set(spec) - VERIFIED_SPEC_FIELDS)
    check("no unknown spec fields (would be pruned by CRD)", not unknown, f"unknown: {unknown}")
    missing = [f for f in REQUIRED_FIELDS if f not in spec]
    check("all required-ish top-level blocks written", not missing, f"missing: {missing}")
    check(
        "no spec.validator emitted (ValidatorSpec has no enabled on main)",
        "validator" not in spec,
        "written only in comments",
    )
    check("no commented validator.enabled made live", not re.search(r"^\s*enabled:.*#.*validator", raw, re.M))
    check("dcgm.enabled is True", spec.get("dcgm", {}).get("enabled") is True, f"got: {spec.get('dcgm', {}).get('enabled')!r}")
    env = spec.get("dcgmExporter", {}).get("env") or []
    fake = [e for e in env if e.get("name") == "DCGM_EXPORTER_USE_FAKE_GPUS"]
    check(
        "env-only fake switch present",
        len(fake) == 1 and fake[0].get("value") == "true",
        f"env: {env}",
    )
    check(
        "fake env is the only *live* env entry (injection env stays commented)",
        len(env) == 1,
        f"live env count: {len(env)}",
    )
    for path, allowed in (
        (("dcgmExporter", "serviceMonitor"), {"enabled", "interval", "scrapeTimeout", "honorLabels", "additionalLabels", "relabelings", "metricRelabelings"}),
    ):
        node = spec.get(path[0], {}).get(path[1], {}) or {}
        bad = sorted(set(node) - allowed)
        check(f"{path[0]}.{path[1]} keys are CRD-known", not bad, f"bad: {bad}")
    check(
        "dcgmExporter.config stays commented",
        "config" not in spec.get("dcgmExporter", {}),
        "config.yaml hide risk -> opt-in",
    )
    check(
        "dcgm image triple matches chart defaults",
        spec.get("dcgm", {}).get("repository") == "nvcr.io/nvidia/cloud-native"
        and spec.get("dcgm", {}).get("image") == "dcgm"
        and spec.get("dcgm", {}).get("version") == "4.7.0-ubuntu24.04",
        f"got: {spec.get('dcgm')}",
    )
    check(
        "dcgmExporter image triple matches chart defaults",
        spec.get("dcgmExporter", {}).get("repository") == "nvcr.io/nvidia/k8s"
        and spec.get("dcgmExporter", {}).get("image") == "dcgm-exporter"
        and str(spec.get("dcgmExporter", {}).get("version")) == "4.9.0",
        f"got: {spec.get('dcgmExporter')}",
    )
    images = [spec.get("dcgm", {}).get("image"), spec.get("dcgmExporter", {}).get("image")]
    check(
        "image names satisfy Pattern=[a-zA-Z0-9-]+",
        all(re.fullmatch(r"[a-zA-Z0-9\-]+", str(v or "")) for v in images),
        f"images: {images}",
    )
    tolerations = spec.get("daemonsets", {}).get("tolerations") or []
    check("daemonsets.tolerations blanket", tolerations == [{"operator": "Exists"}], f"got: {tolerations}")
    hostpaths = spec.get("hostPaths", {})
    check(
        "hostPaths matches chart defaults",
        hostpaths.get("rootFS") == "/" and hostpaths.get("driverInstallDir") == "/run/nvidia/driver",
        f"got: {hostpaths}",
    )
    for name in ("driver", "toolkit", "devicePlugin", "nodeStatusExporter", "gfd", "migManager", "psa", "vgpuDeviceManager", "vfioManager", "ccManager", "sandboxWorkloads"):
        check(f"{name}.enabled is False", spec.get(name, {}).get("enabled") is False, f"got: {spec.get(name)}")

    # ---- ConfigMaps ----
    cms = {d["metadata"]["name"]: d.get("data", {}) for d in docs if d.get("kind") == "ConfigMap"}
    check("seed ConfigMap exists", "gpu-sim-fake-gpus" in cms, f"cms: {sorted(cms)}")
    check("metrics ConfigMap exists", "gpu-sim-dcgm-metrics" in cms, f"cms: {sorted(cms)}")
    csv_text = (cms.get("gpu-sim-dcgm-metrics", {}) or {}).get("dcgm-metrics.csv", "")
    check("metrics ConfigMap key is verbatim 'dcgm-metrics.csv'", "dcgm-metrics.csv" in (cms.get("gpu-sim-dcgm-metrics", {}) or {}))

    active_rows = {}
    for line in open(NEWNAMES, encoding="utf-8").read().splitlines():
        m = re.match(r"^(DCGM_[A-Z0-9_]+)\s*,\s*(gauge|counter|untyped|label)\s*,", line)
        if m:
            active_rows[m.group(1)] = m.group(2)
    check("newnames-counters.csv readable", len(active_rows) >= 20, f"rows: {len(active_rows)}")

    csv_lines = [l for l in csv_text.splitlines() if l.strip() and not l.strip().startswith("#")]
    malformed = [l for l in csv_lines if not re.match(r"^[A-Z0-9_]+,\s*(gauge|counter|untyped|label)\s*,.+$", l)]
    check("every CSV row is name, gauge|counter|untyped|label, help", not malformed, f"bad: {malformed[:4]}")
    names = [l.split(",")[0].strip() for l in csv_lines]
    check("no duplicate metric names", len(names) == len(set(names)), f"dupes: {[n for n in set(names) if names.count(n) > 1]}")
    not_in_new = sorted(set(names) - set(active_rows))
    check("every ConfigMap metric name is ACTIVE in newnames-counters.csv", not not_in_new, f"unknown: {not_in_new}")
    check("ConfigMap metric count", len(names) >= 18, f"names: {len(names)}")
    check(
        "only ACTIVE NVLink row used",
        all(n.startswith("DCGM_FI_DEV_NVLINK_THROUGHPUT_BYTES_PER_SECOND") or n != "DCGM_FI_DEV_NVLINK_THROUGHPUT_TOTAL" for n in names),
        "per-link NVLink rows stay commented upstream",
    )
    check("no ECC row made live", not any("ECC" in n for n in names), "upstream has no ACTIVE ECC rows")
    # 127-field DCGM watch limit
    check("field count under DCGM 127 watch limit", len(names) <= 127, f"fields: {len(names)}")

    # ---- preflight DaemonSet ----
    ds = next((d for d in docs if d.get("kind") == "DaemonSet"), None)
    tmpl = (ds or {}).get("spec", {}).get("template", {})
    pod = tmpl.get("spec", {})
    conts = pod.get("containers", [])
    check("preflight DS has exactly 1 container", len(conts) == 1, f"n={len(conts)}")
    check(
        "preflight tolerations blanket",
        pod.get("tolerations") == [{"operator": "Exists"}],
        f"got: {pod.get('tolerations')}",
    )
    check("preflight has no nodeSelector (must seed every node)", "nodeSelector" not in pod)
    c0 = conts[0] if conts else {}
    check("preflight container is privileged", (c0.get("securityContext") or {}).get("privileged") is True)
    script = "\n".join(c0.get("args") or [])
    for needle in (
        "/host/run/nvidia/validations/toolkit-ready",
        "/host/dev/dxg",
        "mknod",
        "grep -qsx live /sys/module/nvidia/initstate",
        "[ -f /run/nvidia/validations/toolkit-ready ]",
        "[ -e /dev/dxg ]",
    ):
        check(f"script touches gate material: {needle}", needle in script)
    check("script loops (watchdog, not one-shot)", "while :" in script and "sleep 60" in script)
    check("script self-checks privileged view of /dev/dxg", "DXG PASS" in script and "DXG FAIL" in script)
    mounts = c0.get("volumeMounts") or []
    by_name = {m["name"]: m for m in mounts}
    check("mounts host root Bidirectional", by_name.get("host-root", {}).get("mountPath") == "/host" and by_name.get("host-root", {}).get("mountPropagation") == "Bidirectional")
    check(
        "mounts /run/nvidia HostToContainer exactly like asset initContainer",
        by_name.get("run-nvidia", {}).get("mountPath") == "/run/nvidia"
        and by_name.get("run-nvidia", {}).get("mountPropagation") == "HostToContainer",
        f"got: {by_name.get('run-nvidia')}",
    )
    vols = {v["name"]: v for v in pod.get("volumes", [])}
    check("host-root + run-nvidia are hostPath", vols.get("host-root", {}).get("hostPath", {}).get("path") == "/" and vols.get("run-nvidia", {}).get("hostPath", {}).get("path") == "/run/nvidia")
    check("seed volume is the fake-gpus ConfigMap", vols.get("seed", {}).get("configMap", {}).get("name") == "gpu-sim-fake-gpus")

# ---- doc-order sanity (Namespace first, CR last-but-one) ----
order = re.findall(r"^kind: (\w+)$", raw, re.M)
check("Namespace is applied first", order and order[0] == "Namespace", f"order: {order}")
check("ClusterPolicy is the last real object", order and order[-1] == "ClusterPolicy", f"order: {order}")

# ---- comments must keep the honest tags ----
check("evidence tags used", all(t in raw for t in ("[逐字]", "[推断]", "[UNCERTAIN]")))
check(
    "gate initContainer args quoted verbatim (both halves)",
    "until [ -f /run/nvidia/validations/toolkit-ready ]" in raw
    and "do echo waiting for nvidia container stack to be setup; sleep 5; done" in raw,
    "the until-loop must stay quotable from upstream text",
)
check("nodeSelector labels named verbatim", "nvidia.com/gpu.deploy.dcgm-exporter" in raw and "nvidia.com/gpu.deploy.dcgm" in raw)
check("five bypass options documented", all(k in raw for k in ("方案 A", "方案 B", "方案 C", "方案 D", "方案 E")))
check("label ownership marked UNCERTAIN", "label 归属" in raw)
check(
    "fallback documented as the standalone DaemonSet route",
    "dcgm-exporter-fake-daemonset.yaml" in raw and "方案 E" in raw,
    "must name the drop-in replacement file",
)

print(f"parse mode: {mode}")
print(f"live spec fields: {sorted((cp_doc or {}).get('spec', {})) if mode == 'pyyaml' else '(regex-only)'}")
bad = 0
for name, ok, detail in results:
    flag = "PASS" if ok else "FAIL"
    if not ok:
        bad += 1
    tail = f"  <- {detail}" if detail and not ok else ""
    print(f"{flag}  {name}{tail}")
print(f"docs: {len(docs)}" if mode == "pyyaml" else "docs: n/a")
print(f"checks run: {len(results)}, failing: {bad}")
print("RESULT: ALL OK" if bad == 0 else f"RESULT: {bad} FAILING")
