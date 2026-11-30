# 路线 3：无驱动、无 DCGM 的「假 GPU / 假 NVLink」监控栈（Prometheus + Grafana）

在**没有 NVIDIA GPU、也没有 NVIDIA 驱动**的 Ubuntu 节点上，直接产出与真实 `dcgm-exporter` 同名同标签的
`DCGM_FI_DEV_*` / `DCGM_FI_DEV_NVLINK_*` 指标，于是 Prometheus、告警规则、社区 Grafana 面板都能原样使用。

## 目录内容

| 文件 | 作用 |
| --- | --- |
| [gpu_metrics_sim.py](gpu_metrics_sim.py) | 46 个指标族，纯 Python 标准库（不需要 pip 装任何东西），HTTP 模式 + node_exporter textfile 模式 |
| [manifests.yaml](manifests.yaml) | Namespace + DaemonSet + Headless Service + ServiceMonitor + PrometheusRule（14 条 GPU/NVLink 告警） |
| [dashboard.json](dashboard.json) | Grafana 面板（19 个 panel，3 个变量：datasource / node / gpu） |
| [dcgm-exporter-fake-values.yaml](dcgm-exporter-fake-values.yaml) | 路线 1（官方 dcgm-exporter 的 fake-GPU）的 Helm values，只写了核实存在的 key（见第 11 节） |
| [dcgm-exporter-fake-daemonset.yaml](dcgm-exporter-fake-daemonset.yaml) | 路线 1 的**不用 Helm**版本：从官方 `deployment/examples/dcgm-exporter.yaml` 抄来，只改 6 处，自带旧名 CSV 的 ConfigMap + Service + ServiceMonitor |
| [oldnames-counters.csv](oldnames-counters.csv) | 3.x 时代的默认指标清单（逐字抄自上游），用来让 4.9.0 继续吐旧名、好复用本目录的面板和告警 |
| [_smoke.py](_smoke.py), [_e2e.py](_e2e.py), [_alias_check.py](_alias_check.py), [_check_dash.py](_check_dash.py), [_check_yaml.py](_check_yaml.py), [_check_fakedm.py](_check_fakedm.py), [_probe_env.py](_probe_env.py) | 本机自测/结构校验脚本（可选，不属于部署内容；跑法见第 0 节） |

---

## ⚠ 先确认指标命名代（导入任何面板/告警前必读）

dcgm-exporter 的指标名换过三代，**面板必须和 exporter 同一代，否则图全是空的**：

| 代 | 典型指标名 | 现状 |
| --- | --- | --- |
| 1.x | `dcgm_gpu_utilization`、`dcgm_nvlink_bandwidth_total` | 对应 `etc/1.x-compatibility-metrics.csv`，文件头原文："Deprecated: this file will be removed in a later release. Use default-counters.csv and update dashboards and alerts to its metric names." |
| **3.x** | `DCGM_FI_DEV_GPU_UTIL`、`DCGM_FI_DEV_GPU_TEMP`、`DCGM_FI_DEV_FB_USED`、`DCGM_FI_DEV_POWER_USAGE`、`DCGM_FI_DEV_NVLINK_BANDWIDTH_TOTAL` | **本目录整体按这一代写**（exporter、面板、告警三者自洽） |
| 4.x | `DCGM_FI_DEV_GPU_UTIL_RATIO`、`DCGM_FI_DEV_GPU_TEMP_CELSIUS`、`MEMORY_TEMP_CELSIUS`、`SM_CLOCK_HERTZ`、`MEMORY_CLOCK_HERTZ`、`BOARD_POWER_WATTS`、`GPU_ENERGY_JOULES_TOTAL` | 官方 4.x（也就是你要装的 `4.9.0`）用的新命名 |

都已逐字核实的事实：

- 社区下载量最大的那份面板（grafana.com **12239**，slug `nvidia-dcgm-exporter-dashboard`，`"uid": "Oxed_c6Wz"`，4200+ 万下载）**rev 2 用的就是 3.x 名字** → 它和本目录的 exporter/面板/告警天然对齐。
- NVIDIA 仓库自带的 `grafana/dcgm-exporter-dashboard.json` 是**同一个 dashboard 的新命名版**（`"gnetId": 12239`，但表达式已是 `DCGM_FI_DEV_GPU_TEMP_CELSIUS{instance=~"$instance", gpu=~"$gpu"}`，变量取 `label_values(DCGM_FI_DEV_GPU_TEMP_CELSIUS, gpu)`）→ 导入时别拿错版本。
- 改名**就发生在 4.9.0 这一次 release**（已逐字核实）：4.9.0 的 `etc/default-counters.csv` 内容已经是 DCGM 4.7 的新名（该文件 13,489 B，与同目录 `etc/dcp-metrics-included.csv` 是同一个 blob，sha `df564f85…`）；**4.8.4 是最后一份默认 CSV 还用 3.x 旧名的 release**（commit `fafd151148052628061a80450b4ee037a5fa0c3c`，标题 "feat: release DCGM-Exporter 4.8.4 (#745)"）。所以要旧名，最省事的办法是把 exporter 版本钉在 **4.8.4**（这个 tag 的确切拼法我还没核实，装之前 `helm search repo` 或 `docker images` 自己确认一下）。
- **量纲也跟着改了，不只是换名字。** main 的 `internal/pkg/transformation/const.go` 里三句注释原文：
  - `// Deprecated names stay supported for custom collector files.`
  - `// GPU utilization: the deprecated field reports a percent, the current field a ratio.`
  - `// Framebuffer used: the deprecated field reports MiB, the current field bytes.`

  再配上两代 CSV 里的字段说明（旧名写 "in MHz" / "in %" / "in mJ" / "in MiB"，新名写 `..._HERTZ` "in hertz"、`..._CELSIUS` "in C"、`BOARD_POWER_WATTS` "in W"、`GPU_ENERGY_JOULES_TOTAL` "accumulated energy consumption ... in joules"）：

  | 量 | 3.x 名（本目录用的） | 4.9.0 名 | 数值变化 |
  | --- | --- | --- | --- |
  | GPU 利用率 | `DCGM_FI_DEV_GPU_UTIL` | `DCGM_FI_DEV_GPU_UTIL_RATIO` | 0–100 的百分比 → 0–1 的比例（**scale 差 100**） |
  | 显存占用 | `DCGM_FI_DEV_FB_USED` | `DCGM_FI_DEV_FB_USED_BYTES` | MiB → bytes（`const.go` 注释直说） |
  | SM/显存时钟 | `DCGM_FI_DEV_SM_CLOCK`、`DCGM_FI_DEV_MEM_CLOCK` | `DCGM_FI_DEV_SM_CLOCK_HERTZ`、`DCGM_FI_DEV_MEMORY_CLOCK_HERTZ` | MHz → Hz（**差 1e6**） |
  | 温度 | `DCGM_FI_DEV_GPU_TEMP`、`DCGM_FI_DEV_MEMORY_TEMP` | `DCGM_FI_DEV_GPU_TEMP_CELSIUS`、`DCGM_FI_DEV_MEMORY_TEMP_CELSIUS` | 仍是 °C，只有名字变 |
  | 功耗 / 累计能量 | `DCGM_FI_DEV_POWER_USAGE`、`DCGM_FI_DEV_TOTAL_ENERGY_CONSUMPTION`（mJ） | `DCGM_FI_DEV_BOARD_POWER_WATTS`、`DCGM_FI_DEV_GPU_ENERGY_JOULES_TOTAL`（J） | W 不变；mJ → J（**差 1e3**） |

  ⇒ 同一条曲线在两代里尺度差 100 / 1024·1e6 / 1e6 / 1e3。**面板的 unit 设置和告警阈值都要重算一遍**，只改指标名会出现“90% 的利用率显示成 0.9”这种错。
- **label 名字也换了代**（这条最阴，变量取不到值时整块面板直接空）：

  | 用途 | 3.x label | 4.9.0 label | 依据 |
  | --- | --- | --- | --- |
  | 节点名 | `Hostname` | `hostname`（**小写**，`Hostname` 那代没了） | `internal/pkg/metriclabels/labels.go` 的 FE_GPU 名单：`GPU_CI_ID, GPU_I_ID, GPU_I_PROFILE, device, gpu, hostname, modelName, pci_bus_id` |
  | pod / namespace / container | `PodName` / `NamespaceName` / `ContainerName` | `pod` / `namespace` / `container`；加 `-o` 变 `pod_name` / `pod_namespace` / `container_name` | `const.go`：`podAttribute="pod"`、`namespaceAttribute="namespace"`、`containerAttribute="container"`、`oldPodAttribute="pod_name"`、`oldNamespaceAttribute="pod_namespace"`、`oldContainerAttribute="container_name"`；`kubernetes.go`（1,135 行）L277-289 按 `p.Config.UseOldNamespace` 分支 |
  | NVLink 链路 | 真实 3.x 没有逐链路 label（DCGM 给的是所有链路加总） | 链路号放进 **`nvlink` label 的值**（不再有 `..._L0` 这种字段名） | `labels.go` 的 FE_LINK 名单：`GPU_I_ID, GPU_I_PROFILE, device, gpu, gpu_uuid, hostname, model_name, nvlink, nvswitch, pci_bus_id`。链路号取值 = 链路的十进制序号字符串（e2e 里是 `strconv.Itoa(link.Link)`，见 `tests/k8s/nvlink_fabric_contract_test.go`），而且要按链路对齐曲线必须同时带 `gpu_uuid`：那个测试用 `{uuid, link}` 结构体匹配 `gpu_uuid` + `nvlink` 两个 label，光有 `gpu` 索引不够 |
  | 型号 | `modelName` | FE_GPU 仍是 `modelName`，但 FE_LINK 那一组写成 `model_name` | 同上（两组不一致，别以为拼错） |

  顺带把两件以前说“还在核实”的事钉死：
  - `-o/--use-old-namespace`（env `DCGM_EXPORTER_USE_OLD_NAMESPACE`，默认 `false`）**只改 pod/namespace/container 三个 label 的名字，不改任何指标名**。以前我写的“方向还在核实”作废。
  - 仓库 `etc/` 里**没有** `3.x-compatibility-metrics.csv` 这个文件。main 的 `etc/` 只有 6 个文件：`1.x-compatibility-metrics.csv`(3,746 B)、`AGENTS.md`、`README.md`、`config.yaml`(6,263 B)、`dcp-metrics-included.csv`(13,489 B)、`default-counters.csv`(13,489 B)。想让 4.9.0 出旧名只能自己给 CSV；`1.x-compatibility-metrics.csv` 给你的是 `dcgm_gpu_utilization` 那一代的名字，不是 3.x。
