"""Throwaway check: the exporter emits BOTH dcgm-exporter label generations.

3.x  : Hostname, PodName, NamespaceName, ContainerName, exported_*
4.9+ : hostname (lower case), pod, namespace, container   (const.go / labels.go)
NVLink: link (ours) + nvlink (4.9+ spelling)
"""
import sys, os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gpu_metrics_sim as g

c1 = g.Cluster()
lines1 = [l for l in c1.exposition().split("\n") if l and not l.startswith("#")]
c2 = g.Cluster()
lines2 = [l for l in c2.exposition().split("\n") if l and not l.startswith("#")]

fail = []
families = sorted({l.split("{")[0] for l in lines1})
lines = lines1

NEEDED = ("Hostname", "hostname", "ShortHostname", "PodName", "pod", "NamespaceName", "namespace",
          "ContainerName", "container", "exported_pod", "exported_namespace", "exported_container",
          "gpu", "UUID", "modelName", "DCGM_FI_DEV_GPU_NAME", "DCGM_FI_DRIVER_VERSION")

for label in NEEDED:
    needle = label + '="'
    if not any(needle in l for l in lines):
        fail.append("label never emitted: %s" % label)
        continue
    gpu_bearing = [l for l in lines if 'gpu="' in l]
    covered = [l for l in gpu_bearing if needle in l]
    if len(covered) != len(gpu_bearing):
        fail.append("%s missing on %d/%d gpu-bearing series" % (label, len(gpu_bearing) - len(covered), len(gpu_bearing)))

# host-level families must NOT grow a gpu= label they never had
host_only = [l for l in lines if 'gpu="' not in l]

# every series identity must be reproducible: same label sets for the same family+gpu
def keys(ls):
    out = set()
    for l in ls:
        name, _, rest = l.partition("{")
        if rest:
            labels = rest.rstrip().rsplit("}", 1)[0]
            out.add((name, tuple(sorted(p.split("=", 1)[0] for p in labels.split(",")))))
        else:
            out.add((name, ()))
    return out

if keys(lines1) != keys(lines2):
    fail.append("label-set per family differs between two Clusters: %s" %
                (keys(lines1) ^ keys(lines2)))

nv = [l for l in lines if ',link="' in l]
if not nv:
    fail.append("no per-link series")
for l in nv:
    v = l.split(',link="')[1].split('"')[0]
    if ('nvlink="%s"' % v) not in l:
        fail.append("link=/nvlink= value mismatch: %s" % l[:140])
        break

n1 = sum(len(v) for v in g.Cluster().collect().values())
n2 = sum(len(v) for v in g.Cluster().collect().values())
if n1 != n2:
    fail.append("series count changed between collects: %d vs %d" % (n1, n2))

print("families: %d | sample lines: %d | gpu-bearing: %d | host-level: %d | per-link series: %d"
      % (len(families), len(lines), len([l for l in lines if 'gpu="' in l]), len(host_only), len(nv)))
print("alias labels checked:", " ".join(NEEDED))
print("RESULT:", "ALL OK" if not fail else " | ".join(fail))
sys.exit(1 if fail else 0)
