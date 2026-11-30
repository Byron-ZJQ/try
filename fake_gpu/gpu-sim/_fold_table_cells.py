"""One-off fix (kept for the record): the 项目/核实结果 table at ~L554 is 2 columns, but six
late-appended rows carried a third 出处 cell. GFM drops cells beyond the header count, so those
citations never rendered. Fold each third cell into column 2 as "；**出处**：…".
"""
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
README = os.path.join(HERE, "README.md")

PAIRS = [
    ("`--configmap-data` 已 deprecated | release commit",
     "`--configmap-data` 已 deprecated；**出处**：release commit"),
    ("NVML 注入只造 GPU | `hack/task/test-e2e-mocks.sh`",
     "NVML 注入只造 GPU；**出处**：`hack/task/test-e2e-mocks.sh`"),
    ("这条按 [PARTIAL] 用 | `hack/bazel/stage-artifacts.sh`",
     "这条按 [PARTIAL] 用；**出处**：`hack/bazel/stage-artifacts.sh`"),
    ("因为取值语义还没核实 | `internal/pkg/counters/exporter_counters.go`",
     "因为取值语义还没核实；**出处**：`internal/pkg/counters/exporter_counters.go`"),
    ("const_fields.go” | `tests/cmd/e2e-dcgm-probe/",
     "const_fields.go”；**出处**：`tests/cmd/e2e-dcgm-probe/"),
    ("CR 的 | `api.github.com/users/pevik/repos?per_page=100`",
     "CR 的；**出处**：`api.github.com/users/pevik/repos?per_page=100`"),
]

raw = open(README, encoding="utf-8").read()
for old, new in PAIRS:
    n = raw.count(old)
    if n != 1:
        print("ABORT: pattern occurs %d times: %r" % (n, old[:60]))
        sys.exit(1)
for old, new in PAIRS:
    raw = raw.replace(old, new, 1)
with io.open(README, "w", encoding="utf-8", newline="\n") as fh:
    fh.write(raw)
print("folded %d third-column cells into column 2" % len(PAIRS))