- 实用信息：真实默认 CSV 里 **NVLink 带宽 counter 默认启用，但 CRC/Flit/Replay/Recovery 错误 counter 默认被注释掉**（3.x CSV 里那四行行首带 `#`）→ 真机上要用 NVLink 错误指标必须在 counters 文件里取消注释。本 exporter 默认把它们全发出来了。4.9.0 的默认 CSV（blob `df564f85…`，与 main 同一份）里 NVLink 相关行也是**注释状态**：`DCGM_FI_PROF_NVLINK_TX_BYTES` / `DCGM_FI_PROF_NVLINK_RX_BYTES` 行首带 `#`，`DCGM_EXP_PCIE_REPLAY_TOTAL` 也带 `#`；那一段活跃的是 `DCGM_FI_DEV_VGPU_LICENSE_STATUS` 和 `DCGM_FI_DRIVER_VERSION, label, Driver Version` —— 顺带可见官方 CSV 允许第三种“类型”关键字 `label`。

装完官方 exporter，先确认你集群里是哪一代，再决定导入哪个 revision：

```bash
kubectl exec -n monitoring <dcgm-exporter-pod> -- sh -c 'grep -iE "nvlink|GPU_UTIL|TEMP" /etc/dcgm-exporter/default-counters.csv'
kubectl -n monitoring port-forward svc/dcgm-exporter 9400:9400
curl -s localhost:9400/metrics | grep -oE '^[A-Za-z0-9_]+' | sort -u | grep -i dcgm
```

（`/etc/dcgm-exporter/default-counters.csv` 是运行时默认路径，依据是仓库 `etc/README.md` 原文："Runtime default path is `/etc/dcgm-exporter/default-counters.csv` (`--collectors` / `-f`)"。同文件还警告：往 `/etc/dcgm-exporter` 挂自己的 volume 会把 `config.yaml` 遮住，启动会报错并点名该文件与 `DCGM_EXPORTER_CONFIG_FILE`。）

### 让面板对得上：三选一

| 路 | 做什么 | 代价 |
| --- | --- | --- |
| **A 钉版本** | exporter 用 **4.8.4**（最后一份默认 CSV 还是旧名的 release） | 那个 tag 的确切拼法我没核实，装前 `helm search repo` / `docker images` 自己确认；拿不到 4.9 的新特性 |
| **B 喂旧名 CSV** | 把 [oldnames-counters.csv](oldnames-counters.csv) 给 4.9.0。用 Helm：`--set-file customMetrics=gpu-sim/oldnames-counters.csv`；不用 Helm：直接 apply [dcgm-exporter-fake-daemonset.yaml](dcgm-exporter-fake-daemonset.yaml)（ConfigMap + 单文件挂载 + env 都写好了） | 4.9.0 的解析器**大概率还认旧名**（三条独立证据，见本文末尾「本轮逐字补充」）；残留风险只剩**个别名字**——22 个启用行里 8 行已确认在 4.9.0 仍是有效 field id |
| **C 改用新名面板** | 直接吃新名：import grafana.com **12239 的当前 revision**（就是仓库 `grafana/dcgm-exporter-dashboard.json`，同一个 `gnetId`/`uid`）。本目录的 [dashboard.json](dashboard.json) 和 14 条告警先搁着，或照上面两张对照表逐条改名+改阈值 | 告警也得跟着改；社区老面板要么换 revision 要么自己改 query |

B 路在 chart 侧怎么写，这些是逐字核实过的：

- 自定义指标清单的**唯一**入口是 values 里的 `customMetrics`（多行字符串）。`deployment/templates/metrics-configmap.yaml` 全文原文含：
  ```yaml
  data:
  {{- if .Values.customMetrics }}
    metrics: |
  {{- .Values.customMetrics | nindent 4 }}
  {{- else }}
    metrics: |
  {{- $defaultMetrics := .Files.Get "files/default-counters.csv" }}
  ```
  ⇒ ConfigMap 的 data key 固定叫 `metrics`；名字来自 helper `dcgm-exporter.metricsConfigMapName`（chart README 写作 `<fullname>-metrics`）。没有“指标文件列表”这种写法，`configMap.existingName` 指的是 exporter `config.yaml` 那个 ConfigMap，不是指标清单。
- `helm ... --set-file customMetrics=gpu-sim/oldnames-counters.csv` 就是把整个文件内容塞成那个字符串（`--set-file` 是 Helm 自带 flag；chart 文档里我没看到 `customMetrics` 的官方示例，所以这行按 Helm 通用行为写，用完 `helm get values` 复核）。
- 容器实际读哪个文件由 `config.metrics[].file` 决定（我在 main 的 `values.yaml` 快照里逐字看到默认 `file: /etc/dcgm-exporter/chart/metrics/default-counters.csv`）。chart README 原文：“The deprecated `--configmap-data` flag needs your own Role and a mounted token; use `config.metrics[].file` instead.” → **别手动加 `-m/--configmap-data`**（默认 `none`），也别指望 chart 替你加。
- `deployment/AGENTS.md` 原文：“`arguments` pass directly to dcgm-exporter. Use real flag names from `pkg/cmd/app.go`.”、“`arguments` and `extraEnv` override `config`.” → `arguments:` 落进容器 **args**（不是 command），`extraEnv:` 这个 key 确实存在（我之前标过“key 名未核实”，现在算数了）。
- main 上**没有** `deployment/values.schema.json`（探测：HTTP 404）→ 未知 key 不会让 `helm install` 失败（没 schema 就不做 JSON-schema 校验）；但 chart 自己会拦：AGENTS.md 原文提到 `dcgm-exporter.validateValues`、`dcgm-exporter.rejectRemovedValues`（“A removed chart value fails rendering with its replacement named”）、`dcgm-exporter.rejectSettingOverrides`（渲染时拒绝与 `config` 冲突的 arguments/extraEnv）。
- 只在非 Linux checkout 上咬人的坑：repo 里 `deployment/files/default-counters.csv` 是 **symlink** → `../../etc/default-counters.csv`，模板里如果读到内容 trim 后正好等于 `"../../etc/default-counters.csv"` 就 `fail`，报错原文 “source-chart defaults need symlink support; run 'task helm:package' to build a self-contained chart”。Ubuntu 上 clone 没事；Windows 或 `core.symlinks=false` 的 checkout 上 `helm template ./deployment` 会直接失败 —— 那种情况要么 `task helm:package` 出 tgz，要么给 `customMetrics`（绕过 `files/`），要么走 B 路的 daemonset 版本。

**B 路的前提从“完全没核实”升级成“大概率成立、个别名字待定”**，依据换成三条独立证据 + 一个判定框架：

- 判定框架（已逐字核实，`internal/pkg/counters/shipped_metric_names_test.go`，main 上新增的静态测试）：4.9.0 的名字空间分三档 —— **canonical**（go-dcgm `dcgmFields` 新名）、**legacy alias**（`legacyDCGMFields`，`dcgm.IsLegacyField(name)` 报 true）、**deprecated 但保留自己 field id**（`dcgm.GetFieldID(name)` 认、`IsLegacyField` 不报）。该文件里 39 个逐字名单中的第 3 档，命中 [oldnames-counters.csv](oldnames-counters.csv) 的有 8 个：`DEV_SM_CLOCK`、`DEV_MEM_CLOCK`、`DEV_TOTAL_ENERGY_CONSUMPTION`、`DEV_MEM_COPY_UTIL`、`DEV_ENC_UTIL`、`DEV_DEC_UTIL`、`DEV_FB_FREE`、`DEV_FB_USED`（外加我注释掉的 `DEV_FB_TOTAL`、`DEV_BAR1_TOTAL/USED/FREE`、`DEV_FAN_SPEED`）⇒ **这些在 4.9.0 一定还能解析**，因为那份测试反过来要求这些名字 `GetFieldID` known == true。
- 支持旧名仍可用：`hack/bump-go-dcgm/field_maps.go` 把 `dcgmFields` 与 `legacyDCGMFields` 合成**一张表**（原文 “returns one lookup table containing both canonical and legacy field names.”）；`internal/pkg/counters/csv_contract_test.go` 直接把旧名喂进 `ExtractCounters`；`transformation/const.go` “Deprecated names stay supported for custom collector files.”
- 边界要看清：`shipped_metric_names_test.go` 只约束**官方自带的那两份 CSV** —— 用到 legacy 名就报错，原文 `t.Errorf("%s uses legacy field name %s", source, name)`，不认识就 `t.Errorf("%s uses %s, which go-dcgm does not know", source, name)`。所以“官方 CSV 全用新名”不等于“旧名解析不了”，旧名只对**自定义 CSV** 有意义。同一文件还确认：`DCGM_EXP_*` 行被显式跳过（`continue // Exporter-owned names are not DCGM fields.`），且 `etc/dcp-metrics-included.csv` 必须与 `etc/default-counters.csv` 逐字节一致（错误串 “etc/dcp-metrics-included.csv must stay byte-identical to etc/default-counters.csv”）。
- **还没落地的只剩一件事**：`DCGM_FI_DEV_GPU_TEMP`、`DEV_POWER_USAGE`、`DEV_MEMORY_TEMP`、`DEV_GPU_UTIL`、`DEV_XID_ERRORS`、`DEV_NVLINK_BANDWIDTH_TOTAL`、ECC 四条、NVLink 错误四条、`*_REMAPPED_ROWS`、`ROW_REMAP_FAILURE`、`DEV_VGPU_LICENSE_STATUS`、`DEV_PCIE_REPLAY_COUNTER`、`PROF_PCIE_{TX,RX}_BYTES`、`DEV_DRIVER_VERSION` 这些到底在不在 `legacyDCGMFields` 里（判定表同事正在做）。
- 所以不管走 A 还是 B，**装完第一件事是看 /metrics 里出现哪一代名字**（上面的 curl），别先动面板；B 路真翻车的话表现是 pod 启动就报错点名某个 field 名，届时把那一行注释掉即可（`gpu-sim/oldnames-counters.csv` 里注释行都是安全的）。

---

## 0. 本机先自测（可选，30 秒）

```bash
# Linux/macOS
python3 gpu_metrics_sim.py &        # 默认 0.0.0.0:9101
curl -s localhost:9101/metrics | head -40
curl -s localhost:9101/metrics | grep -c '^DCGM_FI_DEV_NVLINK_COUNT_TX_BYTES'
curl -s localhost:9101/healthz      # ok
```

Windows PowerShell：

```powershell
$env:GPU_COUNT="4"; python .\gpu_metrics_sim.py
Invoke-WebRequest http://127.0.0.1:9101/metrics -UseBasicParsing | Select -Expand Content | Select -First 20
```

想立刻看告警效果，把异常注入概率调高（每 10s 左右就会出一个 XID）：

```bash
SIM_EVENTS=true XID_PROB=0.3 NVLINK_ERR_PROB=0.2 INTERVAL=5 python3 gpu_metrics_sim.py
```

---

## 1. 前置条件

- `kubectl` 已配置（`kubectl get nodes` 正常）。kubeadm 单用户节点：
  `sudo cp -i /etc/kubernetes/admin.conf $HOME/.kube/config && sudo chown $(id -u):$(id -g) $HOME/.kube/config`
- 集群里已装 Prometheus Operator / kube-prometheus-stack（`kubectl get crd servicemonitors.monitoring.coreos.com`）。
- 集群能拉 `python:3.12-slim`（离线集群见「排错」）。
- 不需要 GPU、不需要驱动、不需要 DCGM、不需要 `/dev/nvidia*`。

