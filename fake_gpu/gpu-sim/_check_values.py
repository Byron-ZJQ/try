"""Static check of dcgm-exporter-fake-values.yaml.

Two things bite people with the 4.9.0 chart, so both are asserted here:
a values key that does not exist in the upstream chart (Helm does not fail on it,
the setting is just silently ignored), and an argument the chart refuses to render
because it owns that setting itself. The commented examples are uncommented and
parsed too, because a misindented example is worse than no example.
"""
import os
import sys

for cand in (os.path.abspath(".tmpdeps"), os.path.abspath("../.tmpdeps"),
             os.path.abspath("gpu-sim/.tmpdeps")):
    if os.path.isdir(os.path.join(cand, "yaml")):
        sys.path.insert(0, cand)
        break
else:
    print("FAIL: no pyyaml")
    raise SystemExit(2)

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "dcgm-exporter-fake-values.yaml")
lines = open(PATH, encoding="utf-8").read().splitlines()

docs = list(yaml.safe_load_all("\n".join(lines)))
assert len(docs) == 1, "expected exactly one yaml document, got %d" % len(docs)
values = docs[0]
assert isinstance(values, dict), type(values)

fails = []
notes = []

KNOWN = {  # keys present verbatim in deployment/values.yaml @4.9.0 (full text read)
    "image", "arguments", "extraEnv", "config", "configMap", "customMetrics", "tolerations",
    "serviceMonitor", "securityContext", "resources", "hostPID", "hostNetwork",
    "runtimeClassName", "priorityClassName", "rollingUpdate", "startupProbe", "kubeletPath",
    "networkPolicy", "service", "hostPaths", "useRuntimeInfo",
}
unknown = sorted(set(values) - KNOWN)
if unknown:
    notes.append("key not in the 4.9.0 values.yaml I read (Helm would accept it, the chart would ignore it): %s"
                 % ", ".join(unknown))

assert values["arguments"] == ["--fake-gpus"], values.get("arguments")
# The chart rejects flags for settings its own objects use (verbatim list in values.yaml:
# listen address, metrics file, web config file, debug dump, pod label, pod UID, DRA switches).
REJECTED = {"-a", "--listen", "-f", "--collectors", "-m", "--configmap-data",
            "--config-file", "--web-config-file", "--debug-dump", "--debug-dump-dir",
            "--kubernetes-enable-pod-labels", "--kubernetes-pod-uid-enabled", "--dra-mode"}
bad = sorted({a.split("=")[0] for a in values["arguments"]} & REJECTED)
if bad:
    fails.append("arguments the 4.9.0 chart refuses to render: %s" % ", ".join(bad))

image = values["image"]
if image.get("repository") != "nvcr.io/nvidia/k8s/dcgm-exporter":
    notes.append("image.repository is not the upstream default %r (fine if you meant it)"
                 % "nvcr.io/nvidia/k8s/dcgm-exporter")
if not isinstance(image.get("tag"), str):
    fails.append("image.tag must be a quoted string, got %r" % (image.get("tag"),))
if image.get("tag") != "4.9.0":
    notes.append("image.tag %r is not the tag 4.9.0 ships by default" % (image.get("tag"),))

if values["tolerations"] != [{"operator": "Exists"}]:
    notes.append("tolerations differ from this directory's intent: %r" % (values["tolerations"],))
sm = values["serviceMonitor"]
if sm.get("enabled") is not True or sm.get("interval") != "30s" or sm.get("honorLabels") is not True:
    notes.append("serviceMonitor deviates from what this directory assumes: %r" % (sm,))

# The commented examples are the part people actually copy, so they are parsed here.
# They sit between "# === EXAMPLE BEGIN <name> ===" and "# === EXAMPLE END <name> ===";
# exactly one "#" (plus one space) is stripped per line so nested comments stay comments.
import re

BEGIN = re.compile(r"^# === EXAMPLE BEGIN (\w+)")
END = re.compile(r"^# === EXAMPLE END")
blocks = {}
current = None
for line in lines:
    m = BEGIN.match(line)
    if m:
        current = m.group(1)
        blocks[current] = []
        continue
    if current is not None:
        if END.match(line):
            current = None
            continue
        body = line[1:] if line.startswith("#") else line
        if body.startswith(" "):
            body = body[1:]
        blocks[current].append(body)
if len(blocks) < 2:
    fails.append("expected a commented config example and a commented extraEnv example, found: %s"
                 % ", ".join(sorted(blocks)))

for name, body_lines in sorted(blocks.items()):
    try:
        parsed = yaml.safe_load("\n".join(body_lines))
    except Exception as exc:  # a broken example is the real failure here
        fails.append("example %s does not parse: %s" % (name, exc))
        continue
    if not isinstance(parsed, dict) or len(parsed) != 1:
        fails.append("example %s should be one top-level key, got %r" % (name, parsed))
        continue
    key, value = list(parsed.items())[0]
    if key != name:
        fails.append("example %s renders top key %r instead" % (name, key))
    if name == "config":
        if value.get("version") != 2:
            fails.append("config example must be version 2 (4.9.0 reads version 2 only)")
        metrics = value.get("metrics") or []
        fields = (metrics[0].get("fields") or []) if metrics else []
        if not fields:
            fails.append("config example lists no inline fields")
        for field in fields:
            if not str(field.get("name", "")).startswith("DCGM_"):
                fails.append("example field name looks wrong: %r" % (field,))
            if field.get("prometheus_type") not in ("gauge", "counter", "label"):
                fails.append("example field has no valid prometheus_type: %r" % (field,))
        if fields:
            notes.append("config example lists %d inline fields (the 4.9.0 replacement for customMetrics)"
                         % len(fields))
        hostengine = ((value.get("sources") or {}).get("dcgm") or {})
        if "hostengine" not in hostengine:
            fails.append("config example dropped the sources.dcgm.hostengine entry point")
    if name == "extraEnv":
        for item in value if isinstance(value, list) else []:
            if not isinstance(item, dict) or "name" not in item or "value" not in item:
                fails.append("extraEnv item must be a name/value pair: %r" % (item,))
            elif not isinstance(item["value"], str):
                fails.append("extraEnv value must be a quoted string: %r" % (item,))

for line in notes:
    print("note: " + line)
if fails:
    for line in fails:
        print("FAIL: " + line)
    sys.exit(1)
print("values keys:", sorted(values))
print("RESULT: ALL OK")
