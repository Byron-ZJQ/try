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

docs = list(yaml.safe_load_all(open("gpu-sim/dcgm-exporter-fake-values.yaml", encoding="utf-8")))
assert len(docs) == 1, f"values docs={len(docs)}"
v = docs[0]
assert isinstance(v, dict), type(v)
assert v["arguments"] == ["--fake-gpus"], v.get("arguments")
assert v["image"]["tag"] == "4.9.0", v["image"]
assert isinstance(v["image"]["tag"], str)
assert v["tolerations"] == [{"operator": "Exists"}], v.get("tolerations")
sm = v["serviceMonitor"]
assert sm["enabled"] is True and sm["interval"] == "30s" and sm["honorLabels"] is True
assert set(v) <= {"image", "arguments", "tolerations", "serviceMonitor", "config", "extraEnv"}, set(v)

print("values keys:", sorted(v))
print("RESULT: ALL OK")