---

## 2. 部署（4 步）

```bash
# 1) 先建 ConfigMap（脚本内容作为 ConfigMap 挂载，省得打镜像）
kubectl create ns gpu-sim
kubectl -n gpu-sim create configmap gpu-sim-script --from-file=gpu_metrics_sim.py=gpu_metrics_sim.py

# 2) 部署 DaemonSet + Service + ServiceMonitor + PrometheusRule
kubectl apply -f manifests.yaml

# 3) 让 kube-prometheus-stack 认这个 ServiceMonitor / PrometheusRule（二选一）
#    A. 加 release 标签（推荐，改动最小）。先查 stack 的 release 名：
helm list -A | grep kube-prometheus-stack            # 或 kubectl -n monitoring get prometheus
export REL=<上面查到的 release 名>
kubectl -n gpu-sim label servicemonitor gpu-metrics-sim release=$REL
kubectl -n gpu-sim label prometheusrule  gpu-metrics-sim release=$REL
#    B. 放开选择器（会影响全局抓取范围）：
#    helm upgrade kube-prometheus-stack prometheus-community/kube-prometheus-stack -n monitoring \
#      --reuse-values \
#      --set prometheus.prometheusSpec.serviceMonitorSelectorNilUsesHelmValues=false \
#      --set prometheus.prometheusSpec.ruleSelectorNilUsesHelmValues=false

# 4) 验证
kubectl -n gpu-sim get pods -l app.kubernetes.io/name=gpu-metrics-sim -o wide   # 每个节点一个 pod
```

改脚本后重新下发：

```bash
kubectl -n gpu-sim create configmap gpu-sim-script --from-file=gpu_metrics_sim.py=gpu_metrics_sim.py \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n gpu-sim rollout restart ds/gpu-metrics-sim
```

---

## 3. 验证链路

```bash
# 3.1 exporter 自己
kubectl -n gpu-sim port-forward svc/gpu-metrics-sim 9101:9101
curl -s localhost:9101/metrics | grep '^DCGM_FI_DEV_GPU_UTIL'      # 每个节点都会返回一批
curl -s localhost:9101/metrics | grep -c 'DCGM_FI_DEV_NVLINK_'

# 3.2 Prometheus 抓到了没有
kubectl -n monitoring port-forward svc/kube-prometheus-stack-prometheus 9090:9090
curl -sG http://localhost:9090/api/v1/query --data-urlencode 'query=up{job="gpu-metrics-sim"}' \
  | jq -r '.data.result[] | "\(.labelsHostname // .metric.Hostname) \(.value[1])"'  # 见下方 jq
curl -sG http://localhost:9090/api/v1/query --data-urlencode 'query=DCGM_FI_DEV_GPU_UTIL' | jq '.data.result | length'
curl -sG 'http://localhost:9090/api/v1/targets?state=any' | jq -r '.data.activeTargets[] | select(.labels.job=="gpu-metrics-sim") | "\(.scrapeUrl) \(.health)"'

# 3.3 告警是否被识别（注入的假故障会真的触发）
curl -s http://localhost:9090/api/v1/alerts | jq -r '.data[] | "\(.labels.alertname) \(.state)"'
curl -s http://localhost:9090/api/v1/rules | jq -r '.data | (.groups[]? // .[]) | .name'
```

jq 那行更简单的写法（避免拼错）：

```bash
curl -sG http://localhost:9090/api/v1/query --data-urlencode 'query=count by (Hostname) (DCGM_FI_DEV_GPU_UTIL)' \
  | jq -r '.data.result[] | "\(.metric.Hostname)  gpus=\(.value[1])"'
```

Grafana → Explore → 选 Prometheus 数据源 → 查询 `DCGM_FI_DEV_GPU_UTIL`，能出图就说明全链路通了。

---

## 4. Grafana 导入与数据源映射

**导入**：Dashboards → Import → 上传 [dashboard.json](dashboard.json) → 在 `Prometheus data source` 下拉里选你的 Prometheus → Import。

**本面板的数据源做法**：面板全部用 `${datasource}` 变量（JSON 里已内置），不写死 UID，换集群不用改文件。
查你现有数据源的 UID/名字：

```bash
kubectl -n monitoring get cm -l app.kubernetes.io/name=grafana -o yaml | grep -iE 'name:|uid:'
# 或 Grafana → Connections → Data sources → Prometheus（URL 里能看到 uid）
```

**复用社区 DCGM 面板**（NVIDIA GRAFANA-DASHBOARDS 里那套 dcgm-exporter 面板、GPU Operator 面板等）时通常要改两处：

1. 数据源被写死时批量替换（把 `<UID>` 换成你自己的）：

```bash
jq '(.. | objects | select(has("expr")) | .datasource) |= {"type":"prometheus","uid":"<UID>"}' \
   community-dashboard.json > fixed.json
# 顺手删掉 __inputs/__requires（导入时的“必须选数据源”弹窗来源）
jq 'del(."__inputs__", ."__inputs", ."__requires")' fixed.json > fixed2.json
```

2. 变量名 / 标签名对不上：本 exporter **故意多给了几组别名标签**，所以两套写法都能出图：

| 社区面板常见变量/标签 | 本 exporter 提供的标签 | 说明 |
| --- | --- | --- |
| `$Node` / `$node` / `$host` / `Hostname` / `hostname` | `Hostname` **和** `hostname`（同值，= K8s 节点名）、`ShortHostname` | 来自 downward API `spec.nodeName`。3.x 拼 `Hostname`，4.9.0 的内置名单是小写 `hostname`，两边都发就不用改面板 |
| `$instance` / `instance` | `instance`（Prometheus 自动注入 `podIP:9101`） | 不是 exporter 给的，别在 exporter 里定义 |
| `$gpu` / `gpu` / `DCGM_FI_DEV_GPU_INDEX` | `gpu`、`UUID` | 假 GPU 序号 0..GPU_COUNT-1 |
| `$modelName` / `GPU_NAME` | `modelName` **和** `DCGM_FI_DEV_GPU_NAME`（同值双标签） | 两代 dcgm-exporter 的写法都覆盖（4.9.0 的 FE_GPU 名单里是 `modelName`，FE_LINK 那组写成 `model_name`） |
| `NamespaceName` / `PodName` / `ContainerName` | 同名 **和** `namespace` / `pod` / `container`（4.9.0 写法）**和** `exported_namespace` / `exported_pod` / `exported_container` | 假“谁在用这张卡”。`exported_*` 是真实新版 exporter 为躲开 Prometheus 自动标签用的名字；`-o` 那一代写作 `pod_name` / `pod_namespace` / `container_name`，要的话在 `gpu_metrics_sim.py` 的 `BASE_LABELS` 里再加三个别名 |
| `DCGM_FI_DRIVER_VERSION` | 作为**标签**挂在每条 GPU 序列上，同时也有同名 metric（值 1） | 真实 exporter 的编码方式随版本不同，两种都给是因为面板两种都用 |
| NVLink 链路 | `link` **和** `nvlink`（同值，0..NVLINK_LINKS-1，**数字形态**） | 4.9.0 的 FE_LINK 内置名单里链路号放在 `nvlink` label 的**值**里（不再有 `..._L0` 字段名），取值就是 `strconv.Itoa(link.Link)` 那种十进制序号字符串（`tests/k8s/nvlink_fabric_contract_test.go`）；按链路对齐还得带 `gpu_uuid`，本 exporter 两个都发 |

这些别名都是**每个 pod 常量**，不增加序列数量（`_alias_check.py` 就是钉这件事）。但要注意：标签集合变了 = 序列身份变了，老序列不会再更新并在保留期后从 TSDB 消失。改完 `gpu_metrics_sim.py` 要 `kubectl apply` 那个 ConfigMap 再 `rollout restart ds/gpu-metrics-sim` 才生效。（本轮新增的 `gpu_uuid` 别名、4.x 的 NVLink 新名、以及 `DCGM_EXP_XID_ERRORS_TOTAL/_COUNT`、`DCGM_EXP_CLOCK_EVENTS_TOTAL/_COUNT` 四族正是这种情况：重新 apply + restart 之后旧序列才会过期。）

如果社区面板用了本 exporter 没有的字段：在 [gpu_metrics_sim.py](gpu_metrics_sim.py) 里改两处即可——
`METRICS`/`NVLINK_METRICS` 列表加一行 `(名字, 类型, HELP)`，`Cluster.collect()` 里加一行 `emit("名字", labels, 值)`。

**让 Grafana 自动装载本面板（不用手动 Import）**：把 JSON 放进带 `grafana_dashboard: "1"` 标签的 ConfigMap，
kube-prometheus-stack 的 Grafana sidecar 会自动收（sidecar 的搜索标签名已逐字核实：chart 里是 `label: grafana_dashboard`；
`grafana.defaultDashboardsEnabled` 默认 `true`，如果你把 dashboards 相关开关关了就不会自动装载）：

```bash
kubectl -n monitoring create configmap gpu-sim-dashboard \
  --from-file=gpu-sim-dashboard.json=dashboard.json
kubectl -n monitoring label configmap gpu-sim-dashboard grafana_dashboard=1
# 改了 JSON 就重复上面两条命令（先 delete 那个 configmap 或直接 apply），sidecar 会自动 reload
```

**只想演练告警、暂时不需要真的时序数据**：Grafana 内置 **TestData** 数据源，原文 "ready to use out of the box with no installation required"，
"uses **scenarios** to generate simulated data"，共 33 个 scenario。做告警演练要用**确定性** scenario（原文措辞）：

| 场景 | 原文要点 | 适合 |
| --- | --- | --- |
| `Predictable Pulse` | "Deterministic on/off pattern … repeatable alert firing and resolving on a fixed cycle" | 告警触发/恢复回归 |
| `CSV Metric Values` | "Controlled, fixed values. Test exact threshold boundaries." | 卡阈值边界 |
| `Predictable CSV Wave` | "Custom repeating waveforms" | 形状可控的曲线 |
| `Random Walk` | "Non-deterministic … prototyping and load testing" | 只适合压测/原型，**不要**用于告警回归 |

注意 browser-only 的 scenario（Streaming Client、Grafana Live、Grafana API、Steps、Annotations、Node Graph、Flame Graph、Trace、Raw Frames）**不能用于 Grafana Alerting**。
provisioning 写法（原文）：

```yaml
apiVersion: 1
datasources:
  - name: TestData
    type: grafana-testdata-datasource
    access: proxy
```

---

## 5. 可调参数（DaemonSet 里的 env，全都在 `manifests.yaml` 顶部注释里）

