"""Static check of the two counters CSVs shipped here.

Catches the three ways a hand-written collectors file breaks in practice:
a typo in a field name (the exporter exits at startup naming the field),
a Prometheus type the exporter will not accept, and a name declared twice.
Also cross-checks both name generations against the simulator's own catalog so
a panel that mixes generations cannot silently point at a family we never emit.
"""
import csv
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gpu_metrics_sim as g

VALID_TYPES = ("gauge", "counter", "label")
FILES = ("oldnames-counters.csv", "newnames-counters.csv")
fails = []
info = []


def active_rows(path):
    rows = []
    with open(path, encoding="utf-8") as handle:
        reader = csv.reader([line.rstrip("\n") for line in handle if line.strip() and not line.lstrip().startswith("#")])
        for number, fields in enumerate(reader, 1):
            if len(fields) < 3:
                fails.append("%s row %d: expected 3 comma-separated fields, got %r" % (os.path.basename(path), number, fields))
                continue
            name = fields[0].strip()
            kind = fields[1].strip()
            if not name.startswith("DCGM_"):
                fails.append("%s row %d: field name %r does not start with DCGM_" % (os.path.basename(path), number, name))
            if kind not in VALID_TYPES:
                fails.append("%s row %d: bad prometheus type %r (want gauge|counter|label)" % (os.path.basename(path), number, kind))
            rows.append((name, kind))
    return rows


catalog = set(g.METRIC_ORDER)
sim_types = dict(g.METRIC_TYPES)
renames = dict((old, new) for new, old, _ in g.RENAMES_49)
paired = {}

for basename in FILES:
    rows = active_rows(os.path.join(HERE, basename))
    names = [name for name, _ in rows]
    duplicated = sorted({n for n in names if names.count(n) > 1})
    if duplicated:
        fails.append("%s declares the same field twice: %s" % (basename, ", ".join(duplicated)))
    unknown = []
    mistyped = []
    for name, kind in rows:
        if name not in catalog:
            unknown.append(name)
        elif kind != "label" and sim_types.get(name) != kind:
            mistyped.append("%s (csv says %s, exporter here is %s)" % (name, kind, sim_types.get(name)))
    # Not emitted here is fine and expected: these files are also fed to the real
    # exporter, and a couple of upstream rows (vGPU license, PCIe profiling bytes) are
    # outside what this simulator models. A type mismatch is likewise informational,
    # because these CSVs are verbatim upstream copies and upstream decides the type.
    if unknown:
        info.append("%s lists rows this simulator does not emit (real exporter only): %s"
                    % (basename, ", ".join(sorted(unknown))))
    if mistyped:
        info.append("%s type differs from this simulator (upstream CSV wins for the real exporter): %s"
                    % (basename, "; ".join(sorted(mistyped))))
    # Count *commented-out catalog rows*, not prose. The header prose quotes field names a lot
    # (it is a provenance log), so counting every comment line containing "DCGM_" made the number
    # move every time documentation was added. A commented row looks like:
    #   # DCGM_FI_DEV_GPU_TEMP_CELSIUS, gauge, GPU temperature (in C).
    info.append("%s: %d active rows, %d commented rows (prose comments not counted)" % (
        basename, len(rows),
        sum(1 for line in open(os.path.join(HERE, basename), encoding="utf-8")
            if re.match(r"^#\s*DCGM_[A-Z0-9_]+\s*,\s*(gauge|counter|untyped|label)\b", line))))
    paired[basename] = set(names)

# A panel that mixes generations is only safe if both families exist here.
old_active, new_active = paired[FILES[0]], paired[FILES[1]]
both = sorted(old_active & new_active)
same_name = [n for n in both if n not in set(renames.values())]
if same_name:
    info.append("names active in BOTH csv files (same spelling, same units expected): %s" % ", ".join(same_name))
one_sided_old = sorted(old_active - set(renames) - new_active)
if one_sided_old:
    info.append("old-only names with no 4.9 counterpart in these files: %s" % ", ".join(one_sided_old))
one_sided_new = sorted(new_active - set(renames.values()) - old_active)
if one_sided_new:
    info.append("4.9-only names with no 3.x counterpart in these files: %s" % ", ".join(one_sided_new))

for line in info:
    print("note: " + line)
if fails:
    for line in fails:
        print("FAIL: " + line)
    sys.exit(1)
print("RESULT: ALL OK")
