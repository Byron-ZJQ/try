"""Throwaway structural check for manifests.yaml.

Prefers real PyYAML when importable (system or .tmpdeps); otherwise falls back to a
small block-style YAML subset parser good enough to catch indentation/tab/structure bugs
in hand-written Kubernetes manifests, then runs the same semantic assertions.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WS = os.path.dirname(HERE)
for candidate in (os.path.join(WS, ".tmpdeps"),):
    if os.path.isdir(candidate):
        sys.path.insert(0, candidate)

MANIFEST = os.path.join(HERE, "manifests.yaml")
raw = open(MANIFEST, encoding="utf-8").read()

mode = "pyyaml"
try:
    import yaml  # type: ignore

    docs = list(yaml.safe_load_all(raw))
except ImportError:
    mode = "mini-parser"
    docs = None


def strip_comment(line):
    out = []
    quote = None
    i = 0
    while i < len(line):
        char = line[i]
        if quote:
            out.append(char)
            if char == "\\" and quote == '"' and i + 1 < len(line):
                out.append(line[i + 1])
                i += 2
                continue
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
            out.append(char)
        elif char == "#" and (i == 0 or line[i - 1] in " \t"):
            break
        else:
            out.append(char)
        i += 1
    return "".join(out).rstrip()


def load_mini(text):
    problems = []
    logical = []
    for number, original in enumerate(text.split("\n"), 1):
        if "\t" in original[:len(original) - len(original.lstrip())]:
            problems.append("line %d: tab used for indentation" % number)
        content = strip_comment(original)
        if not content.strip():
            continue
        if content.strip() == "---":
            logical.append(("DOC", 0, None, number))
            continue
        if content.strip() in ("...",):
            continue
        indent = len(content) - len(content.lstrip(" "))
        logical.append(("LINE", indent, content.strip(), number))

    parsed = []
    stack = []  # (indent, container, key_or_None)

    def container_for(indent):
        while stack and stack[-1][0] > indent:
            stack.pop()
        return stack[-1] if stack and stack[-1][0] == indent else None

    root_docs = []
    current_doc = None
    i = 0
    while i < len(logical):
        kind, indent, content, number = logical[i]
        if kind == "DOC":
            current_doc = {}
            root_docs.append(current_doc)
            stack = []
            i += 1
            continue
        if current_doc is None:
            current_doc = {}
            root_docs.append(current_doc)
        top = container_for(indent)
        if content.startswith("- "):
            body = content[2:].strip()
            if top is None or not isinstance(top[1], list):
                problems.append("line %d: sequence item where a %s was expected (indent %d)"
                                % (number, type(top[1]).__name__ if top else "nothing", indent))
                i += 1
                continue
            if re.match(r'^[A-Za-z_][\w.-]*:(\s|$)', body):
                item = {}
                top[1].append(item)
                key, _, value = body.partition(":")
                value = value.strip()
                if value:
                    item[key.strip()] = parse_scalar(value)
                else:
                    sub, i = parse_block_from(i + 1, indent + 2, item, problems)
                    continue
                i = sub if isinstance(sub, int) else i + 1
                continue
            top[1].append(parse_scalar(body))
            i += 1
            continue
        match = re.match(r'^("[^"]+"|[A-Za-z_][\w.\-/]*):(?:\s+(.*))?$', content)
        if not match:
            problems.append("line %d: cannot parse as mapping entry: %.60s" % (number, content))
            i += 1
            continue
        key, value = match.group(1).strip("\""), (match.group(2) or "").strip()
        if top is None or not isinstance(top[1], dict):
            problems.append("line %d: mapping key %r where a %s was expected (indent %d)"
                            % (number, key, type(top[1]).__name__ if top else "nothing", indent))
            i += 1
            continue
        if value in ("|", "|-", ">", ">-", "|+", "|+"):
            block = []
            j = i + 1
            while j < len(logical):
                k2, ind2, c2, n2 = logical[j]
                if ind2 <= indent:
                    break
                block.append(c2)
                j += 1
            top[1][key] = "\n".join(block) + ("\n" if value.endswith("+") else "")
            i = j
            continue
        if value == "":
            nxt = logical[i + 1] if i + 1 < len(logical) else None
            if nxt and nxt[0] > indent and nxt[2].startswith("- "):
                new_list = []
                top[1][key] = new_list
                stack.append((indent + 2, new_list, key))
                i += 1
                continue
            if nxt and nxt[0] > indent:
                new_map = {}
                top[1][key] = new_map
                stack.append((indent + 2, new_map, key))
                i += 1
                continue
            top[1][key] = None
            i += 1
            continue
        top[1][key] = parse_scalar(value)
        i += 1
        continue

    def parse_block_from(start, indent, holder, problems):
        j = start
        while j < len(logical):
            k2, ind2, c2, n2 = logical[j]
            if ind2 < indent:
                break
            if ind2 > indent:
                problems.append("line %d: unexpected deeper indent (%d > %d)" % (n2, ind2, indent))
                j += 1
                continue
            match = re.match(r'^("[^"]+"|[A-Za-z_][\w.\-/]*):(?:\s+(.*))?$', c2)
            if not match:
                problems.append("line %d: cannot parse as mapping entry: %.60s" % (n2, c2))
                j += 1
                continue
            key, value = match.group(1).strip("\""), (match.group(2) or "").strip()
            if value == "":
                nxt = logical[j + 1] if j + 1 < len(logical) else None
                if nxt and nxt[0] > indent and nxt[2].startswith("- "):
                    holder[key] = []
                    holder[key] = parse_seq_from(j + 1, nxt[0], problems)
                    j = holder[key][1] if isinstance(holder[key], tuple) else j + 1
                    break
                holder[key] = None
            else:
                holder[key] = parse_scalar(value)
            j += 1
        return holder, j

    def parse_seq_from(start, indent, problems):
        out = []
        j = start
        while j < len(logical):
            k2, ind2, c2, n2 = logical[j]
            if ind2 != indent or not c2.startswith("- "):
                break
            body = c2[2:].strip()
            item = {}
            out.append(item)
            match = re.match(r'^("[^"]+"|[A-Za-z_][\w.\-/]*):(?:\s+(.*))?$', body)
            if match:
                key, value = match.group(1).strip("\""), (match.group(2) or "").strip()
                if value:
                    item[key] = parse_scalar(value)
                    j += 1
                    continue
                sub, j = parse_block_from(j + 1, indent + 2, item, problems)
                continue
            item["__scalar__"] = parse_scalar(body)
            j += 1
        return out, j

    # The loop above is intentionally simple; run a second, recursive pass so nested
    # sequences under a key are actually populated.
    def deep_parse(lines, start, indent):
        value_lines = lines
        j = start
        first = value_lines[j]
        if first[2].startswith("- "):
            return parse_seq_from(j, indent, problems)
        return parse_map_from(j, indent, problems)

    def parse_map_from(start, indent, problems):
        out = {}
        j = start
        while j < len(value_lines):
            k2, ind2, c2, n2 = value_lines[j]
            if ind2 < indent:
                break
            if ind2 > indent:
                problems.append("line %d: unexpected deeper indent (%d > %d) inside mapping" % (n2, ind2, indent))
                j += 1
                continue
            if c2.startswith("- "):
                problems.append("line %d: sequence item at mapping indent" % n2)
                j += 1
                continue
            match = re.match(r'^("[^"]+"|[A-Za-z_][\w.\-/]*):(?:\s+(.*))?$', c2)
            if not match:
                problems.append("line %d: cannot parse mapping entry: %.60s" % (n2, c2))
                j += 1
                continue
            key, scalar = match.group(1).strip("\""), (match.group(2) or "").strip()
            if scalar in ("|", "|-", ">", ">-", "|+", "|+"):
                block = []
                j += 1
                while j < len(value_lines) and value_lines[j][1] > indent:
                    block.append(value_lines[j][2])
                    j += 1
                out[key] = "\n".join(block)
                continue
            if scalar:
                out[key] = parse_scalar(scalar)
                j += 1
                continue
            nxt = value_lines[j + 1] if j + 1 < len(value_lines) else None
            if nxt is None or nxt[1] <= indent:
                out[key] = None
                j += 1
                continue
            child_indent = nxt[1]
            child, j = deep_parse(value_lines, j + 1, child_indent)
            out[key] = child
            continue
        return out, j

    # rebuild documents recursively from the logical lines (authoritative path for assertions)
    logical2 = [item for item in logical]
    rebuilt = []
    idx = 0
    if logical2 and logical2[0][2] == "---":
        while idx < len(logical2):
            if logical2[idx][2] == "---":
                if idx + 1 < len(logical2) and logical2[idx + 1][1] > 0:
                    doc, idx2 = deep_parse(logical2, idx + 1, logical2[idx + 1][1])
                    rebuilt.append(doc)
                    idx = idx2
                    continue
                rebuilt.append({})
                idx += 1
                continue
            idx += 1
    else:
        doc, idx = deep_parse(logical2, 0, logical2[0][1] if logical2 else 0)
        rebuilt.append(doc)

    problems.append("NOTE: mini parser used - treat failures as hints, not gospel")
    return rebuilt, problems


def parse_scalar(text):
    if text.startswith('"') and text.endswith('"'):
        return json.loads(text)
    if text.startswith("'") and text.endswith("'"):
        return text[1:-1]
    if text in ("true", "false"):
        return text == "true"
    if text == "null" or text == "~":
        return None
    if re.match(r"^-?\d+$", text):
        return int(text, 8) if text.startswith("0") and len(text) > 1 else int(text)
    if re.match(r"^-?\d*\.\d+$", text):
        return float(text)
    return text


if mode == "mini-parser":
    docs, mini_problems = load_mini(raw)
else:
    mini_problems = []

assertions = []


def check(label, ok, detail=""):
    assertions.append("%-52s %s %s" % (label, "PASS" if ok else "FAIL", detail))


if not docs:
    print("MODE:", mode, "| no documents parsed")
    print("\n".join(mini_problems))
    sys.exit(1)

by_kind = {}
for doc in docs:
    if isinstance(doc, dict) and "kind" in doc:
        by_kind.setdefault(doc["kind"], []).append(doc)

check("documents parsed", True, "kinds=%s" % sorted({k for k in by_kind}))
check("kind: Namespace", len(by_kind.get("Namespace", [])) == 1)
check("kind: DaemonSet", len(by_kind.get("DaemonSet", [])) == 1)
check("kind: Service (headless)", by_kind.get("Service", [{}])[0].get("spec", {}).get("clusterIP") == "None")
check("kind: ServiceMonitor", len(by_kind.get("ServiceMonitor", [])) == 1)
check("kind: PrometheusRule", len(by_kind.get("PrometheusRule", [])) == 1)

ds = by_kind.get("DaemonSet", [{}])[0]
tmpl = ds.get("spec", {}).get("template", {})
pod = tmpl.get("spec", {})
container = (pod.get("containers") or [{}])[0]
ports = container.get("ports") or []
port_names = {p.get("name") for p in ports}
svc = by_kind.get("Service", [{}])[0]
sm = by_kind.get("ServiceMonitor", [{}])[0]
rule = by_kind.get("PrometheusRule", [{}])[0]

check("selector labels are a subset of pod labels",
      ds["spec"]["selector"]["matchLabels"].items() <= tmpl["metadata"]["labels"].items(),
      str(ds["spec"]["selector"]["matchLabels"]))
check("Service selector matches pod labels",
      svc["spec"]["selector"].items() <= tmpl["metadata"]["labels"].items())
check("container has a named metrics port on 9101", "metrics" in port_names and any(p.get("containerPort") == 9101 for p in ports),
      str(ports))
check("Service targetPort refers to a container port name",
      any(p.get("targetPort") in port_names for p in svc["spec"]["ports"]), str(svc["spec"].get("ports")))
check("ServiceMonitor endpoint port exists on the Service",
      any(e.get("port") in {p.get("name") for p in svc["spec"]["ports"]} for e in sm["spec"]["endpoints"]))
check("ServiceMonitor namespaceSelector covers gpu-sim",
      sm["spec"]["namespaceSelector"]["matchNames"] == ["gpu-sim"])
check("ServiceMonitor selects the Service labels",
      sm["spec"]["selector"]["matchLabels"].items() <= svc["metadata"]["labels"].items())
check("ServiceMonitor honorLabels set", all(e.get("honorLabels") is True for e in sm["spec"]["endpoints"]))
check("job relabel present", any(r.get("targetLabel") == "job" for e in sm["spec"]["endpoints"] for r in (e.get("relabelings") or [])))

cmd = (container.get("command") or []) + (container.get("args") or [])
check("container command+args is a real python invocation",
      len(cmd) == 2 and str(cmd[0]).endswith("python3") and str(cmd[1]).endswith("gpu_metrics_sim.py"), str(cmd))
check("readOnlyRootFilesystem + no-write-bytecode env",
      container.get("securityContext", {}).get("readOnlyRootFilesystem") is True
      and any(e.get("name") == "PYTHONDONTWRITEBYTECODE" for e in container.get("env", [])))
check("runAsNonRoot + drop ALL + RuntimeDefault",
      container.get("securityContext", {}).get("runAsNonRoot") is True
      and container.get("securityContext", {}).get("capabilities", {}).get("drop") == ["ALL"]
      and container.get("securityContext", {}).get("seccompProfile", {}).get("type") == "RuntimeDefault")
check("probes use the named metrics port",
      container.get("readinessProbe", {}).get("httpGet", {}).get("port") == "metrics"
      and container.get("livenessProbe", {}).get("httpGet", {}).get("port") == "metrics")
check("configMap volume mounts the script dir /app",
      any(v.get("configMap", {}).get("name") == "gpu-sim-script" for v in pod.get("volumes", []))
      and any(m.get("mountPath") == "/app" for m in container.get("volumeMounts", [])))
check("tolerations tolerate everything",
      any(t.get("operator") == "Exists" for t in pod.get("tolerations", [])))
check("HOSTNAME injected from spec.nodeName",
      any(e.get("name") == "HOSTNAME" and e.get("valueFrom", {}).get("fieldRef", {}).get("fieldPath") == "spec.nodeName"
          for e in container.get("env", [])))

env_names = {e.get("name") for e in container.get("env", [])}
script_text = open(os.path.join(HERE, "gpu_metrics_sim.py"), encoding="utf-8").read()
script_env = set(re.findall(r'en(?:v|v_num)\("([A-Z][A-Z0-9_]*)"', script_text))
check("every env var set in the DaemonSet is read by the script",
      bool(env_names) and all(name in script_env or name in
                               {"PYTHONDONTWRITEBYTECODE", "PYTHONUNBUFFERED", "POD_NAME", "HOSTNAME"}
                               for name in env_names),
      # 注意：[A-Z0-9_] 里的 0-9 不能省，MODEL_BAR1_TOTAL_MIB 这种带数字的名字以前会被截成 MODEL_BAR，
      # 于是白报一条 "unused in script"（脚本其实读了它）。
      "unused in script: %s" % sorted(n for n in env_names if n not in script_env and n not in
                                      {"PYTHONDONTWRITEBYTECODE", "PYTHONUNBUFFERED", "POD_NAME", "HOSTNAME"}))
numeric = {e["name"]: e.get("value") for e in container.get("env", []) if isinstance(e.get("value"), str)}
bad_numeric = []
NUMERIC_NAME = re.compile(r"(_MIB|_W|_C|_MAX|_LINKS|_COUNT|_PORT|_PROB|INTERVAL)$")
for name, value in numeric.items():
    if NUMERIC_NAME.search(name) or "GBPS" in name:
        if value != "auto" and not re.match(r"^-?\d+(\.\d+)?$", value):
            bad_numeric.append("%s=%r" % (name, value))
check("numeric-looking env values are plain numbers", not bad_numeric, str(bad_numeric))
check("env values are strings (Kubernetes requirement)",
      all(isinstance(e.get("value"), str) for e in container.get("env", []) if "value" in e))

groups = rule.get("spec", {}).get("groups", [])
rules = [r for g in groups for r in g.get("rules", [])]
check("PrometheusRule groups/rules", len(groups) == 2 and len(rules) >= 10,
      "groups=%d rules=%d" % (len(groups), len(rules)))
bad_rules = []
for r in rules:
    expr = r.get("expr")
    if not isinstance(expr, str) or not expr.strip():
        bad_rules.append("%s: empty expr" % r.get("alert"))
        continue
    if expr.count("(") != expr.count(")"):
        bad_rules.append("%s: unbalanced parentheses" % r.get("alert"))
    for var in ("{{ $labels.", "{{ $value"):
        if var in (r.get("annotations", {}) or {}).get("summary", "") + (r.get("annotations", {}) or {}).get("description", ""):
            pass
    val = r.get("for")
    if val is not None and not re.match(r"^\d+[smh]$", str(val)):
        bad_rules.append("%s: suspicious for=%r" % (r.get("alert"), val))
    severity = (r.get("labels") or {}).get("severity")
    if severity not in ("info", "warning", "critical"):
        bad_rules.append("%s: bad severity %r" % (r.get("alert"), severity))
check("every rule has expr / severity / sane 'for'", not bad_rules, "; ".join(bad_rules))

alert_names = [r["alert"] for r in rules]
check("alert names unique", len(alert_names) == len(set(alert_names)))

rule_metrics = set(re.findall(r"\b(DCGM_[A-Z0-9_]+)\b", " ".join(str(r.get("expr")) for r in rules)))
sys.path.insert(0, HERE)
os.environ["GPU_COUNT"] = "4"
import gpu_metrics_sim as sim  # noqa: E402

emitted = set(sim.Cluster().collect().keys()) | set(sim.METRIC_ORDER)
check("all metrics referenced by alerts are emitted", rule_metrics <= emitted,
      "missing: %s" % sorted(rule_metrics - emitted))

print("MODE:", mode)
if mini_problems:
    print("MINI-PARSER NOTES:")
    for item in mini_problems:
        print("  -", item)
print("\n".join(assertions))

# Aggregate verdict so the sweep loop can grep a single token (a line carries exactly one of
# PASS / FAIL, and labels never contain either word, so this split is unambiguous).
_failing = [a for a in assertions if "FAIL" in a and "PASS" not in a]
print("checks run: %d, failing: %d" % (len(assertions), len(_failing)))
print("RESULT: ALL OK" if not _failing else "RESULT: %d FAILING" % len(_failing))