| env | 默认 | 说明 |
| --- | --- | --- |
| `GPU_COUNT` | `4` | 每张“卡”的假数量；`auto` = 按节点名哈希得到 2~8 台异构（不同节点数量不同，更像真集群） |
| `MODEL_NAME` | `NVIDIA A100-SXM4-80GB` | 写进 `modelName` / `DCGM_FI_DEV_GPU_NAME` 标签；换成 `NVIDIA H100 80GB HBM3` 只是换标签文本 |
| `MODEL_SM_CLOCK_MAX` / `MODEL_MEM_CLOCK_MAX` | `1410` / `1593` |  MHz，功率/温度高时会“降频”，看得到 throttle 曲线 |
| `MODEL_FB_TOTAL_MIB` | `81920` | 显存总量（MiB），影响 `FB_TOTAL/FB_FREE` |
| `MODEL_POWER_LIMIT_W` | `400` | 影响 `POWER_USAGE/POWER_LIMIT` 和功率告警 |
| `NVLINK_LINKS` | `12` | 假 NVLink 链路数；`0` 关闭全部 NVLink 指标（模拟只有 PCIe 的卡） |
| `NVLINK_GBPS_PER_LINK` | `600` | 每条链路峰值带宽（Gbit/s），决定 TX/RX 计数增速 |
| `INTERVAL` | `10` | 状态刷新秒数。建议 ≤ ServiceMonitor 的 `interval`（30s），否则 `rate()` 台阶明显 |
| `SIM_EVENTS` | `true` | 注入 XID / ECC / row remap / NVLink 错误事件 |
| `XID_PROB` / `NVLINK_ERR_PROB` | `0.004` / `0.01` | 每个刷新周期注入概率；演练告警可调到 `0.3` / `0.2` |
| `FAKE_CONSUMER_POD_PREFIX` | `gpu-workload` | 假的 `PodName`/`exported_pod` 前缀 |
| `TEXTFILE_DIR` | 空 | 非空则切到 textfile 模式（不再开 HTTP 端口），见第 7 节 |

想按节点区分卡数/型号：复制一份 DaemonSet + `nodeSelector`，或用 Kustomize/Helm 给不同节点不同 env。

---

## 6. 面板 ↔ 指标 ↔ 标签 对照（本面板用到的核心 PromQL）

| 面板 | 关键查询 | 需要的标签 |
| --- | --- | --- |
| GPU 利用率 | `DCGM_FI_DEV_GPU_UTIL{Hostname=~"$node", gpu=~"$gpu"}` | `Hostname`,`gpu`,`modelName` |
| 显存占用 | `DCGM_FI_DEV_FB_USED` / `DCGM_FI_DEV_FB_TOTAL` | 同上 |
| 温度（GPU/HBM） | `DCGM_FI_DEV_GPU_TEMP`、`DCGM_FI_DEV_MEMORY_TEMP` | 同上（阈值 85 / 92 °C） |
| 功率 vs 功率墙 | `DCGM_FI_DEV_POWER_USAGE`、`DCGM_FI_DEV_POWER_LIMIT` | 同上 |
| 频率（含降频） | `DCGM_FI_DEV_SM_CLOCK`、`DCGM_FI_DEV_MEM_CLOCK` | 同上 |
| 编解码利用率 | `DCGM_FI_DEV_ENC_UTIL`、`DCGM_FI_DEV_DEC_UTIL` | 同上 |
| **NVLink 带宽** | `sum by (Hostname,gpu,link)(rate(DCGM_FI_DEV_NVLINK_COUNT_TX_BYTES[5m]))/1e9` | `Hostname`,`gpu`,`link` |
| **NVLink 错误** | `increase(DCGM_FI_DEV_NVLINK_CRC_FLIT_ERROR_COUNT_TOTAL[10m])`、`..._RECOVERY_...`、`..._FAILED_RECOVERY_...` | `Hostname`,`gpu`,`link` |
| ECC | `increase(DCGM_FI_DEV_ECC_SBE_VOL_TOTAL[30m])`、`..._DBE_VOL_TOTAL` | `Hostname`,`gpu` |
| Row remapping | `DCGM_FI_DEV_CORRECTABLE_REMAPPED_ROWS`、`..._UNCORRECTABLE_...`、`DCGM_FI_DEV_ROW_REMAP_PENDING`、`..._FAILURE` | `Hostname`,`gpu` |
| XID | `DCGM_FI_DEV_XID_ERRORS`（值=错误码，0=正常） | `Hostname`,`gpu` |
| BAR1 | `DCGM_FI_DEV_BAR1_USED` / `_FREE` / `_TOTAL` | `Hostname`,`gpu` |
| 风扇 / PCIe 重传 | `DCGM_FI_DEV_FAN_SPEED`、`increase(DCGM_FI_DEV_PCIE_REPLAY_COUNTER[10m])` | `Hostname`,`gpu` |
| 覆盖率巡检 | `count by (Hostname) (DCGM_FI_DEV_GPU_UTIL)` | — |

`_TOTAL` 结尾的 NVLink 字节/错误、`PCIE_REPLAY_COUNTER`、ECC 聚合值都是**单调递增 counter**，
所以 `rate()` / `increase()` 行为和真实 DCGM 一致（exporter pod 重启会归零，Prometheus 会自动识别 reset）。

---

## 7. 不想跑容器？用 node_exporter textfile 模式

脚本同一个文件支持另一种模式：往目录里原子写 `*.prom`，交给 node_exporter 的 textfile collector 读。

```bash
sudo mkdir -p /etc/node_exporter/textfiles && sudo chmod 777 /etc/node_exporter/textfiles
TEXTFILE_DIR=/etc/node_exporter/textfiles INTERVAL=10 GPU_COUNT=4 nohup python3 gpu_metrics_sim.py >/var/log/gpu-sim.log 2>&1 &
```

systemd 单元 `/etc/systemd/system/gpu-sim-exporter.service`：

```ini
[Unit]
Description=Simulated DCGM-style GPU metrics (textfile producer)
After=node-exporter.service

[Service]
Environment=TEXTFILE_DIR=/etc/node_exporter/textfiles
Environment=GPU_COUNT=4
Environment=NVLINK_LINKS=12
Environment=HOSTNAME=ip-10-0-1-23.eu-west-1.compute.internal
ExecStart=/usr/bin/python3 /opt/gpu-sim/gpu_metrics_sim.py
Restart=always
User=nobody
Group=nogroup

[Install]
WantedBy=multi-user.target
```

node_exporter 需要开启 collector（kube-prometheus-stack 里改 `nodeExporter.textFileCollections` 或 args）：

```bash
node_exporter --collector.textfile.directory=/etc/node_exporter/textfiles
```

kube-prometheus-stack values 示例（v2 系列 keys，按你的 chart 版本核对）：

```yaml
nodeExporter:
  enabled: true
daemonset:
  extraArgs:
    collector.textfile.directory: /host/textfiles   # 需要把宿主目录挂进 node-exporter pod
```

写入方式（脚本内置）：先写 `.gpu-sim.prom.tmp` → `fsync` → `chmod 0644` → `os.replace()` 原子改名，
所以 node_exporter 永远看不到半截文件。手写时同理：**先写非 `.prom` 后缀的临时文件，写完整再在同一目录 rename 成 `*.prom`**。

### textfile collector 的硬约束（逐字核实过；踩中任何一条都是"整个文件被丢弃"，不是"少几行"）

| 约束 | 源码依据（原文） | 对你的影响 |
| --- | --- | --- |
| 只读 `*.prom` | `if !strings.HasSuffix(f.Name(), ".prom") { continue }` | 别的后缀直接被忽略，所以临时文件用 `.tmp` 结尾最安全（本脚本就是这么做的） |
| **不许写客户端时间戳** | `log.Errorf("Textfile %q contains unsupported client-side timestamps, skipping entire file", path)` | 文件里**任意一行**带行尾时间戳 → **整个文件跳过**并把 `node_textfile_scrape_error` 置 1。要"时间感"就在 PromQL 里用 `time()` 算 |
| 必须是合法 exposition 格式 | `expfmt.TextParser.TextToMetricFamilies(file)`；类型分支 `default: panic("unknown metric type")` | 语法错 → 整个文件跳过。允许的类型：`COUNTER`/`GAUGE`/`UNTYPED`/`SUMMARY`/`HISTOGRAM` |
| 缺 `# HELP` 会自动补 | `help := fmt.Sprintf("Metric read from %s", path)` | 不致命，但最好写全（本脚本每个 family 都带 HELP/TYPE） |
| 同一 family 内 label 集合不一致会被补空串 | 先汇总 `allLabelNames`，再 `values = append(values, "")` | 抓取不会失败，但会多出 `label=""` 的序列 → 面板变量 `label_values()` 下拉里会多一个空选项，记得过滤 |
| 目录必须能被 node_exporter 的运行用户读到 | 打开失败/不可读都会 `error = 1.0` | 权限问题表现为 `node_textfile_scrape_error 1`，日志里是 `log.Errorf` |

flag 的版本差异（很容易踩）：新版 node_exporter 是
`kingpin.Flag("collector.textfile.directory", "Directory to read text files with metrics from, supports glob matching. (repeatable)").Default("").Strings()`
→ **可重复、支持 glob**；而 **v0.16.x 及更早是单值** `.Default("").String()`，填多个目录不生效。
textfile collector 默认启用（`registerCollector("textfile", defaultEnabled, NewTextFileCollector)`），除非编译时用了 `-tags notextfile`。

### 用它来判断"仿真写入器还活着没有"（collector 自带，不用自己加指标）

```promql
node_textfile_scrape_error == 1
time() - node_textfile_mtime_seconds{file="/etc/node_exporter/textfiles/gpu-sim.prom"} > 300
```

`node_textfile_scrape_error` 原文含义："1 if there was an error opening or reading a file, 0 otherwise"；
`node_textfile_mtime_seconds{file="…"}` **只对解析成功的文件**导出，源码注释原文：
"Only set this once it has been parsed and validated, so that a failure does not appear fresh."
（文件名列表按 `sort.Strings(filenames)` 排序，注释："Sorting is needed for predictable output comparison in tests."）
所以第二条比"自己造个 heartbeat 指标"更可靠：文件解析失败时它压根不刷新。

## 7b. ServiceMonitor / PrometheusRule 不被选中的第二种官方写法

默认 `prometheus.prometheusSpec.serviceMonitorSelectorNilUsesHelmValues: true`（注释原文：nil/`{}` 的 `serviceMonitorSelector` 会让 Prometheus 用 helm 部署里的 values 生成 selector，也就只匹配 chart 自己建的 ServiceMonitor）。除了打 `release` 标签，还可以让 chart 直接替你建 ServiceMonitor：

```yaml
prometheus:
  prometheusSpec:
    serviceMonitorSelectorNilUsesHelmValues: false   # 方案 1：放开选择器
    serviceMonitorSelector: {}                        # values 注释原文："If {}, select all ServiceMonitors"
    # 方案 2：由 chart 生成（不需要任何选择器），二选一即可
    # additionalServiceMonitors:
    #   - name: gpu-sim
    #     selector: { matchLabels: { app.kubernetes.io/name: gpu-metrics-sim } }
    #     namespaceSelector: { matchNames: [gpu-sim] }
    #     endpoints: [ { port: metrics, path: /metrics, interval: 30s, honorLabels: true } ]
```

