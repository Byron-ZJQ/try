"""README structure check: fenced blocks balanced, every markdown table row matches its
header's column count (an unescaped pipe inside a code span silently splits a cell)."""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
README = os.path.join(HERE, "README.md")
lines = open(README, encoding="utf-8").read().splitlines()

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))


fence_lines = [i + 1 for i, l in enumerate(lines) if l.lstrip().startswith("```")]
check("fence count even (all code blocks closed)", len(fence_lines) % 2 == 0, f"fences: {len(fence_lines)}")

inside = False
unclosed = None
for i, l in enumerate(lines):
    if l.lstrip().startswith("```"):
        inside = not inside
        if not inside:
            unclosed = None
    elif inside:
        unclosed = i + 1
check("no fence left open at EOF", unclosed is None, f"open from line {unclosed}")

# language tag sanity: every opening fence should carry a tag or none consistently
open_tags = []
inside = False
for i, l in enumerate(lines):
    s = l.strip()
    if s.startswith("```"):
        if not inside:
            open_tags.append((i + 1, s[3:].strip()))
        inside = not inside
untagged = [n for n, tag in open_tags if not tag]
check("opening fences carry a language tag", not untagged, f"untagged at lines: {untagged[:6]}")

# Fenced code blocks are not markdown: a shell line like "  | jq -r ..." inside a ```bash
# block must not be mistaken for a table row, and example links inside code are not links.
in_fence = [False] * len(lines)
inside = False
for i, l in enumerate(lines):
    if l.lstrip().startswith("```"):
        inside = not inside
        in_fence[i] = True  # the fence lines themselves are excluded from table/link scans
        continue
    in_fence[i] = inside

# ---- markdown tables: every row in a block must match the header column count ----
def pipes(line):
    return len(re.findall(r"(?<!\\)\|", line))


def unescape_ok(line):
    # `\|` is the only legal escape we rely on inside table cells
    return re.sub(r"\\\|", "", line)


blocks = []
start = None
for i, l in enumerate(lines):
    if l.lstrip().startswith("|") and not in_fence[i]:
        if start is None:
            start = i
    else:
        if start is not None:
            blocks.append((start, i - 1))
            start = None
if start is not None:
    blocks.append((start, len(lines) - 1))

mismatch = []
separator_missing = []
for a, b in blocks:
    header_n = pipes(lines[a])
    sep = lines[a + 1].strip() if a + 1 <= b else ""
    if not re.match(r"^\|[\s:|-]+\|$", sep):
        separator_missing.append(a + 1)
    for i in range(a + 1, b + 1):
        row = unescape_ok(lines[i])
        if pipes(row) != header_n:
            mismatch.append((i + 1, pipes(row), header_n, lines[i][:50]))

check("every table block has a --- separator row", not separator_missing, f"headers at lines: {separator_missing[:6]}")
check("every table row matches its header column count", not mismatch, f"bad rows: {mismatch[:4]}")
check("at least one table found", len(blocks) >= 1, "no tables?")

# ---- link targets that we generate ourselves must exist ----
own_files = set(os.listdir(HERE))
missing_targets = set()
prose = "\n".join("" if in_fence[i] else l for i, l in enumerate(lines))
for m in re.finditer(r"\]\(([^)#][^)]*)\)", prose):
    t = m.group(1).strip()
    if "://" in t:
        continue
    if t not in own_files:
        missing_targets.add(t)
check("all local markdown link targets exist in the folder", not missing_targets, f"missing: {sorted(missing_targets)[:8]}")

headings = [i + 1 for i, l in enumerate(lines) if l.startswith("## ")]
check("top-level sections present", len(headings) >= 10, f"H2 count: {len(headings)}")

bad = 0
for name, ok, detail in results:
    flag = "PASS" if ok else "FAIL"
    if not ok:
        bad += 1
    tail = f"  <- {detail}" if detail and not ok else ""
    print(f"{flag}  {name}{tail}")
print(f"tables: {len(blocks)}  fences: {len(fence_lines)}  H2: {len(headings)}  lines: {len(lines)}")
print("checks run: %d, failing: %d" % (len(results), bad))
print("RESULT: ALL OK" if bad == 0 else f"RESULT: {bad} FAILING")