（上面这几个 key 在 `kube-prometheus-stack-35.6.2` / `30.2.0` 的 values.yaml 里逐字存在；更新版本我这边还没逐行确认，装之前先 `helm show values prometheus-community/kube-prometheus-stack | grep -n 'additionalServiceMonitors\|serviceMonitorSelectorNilUsesHelmValues'` 对一下。）

顺带一条刚逐字核实的事实，正好印证上面这条建议：官方仓库自己的 `deployment/examples/service-monitor.yaml` 全文只有 `metadata`（name `dcgm-exporter`，labels 为 `app.kubernetes.io/name: "dcgm-exporter"` + `app.kubernetes.io/version: "4.9.0"`）和 `spec.selector.matchLabels` + `endpoints: [{port: "metrics", path: "/metrics"}]` —— **没有 `release` 标签、没有 `namespaceSelector`、没有 `interval`**。所以官方 example 原样 apply 到你这套默认配置的 kube-prometheus-stack 上，照样不会被抓到，仍要按本节补标签或放开选择器。（同目录的 `gpu-tainted-nodes-patch.yaml` 也逐字取回了，内容是 `spec.template.spec.tolerations: [{key: nvidia.com/gpu, operator: Exists, effect: NoSchedule}]`。）

不想建 Service 也可以直接抓 pod（PodMonitor）：

```yaml
apiVersion: monitoring.coreos.com/v1
kind: PodMonitor
metadata:
  name: gpu-metrics-sim
  namespace: gpu-sim
  labels:
    app.kubernetes.io/name: gpu-metrics-sim
    # release: <stack release 名>
spec:
  namespaceSelector: { matchNames: [gpu-sim] }
  selector: { matchLabels: { app.kubernetes.io/name: gpu-metrics-sim } }
  podMetricsEndpoints:
    - port: metrics
      path: /metrics
      interval: 30s
      honorLabels: true
```

---

## 7c. 连 exporter 都不装：纯 PrometheusRule 合成曲线

如果目标只是"面板有图可画、告警能触发"，不想跑任何 pod、也不想动 node_exporter，可以用 recording rules 凭空造序列。
关键是 `absent()`：给它一个永远不会存在的指标，它产出一条值恒为 1 的序列，**label 就是你 selector 里写的那些**
（官方文档原文示例：`absent(nonexistant{job="myjob"}) # => {job="myjob"}`；而 `absent(sum(nonexistent{job="myjob"})) # => {}`，
即输入非空就返回空、聚合过的就没法还原 label）。把它当"种子"，再乘 `time()` 的三角波：

```yaml
apiVersion: monitoring.coreos.com/v1
kind: PrometheusRule
metadata:
  name: gpu-sim-synth
  namespace: monitoring
  labels:
    release: <你的 kube-prometheus-stack release 名>   # 不打的话 ruleSelector 不认
spec:
  groups:
    - name: gpu-sim-synth
      interval: 30s
      rules:
        - record: sim:seed
          expr: absent(gpu_sim_never_emitted{gpu="0",Hostname="node1"})
        - record: DCGM_FI_DEV_GPU_UTIL
          expr: round(45 + 30 * sin(time() / 30)) * sim:seed
        - record: DCGM_FI_DEV_POWER_USAGE
          expr: (120 + 40 * (1 - cos(time() / 45))) * sim:seed
        - record: DCGM_FI_DEV_NVLINK_COUNT_TX_BYTES
          expr: time() * 3e9 * sim:seed          # counter 必须单调递增，rate() 才有意义
```

局限说清楚：

1. **PromQL 没有 `random()`**（官方 `docs/querying/functions.md` 全文里 `random` 这个词一次都没出现，函数表里只有
   `abs absent absent_over_time ... time timestamp vector year` 那一整套 + `*_over_time()` 聚合 + 三角函数）。
   所以"抖动"只能来自 `time()` 的算术（`sin`/`cos`/`round`/`clamp_max`/`predict_linear` 这些都在函数表里）；要真随机就得外部脚本随机完再写文件（第 7 节）。
2. 造出来的序列**只有 seed 里写的 label**（上面是 `gpu`、`Hostname`），本面板里按 `modelName` / `link` 分组的图会是空的；
   多卡就多写几条 seed（`gpu="1",Hostname="node1"`……），`absent()` 一次只造一条，别嫌啰嗦。
3. 这条路是**在 Prometheus 里造 `DCGM_FI_*` 名字**，和你以后装的真实 dcgm-exporter 撞名时要小心（同名 recording rule 会和真实序列混在一起）；正式环境建议改 record 名（`gpu_sim:util` 之类）然后只给你的面板用。

---

## 8. 已知限制（重要）

1. **NVLink 只能模拟“指标”，拓扑模拟不了——而且这点连路线 1 也给不了你。** 每条链路的流量/错误计数器是合成的、
   彼此独立的随机游走；链路两端配对、NVSwitch 路由、`nvidia-smi nvlink` 的拓扑输出、NCCL 到底走不走 NVLink，都造不出来。
   别指望换成官方 dcgm-exporter 就有拓扑：已核实的 released flag 清单里**没有任何 `--topology` 之类的 flag**，
   仓库树里和 nvlink 相关的代码只有 e2e 测试 `internal/e2e/capability/nvlink.go`（用正则匹配 `nvidia-smi` 输出判能力，
   例如 `HasActiveNVLink(output string) bool`、evidence source 写作 `"nvidia-smi topology and fabric inventory"`），
   **没有 topology HTTP 端点**；官方 chart README 还写着 "The nodes need the NVIDIA driver."。
   所以“链路拓扑”这件事在监控层面本来就只剩 label（本 exporter 给的是 `gpu` + `link`/`nvlink`，你也可以自己加 `peer_gpu`）。
2. **NVLink 字段名已按 3.x 逐字对齐；4.x 换了承载形态。** 本 exporter 用的
   `DCGM_FI_DEV_NVLINK_BANDWIDTH_TOTAL` / `..._CRC_FLIT_ERROR_COUNT_TOTAL` / `..._CRC_DATA_ERROR_COUNT_TOTAL` /
   `..._REPLAY_ERROR_COUNT_TOTAL` / `..._RECOVERY_ERROR_COUNT_TOTAL` 都能在
   `NVIDIA/dcgm-exporter` 的 `3.3.9-3.6.1/etc/default-counters.csv` 里逐字对上（后四个在真实默认 CSV 里是**注释状态**，
   真机要手工打开）；我用 `link`（外加 4.x 的别名 `nvlink`）区分链路。真实 DCGM 确实有把链路编在字段名里的形态，而且现在已核实**那一代是被弃用的**：4.9.0 的弃用名单里有按 link 0..17 生成的 `DCGM_FI_DEV_NVLINK_THROUGHPUT_L%d`、`DCGM_FI_PROF_NVLINK_L%d_TX_BYTES`、`DCGM_FI_PROF_NVLINK_L%d_RX_BYTES`，同批还有 `DCGM_FI_DEV_NVLINK_THROUGHPUT_TOTAL`、`DCGM_FI_PROF_NVLINK_TX_BYTES_PER_LINK`、`DCGM_FI_PROF_NVLINK_RX_BYTES_PER_LINK`、`DCGM_FI_DEV_NVLINK_PPCNT_RECOVERY_TIME_BETWEEN_LAST_TWO` ⇒ 新形态就是「新字段名 + `nvlink` label」，不是字段名里带 `_L0`。NVSwitch 字段族另说。
   已核实的是 **4.x 的 label 承载形态**：链路号放进 `nvlink` label 的**值**里（`labels.go` 的 FE_LINK 名单里有 `nvlink`、没有 `link`，也没有 `_L0` 那种字段名）。
   现已核实并落地（那两处 diff 已 ship）：**4.9.0 的 NVLink 字段名**是 `DCGM_FI_PROF_NVLINK_TX_BYTES`/`_RX_BYTES`（gauge，字节/秒）和 `DCGM_FI_DEV_NVLINK_TX_BYTES_TOTAL`/`_RX_BYTES_TOTAL`（counter），逐字取自 `tests/k8s/nvlink_fabric_contract_test.go` 里的 `nvlinkFabricLinkFamilies` 与那个场景的 customMetrics 行；该文件注释原文提醒 “The profiling pair needs DCGM profiling support; DCGM documents the byte totals as NVLink 5 only.”；**`nvlink` label 的取值是链路的十进制序号字符串**（`strconv.Itoa(link.Link)`），要按链路对齐曲线必须同时带 `gpu_uuid`。**本 exporter 现在两代名字一起发**（3.x 的 `..._BANDWIDTH_TOTAL` + 四条错误计数，和 4.9 的四条新名），一份部署能同时喂两代面板。结构上唯一的差别还是：真实 DCGM 的 NVLink 错误计数是全卡加总，本 exporter 给的是逐链路 series。
3. **GPU→Pod 归属是假的。** 真实 exporter 从进程映射推出 `PodName/NamespaceName/ContainerName`；
   这里默认写 `default/gpu-workload-<i>/main`。Prometheus 另外会自动注入 exporter pod 自己的
   `namespace/pod/service/endpoint` 标签，两套标签并存。
4. **调度不会因此改变**：节点仍然没有 `nvidia.com/gpu` 可分配资源，`kubectl get node -o wide` /
   `Allocatable` 里不会出现 GPU；要让 `nvidia-smi`、device plugin、`limits.nvidia.com/gpu: 1` 也能跑，需要路线 2。
5. **DCGM 独有语义不完整**：没有 profiling metric（DCM/模块激活）、没有 `DCGM_FI_DEV_PROCESS_*`、
   没有 MIG/instance 字段。需要的话按第 4 节办法自己补 emit。
6. 计数器随 pod 重启归零：`increase()` 能正确处理，但跨 3 小时以上窗口的“累计值”型面板要看清语义。
7. `GPU_SIM_INFO`、`DCGM_FI_DEV_GPU_COUNT` 是我加的非 DCGM 标准字段，仅为方便巡检；介意就删掉那两行 emit。

---

## 9. 排错

| 症状 | 处理 |
| --- | --- |
| `ImagePullBackOff` | 离线集群：把 `python:3.12-slim` 换成你们内网仓库的镜像；或去掉 image 改用节点上的 python（textfile 模式，第 7 节） |
| pod `CreateContainerConfigError` | ConfigMap 还没建/名字不对：必须是 namespace `gpu-sim` 下名为 `gpu-sim-script`、key 为 `gpu_metrics_sim.py` |
| pod `CrashLoopBackOff` | `kubectl -n gpu-sim logs ds/gpu-metrics-sim --tail=50`；常见是 env 里数字写错（脚本会打印 `bad number for ...`） |
| 只有部分节点有数据 | `kubectl -n gpu-sim get ds` 看 desired/ready；被排除的节点检查 taint（清单已 `tolerations: operator: Exists`） |
| Prometheus 里搜不到 target | 99% 是 selector 问题：`kubectl -n monitoring get prometheus -o jsonpath='{.items[*].spec.serviceMonitorSelector}'`，再 `kubectl -n gpu-sim label servicemonitor gpu-metrics-sim release=<那个 release>` |
| 告警不出现 | 同上但换 `ruleSelector`：`kubectl -n gpu-sim label prometheusrule gpu-metrics-sim release=<release>`；或看 `kubectl -n gpu-sim describe prometheusrule gpu-metrics-sim` |
| `rate()` 图是台阶 | 把 `INTERVAL` 调到不大于 ServiceMonitor 的 `interval`（如 30s → 10s） |
| 想更“像真机” | `GPU_COUNT=auto`、`SIM_EVENTS=true`、`NVLINK_LINKS=12`、把 `MODEL_NAME` 换成你面板里的型号文本 |
| pod 被 PSP/PSA 拦 | 清单已按 `restricted` 写（non-root、drop ALL caps、read-only rootfs）；namespace 上若强制 `restricted` 也应通过 |

## 10. 卸载

```bash
kubectl delete -f manifests.yaml
kubectl -n gpu-sim delete configmap gpu-sim-script
kubectl delete ns gpu-sim
```

---

## 11. 附：路线 1 现状（官方 dcgm-exporter 的 fake-GPU 模式）

下面都是**已在源码/仓库层面逐字核实**的事实，写在这里是为了不让你照网上旧教程抄错参数。

| 项目 | 核实结果 |
| --- | --- |
| 开关的真名 | `--fake-gpus`；env `DCGM_EXPORTER_USE_FAKE_GPUS`；默认 `false`。出处：`pkg/cmd/app.go` 里的 `cli.BoolFlag{Name: CLIUseFakeGPUs, Usage: "Accept GPUs that are fake, for testing purposes only", EnvVars: []string{"DCGM_EXPORTER_USE_FAKE_GPUS"}}`，`internal/pkg/appconfig/flag_names.go` 里 `FlagUseFakeGPUs = "fake-gpus"` |
| 不是什么 | 没有 `--fake`，也没有短别名。`-f` = `--collectors`（指标 CSV 文件），`-m` 现在 = `--configmap-data`。旧教程的 `-f fake -m 3` 会被理解成“读一个名叫 `fake` 的 CSV” |
| 假卡从哪来 | `--fake-gpus` 只是**放行** DCGM 报出的假设备，它不造卡。卡由 DCGM 的 NVML Injection 提供：`NVML_INJECTION_MODE=True` + `NVML_YAML_FILE=<yaml>`（`NVIDIA/DCGM/nvml-injection/README.md`）；数量/型号/显存全由那份 YAML 决定。4.x 没有任何“fake 卡数量/型号/显存”的 flag 或 env；`nv-hostengine` 自己也没有 fake 选项 |
| chart 身份 | 名字 `dcgm-exporter`，`version`/`appVersion` 都是 `4.9.0`，`kubeVersion: ">= 1.19.0-0"`。chart 位于仓库的 `deployment/` 目录（官方 README 给的安装方式是本地 chart 目录或打包好的 tgz） |
| 默认镜像 | `nvcr.io/nvidia/k8s/dcgm-exporter`，`image.tag: 4.9.0`（注释原文：每次发布同时发布 `<DCGM version>-<exporter version>-distroless`；`hack/versions.env` 里 `DCGM_VERSION=4.7.0`、`EXPORTER_VERSION=4.9.0`，常规 tag 形如 `4.7.0-4.9.0-ubuntu24.04`） |
| fake 怎么开 | chart 的 `values.yaml` 里**没有** `fakeGPU` 之类的 key。用顶层 `arguments: ["--fake-gpus"]`（README 原文：“Extra dcgm-exporter command line arguments, for flags with no `config` key”；`--fake-gpus` 不在 chart 拒绝的 flag 清单——监听地址 / metrics 文件 / web config / debug dump / pod label / pod UID / DRA 开关——里面）。等价写法是 env `DCGM_EXPORTER_USE_FAKE_GPUS=true` |
| ServiceMonitor | 默认开启，并且**必须先有 Prometheus Operator CRD**，否则 install 直接失败（README 原文：“install the Prometheus Operator CRDs first or add `--set serviceMonitor.enabled=false`”）。已装 kube-prometheus-stack 就没问题 |
| tolerations | `tolerations` 会**整体替换**默认列表，不是追加；fake-GPU 场景给一条 `operator: Exists` 最省事 |
| runtimeClass | README 建议的 `runtimeClassName: nvidia` 在**无驱动节点上不要设**（那条建议是给“默认运行时不注入 NVIDIA 驱动库”的集群的，这里连 NVIDIA runtime 都没有） |
| 指标命名代 | 官方 `4.9.0` 属于**4.x 新命名**（`DCGM_FI_DEV_GPU_UTIL_RATIO`、`GPU_TEMP_CELSIUS`、`SM_CLOCK_HERTZ`、`BOARD_POWER_WATTS`…），和本目录路线 3 用的 3.x 命名**不同代**，**量纲也不同**（百分比→比例、MiB→bytes、MHz→Hz、mJ→J）。改名就发生在 4.9.0 这次 release，**4.8.4 是最后一份默认 CSV 还用旧名的 release**。`-o/--use-old-namespace`（env `DCGM_EXPORTER_USE_OLD_NAMESPACE`，默认 `false`）**只改 pod/namespace/container 三个 label 名，不改指标名**。详见本文开头的「⚠ 先确认指标命名代（导入任何面板/告警前必读）」 |
| 健康探针路径 | 官方 pod 的探针是 `path: /health`（chart 模板 `livenessProbe`/`readinessProbe` 里 `httpGet: path: /health port: {{ .Values.service.port }}`，开 TLS 时 scheme 变 HTTPS）→ 你自己写探测/告警时别写成 `/healthz`（那是路线 3 exporter 的路径） |
| 改指标清单不用滚 pod | 原文：“The exporter reads its config file only at startup, so a changed chart-managed config changes this checksum and rolls the pods. **The metrics list needs no checksum: the running exporter reloads it.**” → 想只导出 NVLink 那几行，改 metrics ConfigMap 就够了，不用重启 daemonset |
| 指标/web 配置放在哪 | metrics 清单在 ConfigMap `<fullname>-metrics`，web config（TLS/basic auth）在 Secret；`--web-config-file`（env `DCGM_EXPORTER_WEB_CONFIG_FILE`，默认空）是 **dcgm-exporter 自己的 flag 名**，不是 prometheus/exporter-toolkit 的 `--web.config.file`（后者原文：“To specify which web configuration file to load, use the `--web.config.file` flag.”） |
| 不端 dashboard | released flag 清单里没有任何 dashboard 相关 flag，也没有 `--topology` 类 flag → dashboard 不会从 9400 端口拿，得自己导 JSON（本目录的或 grafana.com 12239） |
| 现成 examples | 仓库 `deployment/examples/` 有 `dcgm-exporter.yaml`、`service-monitor.yaml`、`networkpolicy.yaml`、`gpu-tainted-nodes-patch.yaml`（文件清单已核实）→ ServiceMonitor 的标签写法照抄 `examples/service-monitor.yaml` 比猜 values key 安全。本目录的 [dcgm-exporter-fake-daemonset.yaml](dcgm-exporter-fake-daemonset.yaml) 就是从 `examples/dcgm-exporter.yaml` 抄来改的 |
| 指标清单的自定义入口 | values 里的 **`customMetrics`**（多行字符串）。`deployment/templates/metrics-configmap.yaml` 全文逐字：`{{- if .Values.customMetrics }}` → `metrics: |` + `nindent 4`，否则回落到 `.Files.Get "files/default-counters.csv"`。ConfigMap data key 固定叫 `metrics`，名字来自 helper `dcgm-exporter.metricsConfigMapName`。容器读哪份文件由 `config.metrics[].file` 决定（main 的 values 快照里逐字看到 `/etc/dcgm-exporter/chart/metrics/default-counters.csv`）；chart README 原文：“The deprecated `--configmap-data` flag needs your own Role and a mounted token; use `config.metrics[].file` instead.” |
| `arguments` 落在哪 | AGENTS.md 原文：“`arguments` pass directly to dcgm-exporter. Use real flag names from `pkg/cmd/app.go`.” + “`arguments` and `extraEnv` override `config`.” → 落进容器 **args**，不是 command；**`extraEnv` 这个 key 确实存在**（我之前标“未核实”，现在算数） |
| 有没有 values.schema.json | **没有**：`https://raw.githubusercontent.com/NVIDIA/dcgm-exporter/main/deployment/values.schema.json` → HTTP 404 → 未知 key 不会让 helm 失败。但 chart 自带检查会拦：`dcgm-exporter.validateValues` / `rejectRemovedValues`（“A removed chart value fails rendering with its replacement named”）/ `rejectSettingOverrides`（拒绝与 `config` 冲突的 arguments/extraEnv） |
| 上游 example 的 env 名（不用 Helm 时用这几个） | `examples/dcgm-exporter.yaml` 逐字：`DCGM_EXPORTER_LISTEN: ":9400"`、`DCGM_EXPORTER_KUBERNETES: "true"`、`NODE_NAME` ← `fieldRef: spec.nodeName`，注释原文 “The image loads /etc/dcgm-exporter/config.yaml by default. The variables below override it.”；没有 args/command；`automountServiceAccountToken: false`；只有 `pod-gpu-resources` 一个 hostPath；`securityContext` 是 `runAsNonRoot: false` / `runAsUser: 0` / `capabilities.add: ["SYS_ADMIN"]  # Required for profiling metrics (DCGM_FI_PROF_*)` / `drop: ["ALL"]` / `allowPrivilegeEscalation: false`，并注明“非 root 且不采 PROF 指标就改 runAsNonRoot: true / runAsUser: 1000 并去掉 SYS_ADMIN” |
| chart 在 Windows/无 symlink 的 checkout 上会 fail | repo 的 `deployment/files/default-counters.csv` 是 **symlink** → `../../etc/default-counters.csv`；模板逐字：读到内容 trim 后等于 `"../../etc/default-counters.csv"` 就 `fail "source-chart defaults need symlink support; run 'task helm:package' to build a self-contained chart"`。Ubuntu clone 无影响；`core.symlinks=false` 时要么 `task helm:package`，要么给 `customMetrics` 绕过 `files/` |
| `--kubernetes-gpu-id-type` | flag 逐字（`app.go` L295-302）：`Usage: "Map Kubernetes resources to pods using GPU ID \`TYPE\`. Possible values: '%s', '%s'"`，env `DCGM_EXPORTER_KUBERNETES_GPU_ID_TYPE`，默认取 `defaults.KubernetesGPUIdType`（= `appconfig.GPUUID`）。两个候选字面量**极可能是 `uid` / `device-name` 但我还没逐字读到常量** |
| UUID label 能不能改名 | `labels.go` 注释原文：“uuidLabel is included because the selected GPU UUID label name remains configurable”，代码里只追到 `metriclabels.IsBuiltIn(metricGroup, label, metric.SelectedUUIDLabelName())`，`SelectedUUIDLabelName()` 的定义位置和对应 flag/env **还没定位**（旧版 app.go 全文里没有任何 uuid-label flag）→ recipe 先别依赖 UUID label 改名 |
| 4.9.0 相对 4.8.4 是**整体重写** | Makefile 被删（599 行）换成 `Taskfile.yml` + Bazel；配置文件换成 config v2（新增 `etc/config.yaml`）；chart 模板整套重写，并**删掉了 `role.yaml` / `rolebinding.yaml`**；`--configmap-data` 已 deprecated | release commit `4e663a526c4624ad0e18ad816f09b7be2c5348a7` 的 diffstat（961 个文件）；`deployment/AGENTS.md`、`deployment/README.md` |
| 假卡要真出数据还差什么 | 光有 `--fake-gpus` 不够，要 DCGM 侧 NVML Injection（`NVML_INJECTION_MODE`/`NVML_YAML_FILE`）。官方 mock e2e 脚本原文：“It needs a DCGM development build with NVML injection (`nv-hostengine` and `dcgmi` on PATH) and must run as root.”，而且 “the fixtures must match `DCGM_VERSION`”；**NVSwitch / NVLink fabric 要另一份 NVSDM mock**（`--dcgm-nvsdm-mock-yaml`），NVML 注入只造 GPU | `hack/task/test-e2e-mocks.sh`（逐字）、`internal/e2e/cli/nvml_injection.go`、`internal/e2e/cluster/local_nvswitch.go` |
| 官方发布镜像里有没有 `nv-hostengine`/`dcgmi`/注入库 | **强烈指向“没有”**：Bazel 的 `product` 目标只 stage Go 二进制 + license notice，`verify-image.sh` 用 OCI label 把 base 锁成 distroless（`org.opencontainers.image.base.name`、`com.nvidia.dcgm.version`）。Dockerfile 最终 COPY 清单还在读 ⇒ 这条按 [PARTIAL] 用 | `hack/bazel/stage-artifacts.sh`、`hack/task/verify-image.sh`（逐字） |
| exporter 自己有哪些计数器 | 从 9001 往上：`XIDErrorsCount`、`ClockEventsCount`、`GPUHealthStatus`、`P2PStatus`、`XIDErrorsTotal`、`ClockEventsTotal`、`SystemHealthStatus` + 5 条 field-policy（9007–9011）；注释原文 “Exporter counters run from 9001 upward, above the DCGM field IDs.” ⇒ 本目录的模拟脚本只发了其中 4 条（XID / clock 的 `_TOTAL` 与 `_COUNT`），health / P2P / field-policy **没模拟**，因为取值语义还没核实 | `internal/pkg/counters/exporter_counters.go`（head+tail 逐字） |
| NVLink/NVSwitch 字段名从哪来（exporter 没有硬编码白名单） | 字段全集就是 go-dcgm 的 `pkg/dcgm/const_fields.go`（269,453 B，首行 “Code generated by gen-fields; DO NOT EDIT.”），可用性由 DCGM 元数据 `FieldSupportsEntityGroup` 决定；探测子命令的 `--field-names` Usage 就是 “path to go-dcgm const_fields.go” | `tests/cmd/e2e-dcgm-probe/gpu_link_fields.go`（逐字） |
| 还有别的 fake GPU 方案吗 | 官方 repo 里没有 fake device plugin；`pevik` 名下 24 个可见仓库里没有一个名字含 fake/gpu/nvidia/dcgm/operator ⇒ **别依赖** `pevik/nvidia-fake-gpu-operator`（很可能已删/改名）；gpu-operator chart 的确切路径我没定位到（`helm/...` 三连 404），值 key 请用 `helm show values` 自查 | `api.github.com/users/pevik/repos?per_page=100`、contents API |

顺带列出与“调模拟行为”相关的默认 flag（都来自 released flag 契约文件，改之前 `helm template` 里确认渲染位置）：`-a/--address :9400`、`-c/--collect-interval 30000`（fake 值的刷新节奏）、`-x/--xid-count-window-size 300000`（XID 计数窗口，影响 XID 告警灵敏度）、`-s/--switch-devices f` / `-p/--cpu-devices` / `-d/--devices`（设备范围，NVSwitch 要靠它才纳入）、`-k/--kubernetes`、`--kubernetes-gpu-id-type uid`、`-n/--no-hostname`、`--enable-exporter-metrics false`（exporter 自监控指标）、`--max-concurrent-scrapes 16`、`--web-read-timeout 10s` / `--web-write-timeout 30s`、`--dump-enabled false`、`--enable-pprof`、`--log-format text`、`-r/--remote-hostengine-info localhost:5555`。

安装（用仓库里的本地 chart，避开我此前没依据的 helm repo URL 猜测）：

```bash
# 假设 gpu-sim/ 与 clone 出来的 dcgm-exporter/ 同级；不同级就把 -f 后面的路径改成实际路径
git clone --depth 1 https://github.com/NVIDIA/dcgm-exporter.git
cd dcgm-exporter
helm lint ./deployment
helm template dcgm-exporter ./deployment -f ../gpu-sim/dcgm-exporter-fake-values.yaml \
  | grep -n -B4 -A8 -- '--fake-gpus'      # 必须看到 flag 真渲染进了 DaemonSet 的容器
helm install dcgm-exporter ./deployment -n monitoring --create-namespace \
  -f ../gpu-sim/dcgm-exporter-fake-values.yaml

# ServiceMonitor 不被选中时（selector 问题）直接补标签，别猜未核实的 values key
kubectl -n monitoring label servicemonitor dcgm-exporter release=<你的 kube-prometheus-stack release 名> --overwrite
```

**已经核实到可以直接照抄执行的部分**：`--fake-gpus` 的 flag/env 名与 Usage 原文、它在 config 文件里**没有** key（只能走 `arguments` 或 `extraEnv`）、4.9.0 chart 的 metrics 挂载形状（目录 `/etc/dcgm-exporter/chart/metrics` + 文件名 `default-counters.csv`、chart 自己禁止 subPath、env 名 `DCGM_EXPORTER_CONFIG_FILE`）、NVLink 两代字段名与 `nvlink` label 的取值形态、以及旧名解析的三档判定框架。细节全在本文末尾的「本轮逐字补充」。

**还要等收尾的（所以先别当事实用）**：go-dcgm `legacyDCGMFields` 对我那两份 CSV 里每个名字的逐名判定（决定 B 路会不会启动即失败）、Dockerfile 最终镜像的 COPY 清单（决定“官方镜像在无驱动节点上起不起得来”）、`DCGM_EXP_GPU_HEALTH_STATUS` / `DCGM_EXP_P2P_STATUS` 的 label 取值语义、NVSwitch 的字段名、以及 `deployment/README.md` 里 `customMetrics` 的 Deprecated 原文与 `serviceMonitor.enabled` 的默认值（这两句现在仍是 [PARTIAL]，之前我当成原文引用过，已降级）。

在此之前可以放心做的：`helm lint` / `helm template`（纯客户端，不碰集群）、以及“先把曲线和告警跑起来”——那直接用本目录的路线 3（第 2 节）。真正要等的是 `NVML_INJECTION_MODE` / `NVML_YAML_FILE` 这两个 env 和那份 YAML 的内容。

---

## 本轮逐字补充（这一轮新增的证据与已降级项）

### 1. 旧名到底还能不能用：4.9.0 自己给的三档判定

新增的静态测试 `internal/pkg/counters/shipped_metric_names_test.go` 用了两个 go-dcgm API：`_, known := dcgm.GetFieldID(name)` 和 `dcgm.IsLegacyField(name)`，测试注释原文：

> "deprecatedFieldsWithOwnID lists DCGM 4.7 fields that dcgm_fields.h marks as deprecated but that keep their own field ID, so `dcgm.IsLegacyField` does not report them. Shipped files must use the replacement names instead."

于是名字分三档：**canonical**（`dcgmFields`）／**legacy alias**（`legacyDCGMFields`）／**deprecated 但保留自己的 field id**（`GetFieldID` 认、`IsLegacyField` 不报，该文件里逐字列了 39 个）。要点：

- 那 39 个的名单里命中 [oldnames-counters.csv](oldnames-counters.csv) 的有 8 个（`SM_CLOCK`、`MEM_CLOCK`、`TOTAL_ENERGY_CONSUMPTION`、`MEM_COPY_UTIL`、`ENC_UTIL`、`DEC_UTIL`、`FB_FREE`、`FB_USED`），外加我注释掉的 `FB_TOTAL`、`BAR1_TOTAL/USED/FREE`、`FAN_SPEED` ⇒ **它们在 4.9.0 一定还能解析**（那份测试反过来要求它们 `GetFieldID` known==true）。
- 那份测试只约束**官方自带的两份 CSV**：`t.Errorf("%s uses legacy field name %s", source, name)` / `t.Errorf("%s uses %s, which go-dcgm does not know", source, name)`。⇒ “官方 CSV 全用新名”**不等于**旧名解析失败；旧名只对自定义 CSV 有意义，而“自定义 CSV 里旧名怎么解析”由 `hack/bump-go-dcgm/field_maps.go` 那张合并表决定（原文 “returns one lookup table containing both canonical and legacy field names.”）。
- 同一个文件还确认两件事：`DCGM_EXP_*` 行被显式跳过（`continue // Exporter-owned names are not DCGM fields.`）；`etc/dcp-metrics-included.csv` 必须与 `etc/default-counters.csv` 逐字节一致（错误串 “must stay byte-identical to”）⇒ **只用一份 CSV 就够**。
- 名字的权威清单在 go-dcgm 的 `pkg/dcgm/const_fields.go`（main 上 269,453 B，首行 “Code generated by gen-fields; DO NOT EDIT.”）；线上文档版字段 id 页：`https://docs.nvidia.com/datacenter/dcgm/latest/dcgm-api/dcgm-api-field-ids.html`。

### 2. 4.9.0 默认 CSV 的实测状态

`etc/default-counters.csv` @4.9.0 与 main 是**同一个 git blob**（`df564f85bdd3fa92f9591bffac89d92b9a0317cf`，13,489 B）⇒ head/tail 段逐字内容可直接当 4.9.0 用。已看到的：

- 前段活跃行全是新名：`*_HERTZ`、`*_CELSIUS`、`*_WATTS`、`*_JOULES_TOTAL`、`GPU_UTIL_RATIO`、`FB_USED_BYTES`，一直到 `DCGM_FI_DEV_GPU_BASE_THROTTLE_SECONDS_TOTAL`；`DCGM_FI_DEV_BOARD_POWER_WATTS` 另在 `tests/host/testdata/flag-equivalent-counters.csv` 里逐字出现（`DCGM_FI_DEV_BOARD_POWER_WATTS, gauge, Power draw.`）⇒ 是有效 field id。
- NVLink 段：`DCGM_FI_PROF_NVLINK_TX_BYTES` / `_RX_BYTES` **注释状态**，`DCGM_EXP_PCIE_REPLAY_TOTAL` 也是注释状态；同段活跃的是 `DCGM_FI_DEV_VGPU_LICENSE_STATUS` 和 `DCGM_FI_DRIVER_VERSION, label, Driver Version` ⇒ 官方 CSV 里“类型”那一列允许第三种关键字 **`label`**（我先前只写了 gauge/counter）。
- 对照 3.x（tag `3.3.9-3.6.1` 逐字）：`DCGM_FI_DEV_NVLINK_BANDWIDTH_TOTAL` 是**活跃行**，四条错误计数（`..._CRC_FLIT_ERROR_COUNT_TOTAL`、`..._CRC_DATA_ERROR_COUNT_TOTAL`、`..._REPLAY_ERROR_COUNT_TOTAL`、`..._RECOVERY_ERROR_COUNT_TOTAL`，注意 **`CRC_` 在前**）全部注释；3.x 里**没有** `DCGM_FI_DEV_NVLINK_PPCNT_*` 家族，也没有 `DCGM_EXP_P2P_STATUS`。

### 3. NVLink 命名的三代演变（这条现在闭环了）

| 时代 | 承载形态 | 证据状态 |
| --- | --- | --- |
| 3.x | 全卡加总的 counter：`DCGM_FI_DEV_NVLINK_BANDWIDTH_TOTAL` + 四条错误计数，没有逐链路 label | 逐字（3.x CSV） |
| 4.4–4.6 | **链路号编在字段名里**：按 link 0..17 生成的 `DCGM_FI_DEV_NVLINK_THROUGHPUT_L%d`、`DCGM_FI_PROF_NVLINK_L%d_TX_BYTES`、`DCGM_FI_PROF_NVLINK_L%d_RX_BYTES`（还有 `..._THROUGHPUT_TOTAL`、`DCGM_FI_PROF_NVLINK_TX/RX_BYTES_PER_LINK`、`..._PPCNT_RECOVERY_TIME_BETWEEN_LAST_TWO`）——4.9.0 的弃用名单逐字列了这些 | 逐字（弃用名单，`deprecatedPerLinkFields()`，`for link := 0; link <= 17; link++`） |
| 4.7 / 4.9 | **新字段名 + `nvlink` label**：`DCGM_FI_PROF_NVLINK_TX_BYTES`/`_RX_BYTES`（gauge，字节/秒）+ `DCGM_FI_DEV_NVLINK_TX_BYTES_TOTAL`/`_RX_BYTES_TOTAL`（counter）；`nvlink` 取值 = `strconv.Itoa(link.Link)`，关联必须配 `gpu_uuid` | 逐字（`tests/k8s/nvlink_fabric_contract_test.go`） |

同一份注释原文值得记住：“The profiling pair needs DCGM profiling support; DCGM documents the byte totals as NVLink 5 only. Any one of them proves the exporter reports a link.” ⇒ 真机上这四条能不能出，取决于**有没有 profiling 支持**和**是不是 NVLink 5**（Hopper 及之前只有 PROF 那对可用）。Ampere 及更早还需要 `datacenter-gpu-manager-4-proprietary`（镜像里已带）。

本目录的模拟脚本已经**两代名字一起发**（NVLink 的 3.x 名 + 4.9 名），所以一份部署能同时喂旧名面板和新名面板。

### 4. exporter 自有的计数器（`DCGM_EXP_*`，不是 DCGM field）

`internal/pkg/counters/exporter_counters.go` 注释原文 “Exporter counters run from 9001 upward, above the DCGM field IDs.”，枚举顺序即 id：9001 `XIDErrorsCount`、9002 `ClockEventsCount`、9003 `GPUHealthStatus`、9004 `P2PStatus`、9005 `XIDErrorsTotal`、9006 `ClockEventsTotal`、9007–9011 五条 field-policy（Enabled / CurrentValue / Threshold / ViolationCount / LastTriggerTimestampSeconds）、9012 `SystemHealthStatus`。语义（README 原文口径）：

- `_TOTAL` 是**自 exporter 启动的累计**、按 label 分序列（XID 按 `xid`，clock 按 `clock_event`），用 `increase()` / `rate()`；`_COUNT` 是**最近一个采集窗口**内观察到的次数（窗口大小 = `--xid-count-window-size` / `--clock-events-count-window-size`），用 gauge 读。
- XID 值 `0` 视为无错误、不计数；启动时已经激活的 throttle reason 只初始化状态、**不**加计数（“首次只初始化”这条我在模拟脚本里照做了，并用探针验证过 `_TOTAL` 单调不减）。
- 这些累计在 **exporter 重启或热加载时会清零/重建**（collector 重建），所以别拿它当长期趋势基数；它们在后台按 `--collect-interval` 轮询。默认 CSV 里这几行是注释状态。
- 本目录模拟脚本发了 4 条（`DCGM_EXP_XID_ERRORS_TOTAL`/`_COUNT`、`DCGM_EXP_CLOCK_EVENTS_TOTAL`/`_COUNT`）。**没发** `DCGM_EXP_GPU_HEALTH_STATUS`、`DCGM_EXP_P2P_STATUS`、`DCGM_EXP_SYSTEM_HEALTH_STATUS` 和 field-policy 五条，因为取值/label 语义还没核实。另注意：`DCGM_EXP_PCIE_REPLAY_TOTAL` 在默认 CSV 里出现过，但不在上面那段枚举里（要么枚举被截断，要么它是 go-dcgm 侧的 field）——这条别当结论用。
- 我用的 `clock_event` label **取值字符串**（`SW_POWER_CAP` / `HW_THERMAL_SLOWDOWN` / `HW_POWER_BRAKE`）是我起的名字，不是 DCGM 已核实的拼法。

### 5. chart 4.9.0 的挂载形状，以及本目录那份手写 daemonset 的关系

逐字来自 `tests/static/chart_paths_test.go` 与 `tests/k8s/chart_mounts_contract_test.go`：

- ConfigMap 名与 volume 名都是 `dcgm-exporter-metrics`（默认 release `dcgm-exporter` 下），data key 是 `metrics`；挂载点是**目录** `/etc/dcgm-exporter/chart/metrics`，目录里的文件名 `default-counters.csv`；**chart 自己禁止 subPath**（静态测试里 `mount.SubPath != ""` 直接算错），所以 key→文件名的映射只能靠 `items: [{key: metrics, path: default-counters.csv}]`（这一小段我仍是 [PARTIAL]）。
- 容器读 config 靠 env **`DCGM_EXPORTER_CONFIG_FILE`**（值指向 chart 的 config 目录）；其它目录：TLS `/etc/dcgm-exporter/tls`、web-config `/etc/dcgm-exporter/chart/web-config`、debug dump `/tmp/dcgm-exporter-debug`。
- 关键差别：4.9.0 的 chart **不再覆盖镜像自带的** `/etc/dcgm-exporter/default-counters.csv`（测试注释原文：“the image's own metrics list, which older values files mounted the chart's list over”）。
- 所以 [dcgm-exporter-fake-daemonset.yaml](dcgm-exporter-fake-daemonset.yaml) 里“单文件 subPath 挂到 `/etc/dcgm-exporter/default-counters.csv` + env `DCGM_EXPORTER_COLLECTORS`”这套写法**仍然能跑**（`collectors` flag/env 在 4.9.0 映射到 config 的 `metrics[0].file`，而 flag/env 优先于 config 文件），但它已经不是 4.9.0 chart 的形状；要跟 chart 一致就挂目录、走 `DCGM_EXPORTER_CONFIG_FILE`。手写版的好处是不用 Helm、也不会把 `config.yaml` 遮掉。

### 6. config v2 的两条实用规则

- `tests/host/testdata/config/README.md` 原文：“They are kept in step with the config fixtures in the nv-exporter repository (the Rust exporter that reads the same YAML files) on a best-effort basis; there is no sync script” ⇒ 这套 config 文件是**跨实现（Go/Rust）共用**的约定。
- 同一目录的 fixture 名与说明表明：**`window:` 覆盖只能挂在 window counter 字段上**，挂普通字段直接启动失败（“startup errors: a window override on a field that is not a window counter”）⇒ 想调事件类指标的窗口，只有 `_COUNT` 那类 window counter 吃 `window:`（CLI 侧对应 `--xid-count-window-size` / `--clock-events-count-window-size`）。
- `--fake-gpus` 在 config 文件里**没有 key**（`etc/config.yaml` 尾部的 flag 清单把它和 `-o`、`-n`、`--replace-blanks-in-model-name`、`--config-file`、`--disable-startup-validate`、已弃用的 `-m` 一起列为“没有对应 key”的那批；同文件原文 “Flags and environment variables override this file.”）⇒ 只能 `arguments: ["--fake-gpus"]` 或 env。如果哪天 config 解析因为你的 CSV 报错，`--disable-startup-validate` 是候选逃生阀（**这条我没核实**）。

### 7. 官方 mock 场景清单（哪些真的不需要 GPU）

`hack/task/test-e2e-mocks.sh` 逐字（跑法 `task test:e2e:mocks`）：

> "Run the host e2e scenarios that need no GPU … the fixtures must match `DCGM_VERSION`." / "It needs a DCGM development build with NVML injection (`nv-hostengine` and `dcgmi` on PATH) and must run as root."

- 注入开关是 CLI 传的：`--dcgm-nvml-injection-yaml <fixture>`（GPU fixture：`H200.yaml`、`H200-With-MIG.yaml`）与 `--dcgm-nvsdm-mock-yaml <fixture>`。
- 纯 config 类场景连注入 fixture 都不要：`host/configInspection`、`host/configStartupErrors`（原文 “need neither a GPU nor an NVML injection fixture”）、`host/configFile`、`host/configPrecedence`。
- 出指标的场景需要注入：`host/nvmlInjectionMetrics`、`host/configServesMetrics`、`host/watchGroups`、`host/configEnrichment`、`host/hpcJobMapping`、`host/reload`（共用 `H200.yaml`；原文提醒用注入文件的场景不能和不用的共用一次 run）、`host/migXidCounters`（`H200-With-MIG.yaml`）。
- **NVSwitch / NVLink fabric 遥测要另一份 NVSDM mock**（`host/nvsdmMockMetrics`），NVML 注入只把 GPU 造出来。

### 8. 已降级 / 仍待核实（我把话收回去的那几条）

- “The nodes need the NVIDIA driver.” 和“没有 Prometheus Operator CRD 就 `--set serviceMonitor.enabled=false`”这两句我现在只当 **[PARTIAL]**（之前当原文引用过）；`customMetrics` 的 Deprecated 原文、`serviceMonitor.enabled` 的默认值同理。
- 之前说的 `flag-equivalent-counters.csv` “144 行”作废：@4.9.0 实测整个文件只有 2 行。
- gpu-operator chart 路径（`helm/gpu-operator/values.yaml`）三连 404，`fake:` 这类 values key 从没核实过 ⇒ 只写“`helm show values` 自查”。`docs/deprecation.md`、`docs/official-dashboard-migration.md` 在 main 上不存在。
- kube-prometheus-stack 94.2.2 **确实不带任何 GPU/DCGM 面板**（`templates/grafana/dashboards-1.14` 整棵树里 0 个 dcgm-/gpu- 文件，已核实）⇒ 面板要么社区 12239（旧名），要么 repo 里那份 JSON（新名），要么本目录的 [dashboard.json](dashboard.json)。
