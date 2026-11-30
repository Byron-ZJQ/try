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
| [gpu-operator-clusterpolicy.yaml](gpu-operator-clusterpolicy.yaml) | **GPU Operator 路线**：一份可直接 `kubectl apply` 的 ClusterPolicy（`env-only` 的 fake 开关 + `dcgm.enabled: true` 的 NVML 注入位 + 关掉无 GPU 节点上跑不动的组件），外加把 initContainer 门槛造假的 preflight DaemonSet 和 A–E 五条绕法（见第三轮补充） |
| [oldnames-counters.csv](oldnames-counters.csv) | 3.x 时代的默认指标清单（逐字抄自上游），用来让 4.9.0 继续吐旧名、好复用本目录的面板和告警 |
| [newnames-counters.csv](newnames-counters.csv) | 4.9.0 自己那代（DCGM 4.7 新命名）的指标清单，逐字带出处标注 + 单位变化提醒；和上一行二选一。**注意单位不是只改名**（利用率 %→ratio、频率 MHz→Hz、显存 MiB→bytes），面板要跟 exporter 同一代 |
| [_smoke.py](_smoke.py), [_e2e.py](_e2e.py), [_alias_check.py](_alias_check.py), [_check_dash.py](_check_dash.py), [_check_yaml.py](_check_yaml.py), [_check_fakedm.py](_check_fakedm.py), [_check_exp.py](_check_exp.py), [_check_values.py](_check_values.py), [_check_cp.py](_check_cp.py), [_check_readme.py](_check_readme.py), [_csv_check.py](_csv_check.py), [_probe_env.py](_probe_env.py), [_probe_events.py](_probe_events.py), [_dbg.py](_dbg.py) | 本机自测/结构校验脚本（可选，不属于部署内容；跑法见第 0 节）。`_check_values.py` 会把 values 里注释掉的示例剥掉 `#` 再解析一遍，示例写错缩进会被抓；`_check_cp.py` 守 GPU Operator 那份 CR（顶层字段名必须落在 CRD 核实过的集合里、fake 开关必须是唯一活着的 env、ConfigMap 里每个指标名都要在 newnames CSV 里有 ACTIVE 出处、preflight 必须和 asset 的 initContainer 逐字同视角）；`_csv_check.py` 会比对两份 CSV 的名字/类型/单位并列出只对真实 exporter 有意义的行；`_check_readme.py` 管 README 自己：代码块必须闭合、开启的围栏要带语言标签、每张表格每行的列数都要和表头一致（GFM 会把超出表头的单元格直接丢掉，本轮就靠它抓到 6 行的“出处”列被吞），单元格里出现的竖线必须是转义过的 |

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

结构校验（不联网、不动集群，只读本地文件；每个脚本都以 `RESULT: ALL OK` 收尾，出现 `RESULT: n FAILING` 就是这份交付里有东西改坏了）：

```bash
for s in _check_yaml _check_fakedm _check_exp _check_values _check_cp _check_readme _csv_check _alias_check _check_dash; do
  printf '== %s\n' "$s"; python3 "$s.py" 2>&1 | tail -n 2
done
```

`_check_yaml.py` / `_check_fakedm.py` / `_check_cp.py` 装了 PyYAML 才走严格解析；没装会自动降级，这时首行会打 `parse mode: regex-only`（校验变弱但脚本照样绿）。PowerShell 里逐个 `& python ".\gpu-sim\_check_xx.py"` 再只筛 `RESULT` 即可；终端是 GBK 的话先 `$env:PYTHONIOENCODING="utf-8"`，否则中文和 `⚠` 会抛 `UnicodeEncodeError`。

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
| 假卡从哪来 | `--fake-gpus` 只是**放行** DCGM 报出的假设备，它不造卡。卡由 DCGM 的 NVML Injection 提供：`NVML_INJECTION_MODE=True` + `NVML_YAML_FILE=<yaml>`（`NVIDIA/DCGM/nvml-injection/README.md`）；数量/型号/显存全由那份 YAML 决定。4.x 没有任何“fake 卡数量/型号/显存”的 flag 或 env；`nv-hostengine` 自己也没有 fake 选项。**代码级补充（本轮）**：exporter 里读 fake 开关的地方是 `internal/pkg/collector/p2p_status_collector.go`——fake 时它直接喂合成值 `dcgm.NvLinkP2PStatus{Gpus: [][]dcgm.Link_State{{0,1},{1,0}}}` 且 UUID 用 `Source.SyntheticGPUUUID`（不走 fake 时的报错原文 “`… collector is disabled`”）⇒ **fake 这个开关本身只把 P2P/NVLink 状态这类“探测型”collector 变合成值，温度/功耗/利用率/NVLink 流量一概不合成**；`etc/config.yaml` 尾部那份 flag 清单里它也被标注成 `--fake-gpus tests only`（给测试用的，不是生产开关） |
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
| 指标清单的自定义入口 | **本轮定案（values.yaml 全文到手）**：`customMetrics` 官方已标废弃（原文 “customMetrics is deprecated: list the metrics in `config.metrics[].fields` instead of setting `file`.”，并给逐字示例 `- {name: DCGM_FI_DEV_GPU_TEMP_CELSIUS, prometheus_type: gauge, help: GPU temperature (in C).}`）。另有一条会**直接 fail 渲染**的坑（原文）：“Mounting at /etc/dcgm-exporter/default-counters.csv fails the render while the chart renders `config` and no config.metrics[].file names that path (the default does not): list the metrics in config.metrics[].fields instead, or point config.metrics[].file at your own file.” ⇒ 走 chart 就**别**把 CSV 挂到 `/etc/dcgm-exporter/default-counters.csv`；本目录那份手写 daemonset 才那么挂（它不经 chart，用的是 exporter 自己的默认路径）。ConfigMap data key 固定叫 `metrics`（helper `dcgm-exporter.metricsConfigMapName`）；容器读哪份文件由 `config.metrics[].file` 决定（默认 `/etc/dcgm-exporter/chart/metrics/default-counters.csv`，逐字） |
| `arguments` 落在哪 | AGENTS.md 原文：“`arguments` pass directly to dcgm-exporter. Use real flag names from `pkg/cmd/app.go`.” + “`arguments` and `extraEnv` override `config`.” → 落进容器 **args**，不是 command；**`extraEnv` 这个 key 确实存在**（我之前标“未核实”，现在算数） |
| 有没有 values.schema.json | **没有**：`https://raw.githubusercontent.com/NVIDIA/dcgm-exporter/main/deployment/values.schema.json` → HTTP 404 → 未知 key 不会让 helm 失败。但 chart 自带检查会拦：`dcgm-exporter.validateValues` / `rejectRemovedValues`（“A removed chart value fails rendering with its replacement named”）/ `rejectSettingOverrides`（拒绝与 `config` 冲突的 arguments/extraEnv） |
| 上游 example 的 env 名（不用 Helm 时用这几个） | `examples/dcgm-exporter.yaml` 逐字：`DCGM_EXPORTER_LISTEN: ":9400"`、`DCGM_EXPORTER_KUBERNETES: "true"`、`NODE_NAME` ← `fieldRef: spec.nodeName`，注释原文 “The image loads /etc/dcgm-exporter/config.yaml by default. The variables below override it.”；没有 args/command；`automountServiceAccountToken: false`；只有 `pod-gpu-resources` 一个 hostPath；`securityContext` 是 `runAsNonRoot: false` / `runAsUser: 0` / `capabilities.add: ["SYS_ADMIN"]  # Required for profiling metrics (DCGM_FI_PROF_*)` / `drop: ["ALL"]` / `allowPrivilegeEscalation: false`，并注明“非 root 且不采 PROF 指标就改 runAsNonRoot: true / runAsUser: 1000 并去掉 SYS_ADMIN” |
| chart 在 Windows/无 symlink 的 checkout 上会 fail | repo 的 `deployment/files/default-counters.csv` 是 **symlink** → `../../etc/default-counters.csv`；模板逐字：读到内容 trim 后等于 `"../../etc/default-counters.csv"` 就 `fail "source-chart defaults need symlink support; run 'task helm:package' to build a self-contained chart"`。Ubuntu clone 无影响；`core.symlinks=false` 时要么 `task helm:package`，要么给 `customMetrics` 绕过 `files/` |
| `--kubernetes-gpu-id-type` | flag 逐字（`app.go` L295-302）：`Usage: "Map Kubernetes resources to pods using GPU ID \`TYPE\`. Possible values: '%s', '%s'"`，env `DCGM_EXPORTER_KUBERNETES_GPU_ID_TYPE`，默认取 `defaults.KubernetesGPUIdType`（= `appconfig.GPUUID`）。**本轮逐字读到常量**（`internal/pkg/appconfig/const.go`）：`GPUUID KubernetesGPUIDType = "uid"`、`DeviceName KubernetesGPUIDType = "device-name"` ⇒ 两个合法取值就是 `uid` / `device-name` |
| UUID label 能不能改名 | `labels.go` 注释原文：“uuidLabel is included because the selected GPU UUID label name remains configurable”，代码里只追到 `metriclabels.IsBuiltIn(metricGroup, label, metric.SelectedUUIDLabelName())`，`SelectedUUIDLabelName()` 的定义位置和对应 flag/env **还没定位**（旧版 app.go 全文里没有任何 uuid-label flag）→ recipe 先别依赖 UUID label 改名 |
| 4.9.0 相对 4.8.4 是**整体重写** | Makefile 被删（599 行）换成 `Taskfile.yml` + Bazel；配置文件换成 config v2（新增 `etc/config.yaml`）；chart 模板整套重写，并**删掉了 `role.yaml` / `rolebinding.yaml`**；`--configmap-data` 已 deprecated；**出处**：release commit `4e663a526c4624ad0e18ad816f09b7be2c5348a7` 的 diffstat（961 个文件）；`deployment/AGENTS.md`、`deployment/README.md` |
| 假卡要真出数据还差什么 | 光有 `--fake-gpus` 不够，要 DCGM 侧 NVML Injection（`NVML_INJECTION_MODE`/`NVML_YAML_FILE`）。官方 mock e2e 脚本原文：“It needs a DCGM development build with NVML injection (`nv-hostengine` and `dcgmi` on PATH) and must run as root.”，而且 “the fixtures must match `DCGM_VERSION`”；**NVSwitch / NVLink fabric 要另一份 NVSDM mock**（`--dcgm-nvsdm-mock-yaml`），NVML 注入只造 GPU；**出处**：`hack/task/test-e2e-mocks.sh`（逐字）、`internal/e2e/cli/nvml_injection.go`、`internal/e2e/cluster/local_nvswitch.go` |
| 官方发布镜像里有没有 `nv-hostengine`/`dcgmi`/注入库 | **强烈指向“没有”**：Bazel 的 `product` 目标只 stage Go 二进制 + license notice，`verify-image.sh` 用 OCI label 把 base 锁成 distroless（`org.opencontainers.image.base.name`、`com.nvidia.dcgm.version`）。Dockerfile 最终 COPY 清单还在读 ⇒ 这条按 [PARTIAL] 用；**出处**：`hack/bazel/stage-artifacts.sh`、`hack/task/verify-image.sh`（逐字） |
| exporter 自己有哪些计数器 | 从 9001 往上：`XIDErrorsCount`、`ClockEventsCount`、`GPUHealthStatus`、`P2PStatus`、`XIDErrorsTotal`、`ClockEventsTotal`、`SystemHealthStatus` + 5 条 field-policy（9007–9011）；注释原文 “Exporter counters run from 9001 upward, above the DCGM field IDs.” ⇒ 本目录的模拟脚本只发了其中 4 条（XID / clock 的 `_TOTAL` 与 `_COUNT`），health / P2P / field-policy **没模拟**，因为取值语义还没核实；**出处**：`internal/pkg/counters/exporter_counters.go`（head+tail 逐字） |
| NVLink/NVSwitch 字段名从哪来（exporter 没有硬编码白名单） | 字段全集就是 go-dcgm 的 `pkg/dcgm/const_fields.go`（269,453 B，首行 “Code generated by gen-fields; DO NOT EDIT.”），可用性由 DCGM 元数据 `FieldSupportsEntityGroup` 决定；探测子命令的 `--field-names` Usage 就是 “path to go-dcgm const_fields.go”；**出处**：`tests/cmd/e2e-dcgm-probe/gpu_link_fields.go`（逐字） |
| 还有别的 fake GPU 方案吗 | 官方 repo 里没有 fake device plugin；`pevik` 名下 24 个可见仓库里没有一个名字含 fake/gpu/nvidia/dcgm/operator ⇒ **别依赖** `pevik/nvidia-fake-gpu-operator`（很可能已删/改名）；gpu-operator 的 chart 已定位（**本轮新定案**，见文末「第二轮逐字补充」）：`deployments/gpu-operator/`，`values.yaml` 全文已读完 —— **整份 values 里没有任何 `fake` 类 key**，而且它**不内嵌 dcgm-exporter 子 chart**（依赖只有 node-feature-discovery），`dcgmExporter:` 那一段是被渲染进 ClusterPolicy CR 的；**出处**：`api.github.com/users/pevik/repos?per_page=100`、contents API、`deployments/gpu-operator/{Chart.yaml,values.yaml}`、`config/crd/bases/nvidia.com_clusterpolicies.yaml` |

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

**本轮已经补完的**：`deployment/values.yaml` 与 gpu-operator `deployments/gpu-operator/values.yaml` 的**全文**（两份都没有任何 fake key）、`customMetrics` 的废弃原文与替代写法、挂载遮住 `config.yaml` 那条坑、chart 明确拒绝哪些 `arguments`、gpu-operator 那个 initContainer 的原文等待条件与两个 `nvidia.com/gpu.deploy.*` label、device plugin 只有 `auto|nvml|tegra` 且没有 mock 策略、4.8.x↔4.9.0 的 label 常量逐名比对、`etc/1.x-compatibility-metrics.csv` 全文、`customMetrics` 的废弃原文与替代写法、`serviceMonitor.enabled` 的默认值、`--kubernetes-gpu-id-type` 的两个合法取值、`DCGM_EXP_GPU_HEALTH_STATUS`/system health/P2P 的 label 与取值、NVSwitch 侧「根本没有可 grep 的字段名录」这条边界 ⇒ 逐字引文都集中在文末**「第二轮逐字补充」**那一节。**仍未定案（所以先别当事实用）**：go-dcgm `const_fields.go`（269 KB，本轮仍抓不下来）里每个名字属于「canonical / legacy alias / deprecated 保号」哪一档（这决定 B 路会不会启动即失败，逃生阀是 `--disable-startup-validate`）、Dockerfile 最终镜像里到底有没有 `nv-hostengine`/`dcgmi`（⇒“官方镜像能不能在无驱动节点上跑起来”只能算 PARTIAL，仓库里也没有静态清单，只能 `docker run --rm --entrypoint ls <镜像> -la /usr/bin /usr/lib64` 自己验）、NVSwitch 的 DCGM 字段名（终局 grep 见文末「第二轮逐字补充」第 5 节）。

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

- “The nodes need the NVIDIA driver.” 和“没有 Prometheus Operator CRD 就 `--set serviceMonitor.enabled=false`”这两句我现在只当 **[PARTIAL]**（之前当原文引用过）；但 `customMetrics` 的 Deprecated 原文和 `serviceMonitor.enabled` 的默认值（chart 默认 `true`，gpu-operator 侧也是 `true`、`interval: 15s`、`honorLabels: false`）**本轮已逐字定案**，不再是 PARTIAL。
- 之前说的 `flag-equivalent-counters.csv` “144 行”作废：@4.9.0 实测整个文件只有 2 行。
- gpu-operator chart 路径本轮已定案（`deployments/gpu-operator/`，`values.yaml` 全文已读 ⇒ **没有 fake key、不内嵌 dcgm-exporter 子 chart**，细节在文末「第二轮逐字补充」）；只剩 CRD 里 `migManager` 之后那批组件有没有 `fake` 字段仍是 [UNCERTAIN]（我的抓取硬截在 ~100 KB）。`docs/deprecation.md`、`docs/official-dashboard-migration.md` 在 main 上不存在。
- kube-prometheus-stack 94.2.2 **确实不带任何 GPU/DCGM 面板**（`templates/grafana/dashboards-1.14` 整棵树里 0 个 dcgm-/gpu- 文件，已核实）⇒ 面板要么社区 12239（旧名），要么 repo 里那份 JSON（新名），要么本目录的 [dashboard.json](dashboard.json)。

---

## 第二轮逐字补充（官方 chart / gpu-operator / 命名与 label 定案）

这一轮把之前只拿到 head+tail 的大文件都补完了：`deployment/values.yaml`（15,464 B，**全文**）、gpu-operator 的 `deployments/gpu-operator/values.yaml`（**全文**）与 `Chart.yaml`（全文）、ClusterPolicy CRD 前 1,934 行、operator 的两份 assets DaemonSet（全文）、`metriclabels/labels.go`（全文）、`transformation/const.go`（全文 + 与 4.8.x 逐名比对）、`k8s-device-plugin` 的 `plugin-manager.go`（全文）、kubelet `deviceplugin/v1beta1/constants.go`（全文）、`etc/README.md`（全文）、`etc/1.x-compatibility-metrics.csv`（全文）。

### 1. dcgm-exporter 自带 chart：定案

- `deployment/values.yaml` 全文里**没有任何 `fake` / `fakeGpus` key**（复现：`curl -s .../deployment/values.yaml | grep -n -i fake` 应为空）⇒ `arguments` / `extraEnv` 是唯一注入通道。
- chart 明确拒绝的注入项（原文）：“it rejects flags and extraEnv for settings its objects or checks use: **the listen address, metrics file, web config file, debug dump enabled and directory, and the pod label, pod UID and DRA switches**”。⇒ `-a/--listen`、`-f/--collectors`、`-m/--configmap-data`、`--config-file`、`--web-config-file`、`--debug-dump*`、`--kubernetes-enable-pod-labels`、`--kubernetes-pod-uid-enabled`、`--dra-mode` 走 `arguments` 会被 `dcgm-exporter.rejectSettingOverrides` 拦掉；**`--fake-gpus` 不在这个名单里，可以照抄**。
- chart 把**它自己渲染的** exporter 配置放在 **`/etc/dcgm-exporter/chart/`** 下（原文：“Every chart-owned config file (the exporter config, the metrics list and the web config) is under /etc/dcgm-exporter/chart/, **which the image does not use**; TLS certificates mount at /etc/dcgm-exporter/tls.”）并把 `DCGM_EXPORTER_CONFIG_FILE` 指过去，指标清单默认 `/etc/dcgm-exporter/chart/metrics/default-counters.csv`。⇒ 官方刻意**不往 `/etc/dcgm-exporter` 根目录挂东西**，因为 `etc/README.md` 原文警告：“Mounting a volume over `/etc/dcgm-exporter` hides `config.yaml`, and the exporter then stops at startup with an error naming the file and `DCGM_EXPORTER_CONFIG_FILE`.” 你自己写 DaemonSet 时**用 `subPath` 挂单个文件**就不踩这个坑（本目录两份手写 YAML 就是这么写的，别再改成整目录）。
- `configMap.existingName` 的 `key` 必须是一份**完整**配置（原文：“Its `key` must hold a **complete** exporter configuration file; `config` is not used.”），并且“**The exporter reads this file only at startup, so restart the pods after editing it.**” ⇒ 改完要 `kubectl rollout restart`。（指标清单本身是另一回事：chart README 原文说 metrics 清单不需要 checksum、运行中的 exporter 会 reload；要保险就照样 restart。）
- 可以放心依赖的默认值（本轮逐字）：`image.repository/tag = nvcr.io/nvidia/k8s/dcgm-exporter:4.9.0`（注释原文：同一次发布还发 `<DCGM version>-<exporter version>-distroless`）、`hostPID: false`、`priorityClassName: system-node-critical`、`rollingUpdate: {maxUnavailable: 1, maxSurge: 0}`（原文 “Exactly one of maxUnavailable and maxSurge must be nonzero”）、`securityContext` 默认 `runAsUser: 0` + `capabilities.add: ["SYS_ADMIN"]  # Required for profiling metrics (DCGM_FI_PROF_*)` + `drop: ["ALL"]`、`service.port: 9400` 必须等于 `outputs.prometheus.listen`、`startupProbe: {periodSeconds: 5, failureThreshold: 60}`（原文注释解释这是给 5 分钟）、`tolerations` 默认只有 control-plane 一条、`serviceMonitor: {enabled: true, interval: 30s, scrapeTimeout: 25s, honorLabels: false}`、`kubeletPath: "/var/lib/kubelet/pod-resources"`、`observability.metrics.enabled: false`、`networkPolicy.enabled: false`。
- **`serviceMonitor.additionalLabels` 在 dcgm-exporter 这份 values 里我没看到**（gpu-operator 那边有），所以别以为两个 chart 都能用它加 `release` 标签；给 ServiceMonitor 补标签最稳的还是 `kubectl label servicemonitor`（第 11 节）或 kube-prometheus-stack 的 `serviceMonitorSelectorNilUsesHelmValues: false`。

### 2. GPU Operator 路线（本轮定案，之前全是 404）

- chart 在 `deployments/gpu-operator/`。`Chart.yaml` 全文：`version: v1.0.0-devel`、`appVersion: "main-latest"`、`kubeVersion: ">= 1.16.0-0"`，**dependencies 只有一个** `- name: node-feature-discovery`（`oci://registry.k8s.io/nfd/charts`，`condition: nfd.enabled`）⇒ **gpu-operator 不内嵌 dcgm-exporter 子 chart**，`dcgmExporter:` 那段值是被 Helm 渲染进 **ClusterPolicy CR**（`nvidia.com/v1`，`kind: ClusterPolicy`，CRD 在 `config/crd/bases/nvidia.com_clusterpolicies.yaml`，161,805 B）的。
- `values.yaml` 全文：**整份没有 `fake` key**。`dcgmExporter` 段可用 key（逐名确证）：`enabled`、`annotations`、`repository`/`image`/`version`（默认 `nvcr.io/nvidia/k8s` / `dcgm-exporter` / **`4.9.0`**）、`imagePullPolicy`/`imagePullSecrets`、**`env`**、`resources`、`hostPID`/`hostNetwork`、`hpcJobMapping.directory`、`enablePodLabels`/`enablePodUID`（默认都 `false`）、`podLabelAllowlistRegex`、`service.internalTrafficPolicy`、`serviceMonitor{enabled, interval: 15s, scrapeTimeout: 10s, honorLabels: false, additionalLabels, relabelings, metricRelabelings}`、`config{existingConfigMap, existingConfigMapKey}`。**注意：这一段没有 `args:`** ⇒ 走 Helm 只能开 env；CRD 里 `spec.dcgmExporter.args` 是存在的（描述原文 `'Optional: List of arguments'`），所以真要塞 `--fake-gpus` 得直接改 CR。
- 独立 hostengine pod 的入口（本轮逐字确证）：values 里另有一段 `dcgm:`，注释原文 “DCGM standalone mode configuration / disabled by default to use embedded nv-hostengine by exporter”，key 有 `enabled`（默认 `false`）、`repository: nvcr.io/nvidia/cloud-native`、`image: dcgm`、**`version: 4.7.0-ubuntu24.04`**、`imagePullPolicy`/`imagePullSecrets`、**`args: []`**、**`env: []`**、`resources`、`hostPort/hostNetwork`、`updateStrategy`。CRD 侧 `spec.dcgm.env`/`spec.dcgm.args` 也在（`enabled` 描述原文 “Enabled indicates if deployment of NVIDIA DCGM Hostengine as a separate pod is enabled.”）。
- 于是 operator 侧写 fake 的确切形状（key 名已证，取值是我的建议 [推断]）：

  ```yaml
  # helm values（gpu-operator）
  dcgmExporter:
    env:
      - name: DCGM_EXPORTER_USE_FAKE_GPUS
        value: "true"
  dcgm:                       # 独立 hostengine pod：NVML 注入的 env 加在这里
    enabled: true
    env:
      - name: NVML_INJECTION_MODE
        value: "True"
      - name: NVML_YAML_FILE
        value: /etc/dcgm-exporter/injection/H200.yaml
  ```

  （`NVML_INJECTION_MODE`/`NVML_YAML_FILE` 这对 env 的名字来自 DCGM 仓库；注入 YAML 本身要你自己从 `NVIDIA/DCGM/nvml-injection/`（分支是 **master**，`main` 404）拿，而且必须匹配 `DCGM_VERSION`。）
- 自定义指标走 `dcgmExporter.config.existingConfigMap` + `existingConfigMapKey`，原文：“When using existing config map, the new helm chart deployment can only be done if specifed the sameConfigMapKey as the previous deployment for config map data. **The metrics are expected to be listed under a key called `dcgm-metrics.csv`.**” ⇒ key 名固定。顺带一条有用的“官方自己也会写错”证据：它注释示例里 `DCGM_FI_PROF_PCIE_TX_BYTES` 的 help 写 “in MiB”，而 `DCGM_FI_DEV_GPU_UTIL` 的 help 写 “in %”（新名字代）⇒ **别把官方 help 文本当单位依据**，单位看本文开头的命名代表对照。
- **无驱动节点上 operator 的 pod 为什么永远 NotReady（本轮最有价值的一条）**：`assets/state-dcgm-exporter/0800_daemonset.yaml` 里 initContainer `toolkit-validation` 的原文等待条件：

  ```sh
  until [ -f /run/nvidia/validations/toolkit-ready ] && { grep -qsx live /sys/module/nvidia/initstate || [ -e /dev/dxg ]; }; do echo waiting for nvidia container stack to be setup; sleep 5; done
  ```

  同文件还逐字给出：`nodeSelector: nvidia.com/gpu.deploy.dcgm-exporter: "true"`、`securityContext: privileged: true`、env `DCGM_EXPORTER_LISTEN=":9400"` / `DCGM_EXPORTER_KUBERNETES="true"` / `DCGM_EXPORTER_COLLECTORS="/etc/dcgm-exporter/default-counters.csv"` / `NODE_NAME`←`fieldRef: spec.nodeName`、容器**没有 command/args**（⇒ 默认不带 `--fake-gpus`，只能 env）、hostPath `/var/lib/kubelet/pod-resources` + `/run/nvidia`。hostengine pod 是 `assets/state-dcgm/0400_dcgm.yml`（DaemonSet `nvidia-dcgm`、容器 `nvidia-dcgm-ctr`、port 5555、`nodeSelector: nvidia.com/gpu.deploy.dcgm: "true"`、同一个 initContainer、privileged）。⇒ **结论：走 operator 你至少要 (a) 自己给节点打 `nvidia.com/gpu.deploy.dcgm-exporter` / `nvidia.com/gpu.deploy.dcgm` 这两个 label（或让 NFD 打），(b) 干掉或伪造这个 gate（造 `/run/nvidia/validations/toolkit-ready` 并让 `/sys/module/nvidia/initstate` 读到 `live`，或建 `/dev/dxg`），否则 pod 永远起不来。** 这正是我推荐路线 3（自己的 DaemonSet、没有这些 gate）的直接理由。
- CRD 里 `migManager` 之前那批组件（`ccManager`…`migManager`）的 schema 中 `grep -i fake` **0 命中**（覆盖前 1,934 行）；之后的组件 [UNCERTAIN]。
- 这两条命令可以自己在 Ubuntu 上复现上面的判定：

  ```bash
  curl -s https://raw.githubusercontent.com/NVIDIA/gpu-operator/main/deployments/gpu-operator/values.yaml \
    | grep -n -i -B2 -A25 '^dcgmExporter:'
  curl -s https://raw.githubusercontent.com/NVIDIA/gpu-operator/main/deployments/gpu-operator/values.yaml \
    | grep -n -i fake                                   # 应为空
  curl -s https://raw.githubusercontent.com/NVIDIA/gpu-operator/main/config/crd/bases/nvidia.com_clusterpolicies.yaml \
    | grep -in fake | head                              # 前 1,934 行内无命中
  ```


### 3. device plugin / “让 `nvidia.com/gpu` 可调度”：定案

- `k8s-device-plugin` 的 `cmd/nvidia-device-plugin/plugin-manager.go` 全文：发现策略只有 `nvml` / `tegra`（`auto` 解析成前两者），原文 “Using device discovery strategy: %s”、“Unsupported platform detected; defaulting to nvml”、以及没设备时的 **“No devices found. Waiting indefinitely.”** ⇒ **没有任何 fake/mock 策略**；CDI vendor 逐字 `k8s.device-plugin.nvidia.com`。逐字确证到的 flag 只有 `--mig-strategy`、`--fail-on-init-error`、`--driver-root`、`--dev-root`、`--pass-device-specs`（`--kubelet-socket` 之类我没确证到，别照抄）。operator 的 `spec.devicePlugin` 有 `args`/`env`（字段名已证），但 plugin 没有 NVML 就只能挂着 ⇒ **operator 不会自己变出可调度 GPU**。
- 自己写 mock plugin 的契约（kubelet `deviceplugin/v1beta1/constants.go` 全文逐字）：`DevicePluginPath = "/var/lib/kubelet/device-plugins/"`、`KubeletSocket = DevicePluginPath + "kubelet.sock"`、`Healthy = "Healthy"`、`Version = "v1beta1"`、`KubeletPreStartContainerRPCTimeoutInSecs = 30` ⇒ 在该目录放 unix socket + 注册 + `ListAndWatch` 报 Healthy 就能让节点出现可分配资源（gRPC 方法名 `ListAndWatch`/`Allocate` 来自 API proto，本轮没逐字引）。
- operator 还有 **DRA** 路线（本轮新看到）：`gpuCluster.draDriver.enabled: false`（默认关）+ `computeDomains` 注释里的 `mn-nvlink-domain://<CLUSTER_NAME>/gpu-sample # MNNVL (multi-node NVLink) GPU resource claim template`，CRD 里也有 `driver name (e.g. gpu.nvidia.com)` 的说明；exporter 侧对应常量逐字 `DRAGPUDriverName = "gpu.nvidia.com"`。
- 更土的一条：`kubectl patch node <n> --subresource=status -p '{"status":{"allocatable":{"nvidia.com/gpu":"8"}}}'` 能让**调度器**以为有卡，但 kubelet 不会真的分配设备（后半句是 [推断]，我没找到逐字依据）。

### 4. 命名与 label：4.8.x 和 4.9.0 一起钉死了

- 4.9.0 渲染器的**内建 label 集合**（`internal/pkg/metriclabels/labels.go` 全文，`func IsBuiltIn(group dcgm.Field_Entity_Group, name, uuidLabel string) bool`）：FE_GPU = `GPU_CI_ID, GPU_I_ID, GPU_I_PROFILE, device, gpu, hostname, modelName, pci_bus_id`；FE_SWITCH = `hostname, nvswitch`；FE_LINK = `GPU_I_ID, GPU_I_PROFILE, device, gpu, gpu_uuid, hostname, model_name, nvlink, nvswitch, pci_bus_id`；FE_CPU = `cpu, cpu_serial, hostname`；FE_CPU_CORE = `cpu, cpucore, hostname`。⇒ **主机 label 是小写 `hostname`**（3.x 那代是 `Hostname`），`model_name`（FE_LINK）与 `modelName`（FE_GPU）大小写不同，别写错；`Hostname`/`PodName`/`NamespaceName`/`ContainerName` 在两代都不是渲染器 label。
- `internal/pkg/transformation/const.go` 全文，并且**与 4.8.x（commit `6fd7812…`）逐名比对**：两代都有 `pod` / `namespace` / `container` / `pod_uid` / `vgpu` / `hpc_job` 与旧名 `pod_name` / `pod_namespace` / `container_name`（4.9 只多了 `pod_label_` 前缀和一组新指标名常量）⇒ **`-o/--use-old-namespace` 两代都只是换这三个 label 名，跟指标名无关**；面板用 `pod`/`namespace`/`container` 在两代都对。
- 决定旧名 CSV 能否起跑的原文（同一文件注释）：“**Deprecated names stay supported for custom collector files.** / GPU utilization: the deprecated field reports a percent, the current field a ratio. / Framebuffer used: the deprecated field reports MiB, the current field bytes.”，并成对给出常量 `metricGPUUtil="DCGM_FI_DEV_GPU_UTIL"` ↔ `metricGPUUtilRatio="DCGM_FI_DEV_GPU_UTIL_RATIO"`、`metricFBUsed="DCGM_FI_DEV_FB_USED"` ↔ `metricFBUsedBytes="DCGM_FI_DEV_FB_USED_BYTES"` ⇒ 旧名仍可解析，**但单位会变**（这也是本目录两份 CSV 分别按代写、不混单位的原因）。
- **`etc/1.x-compatibility-metrics.csv` 全文到手**（3,746 B）⇒ 可以直接当 **1.x → 现名/field ID 对照表**（活跃行逐字含 `dcgm_gpu_utilization` "GPU utilization (in %)."、`dcgm_fb_used`、`dcgm_nvlink_bandwidth_total` counter "Total number of NVLink bandwidth counters for all lanes"、`dcgm_total_energy_consumption` "... (in mJ)."、`dcgm_pcie_replay_counter` …），而且**每个 name↔ID 都与 go-dcgm `pkg/dcgm/legacy_fields.csv` 对得上**（该文件全文 43 行，其中只有两行是 `DCGM_FI_*`：`DCGM_FI_DEV_GPU_UTIL,203`、`DCGM_FI_DEV_GPU_UTIL_RATIO_V2,1613`）。文件头原文仍是 “Deprecated: this file will be removed in a later release. Use default-counters.csv and update dashboards and alerts to its metric names.”
- 新增的 field ID 逐字来源：`pkg/cmd/testdata/explain-overrides-verbose.txt` 里有 `DCGM_FI_DEV_SM_CLOCK_HERTZ`→100、`DCGM_FI_DEV_BOARD_POWER_WATTS`→155、`DCGM_FI_DEV_BOARD_POWER_LIMIT_ENFORCED_WATTS`→164、`DCGM_FI_DEV_XID_ERROR`→230、`DCGM_EXP_XID_ERRORS_COUNT` window 10m ⇒ 想手工验某字段有没有值就用 `dcgmi dmon -e <id>`（官方 e2e 的记录格式原文就写作 `dcgmi dmon -e 230, field 230, 3 samples, 24 GPU sample lines`）。
- 一条硬约束：测试夹具注释原文说 **DCGM 一次最多 watch 127 个 field** ⇒ 别把两份 CSV 的行全打开（尤其 ECC / throttle 那批）指望一个 exporter 全收，宁可拆两份清单。

### 5. NVSwitch / NVLink：本轮定的是“边界”，字段名仍然是空的

- e2e 能力名逐字（`internal/e2e/capability/nvswitch.go` 全文）：`nvswitch`、`nvswitch_local_telemetry`、`nvswitch_nscq`（条件 `!fabric.nvlink5`）、`nvswitch_nvsdm`（条件 `fabric.nvlink5`）；检测依据原文 “**nvidia-smi topology and fabric inventory**”（**不是** DCGM 遥测）；还有原文 “local NVSDM switch telemetry is not published for ARM/SBSA compute nodes”。⇒ 想要 NVSwitch 曲线得有真 NVSwitch / GB200 级 fabric + 对应 NVSDM/NSCQ 契约，exporter 侧没有 NVLink 硬编码白名单（你之前的判断成立）。
- switch 发现逻辑逐字（`tests/cmd/e2e-dcgm-probe/switch_discovery.go` 全文）：先 `dcgm.GetEntityGroupEntities(dcgm.FE_SWITCH)`，失败则回退 `dcgm.GetNvLinkLinkStatus()` + `dcgmprovider.SwitchIDsFromLinks(links)`，告警原文 “warning: DCGM rejected the NVSwitch list request with an API version mismatch; found NVSwitches from NVLink link status instead”。
- **为什么搜不到字段名录**：`etc/` 只有 6 个文件、没有任何 switch/NVSwitch 专用 CSV（`dcp-metrics-included.csv` 与 `default-counters.csv` 是**同一个 blob**、逐字节相同，sha `df564f85…`）；`internal/pkg/signalcatalog/` 只有 5 个文件且**没有 `testdata/`**（没有 golden 名录可 grep）；`nvml-injection/` 只有 `H200*.yaml`。⇒ 在我读到的全部文件范围内**没有任何字面量 `DCGM_FI_*NVSWITCH*` 字段名**（这是覆盖范围内的可靠负面结论，不是猜测）。可确证的 NVSwitch 侧只有 label `hostname` + `nvswitch`；NVLink 侧是 `nvlink`（值 `strconv.Itoa(link.Link)`）且必须配 `gpu_uuid`。
- 终局 grep（Ubuntu 上一条定案；我这侧 `const_fields.go` 269 KB 超时、`dcgm_fields.h` 被截断）：

  ```bash
  git clone --depth 1 https://github.com/NVIDIA/DCGM
  grep -n -E 'NVSWITCH|nvswitch' DCGM/pkg/dcgm/dcgm_fields.h | head -40
  git clone --depth 1 https://github.com/NVIDIA/go-dcgm
  grep -n 'DCGM_FI_DEV_[A-Z0-9_]*' go-dcgm/pkg/dcgm/const_fields.go | grep -i -E 'nvlink|nvswitch|row_remap|pcie|xid|replay'
  ```

### 6. exporter 自有 counter（`DCGM_EXP_*`）的 label / 取值（本轮定案）

- 逐字字面量：`DCGM_EXP_XID_ERRORS_COUNT`、`DCGM_EXP_CLOCK_EVENTS_COUNT`（`appconfig/const.go`）、`DCGM_EXP_GPU_HEALTH_STATUS`（collector 测试）、`DCGM_EXP_SYSTEM_HEALTH_STATUS`（`system_health_collector.go`）；`DCGM_EXP_P2P_STATUS` 的字面量仍只以 `counters.DCGMExpP2PStatus` 形式见到 ⇒ 那条保持 [UNCERTAIN]。
- label 常量逐字（`internal/pkg/collector/const.go`）：`window_size_in_ms`、`clock_event`、`xid`、`health_watch`、`health_error_code`、`health_error_severity`、`health_error_category`、`peer_gpu`、`link_status`；`link_status` 的取值串逐字 `OK` / `ChipsetNotSupported` / `GPUNotSupported` / `TopologyNotSupported` / `DisabledByRegKey` / `NotSupported` / `Unknown`。
- GPU health：watch 列表逐字 `PCIE, NVLINK, PMU, MCU, SM, MEM, INFOROM, THERMAL, POWER, DRIVER, ALL`；healthy 行取值逐字 `"0"` + `DCGM_FR_OK` + `NONE`（DRIVER 那行另有 `"20"`），兜底格式 `"DCGM_FR_UNKNOWN(%d)"`；label 只有那 4 个 key。
- System health 的 watch 逐字 `DCGM_HEALTH_WATCH_IMEX | DCGM_HEALTH_WATCH_DRIVER`，并且有原文错误 `the DCGM hostengine does not support the IMEX health watch` ⇒ **不支持 IMEX 的 hostengine 上这条指标可能整条不出现**：用它做告警要容忍“序列缺失”而不是“值等于 0”。
- `DCGM_EXP_PCIE_REPLAY_TOTAL` 那个矛盾的机制解释：钉随包指标名的测试对 `DCGM_EXP_` 前缀是 `continue` 跳过，而 ExporterCounter 枚举只有 **9001–9012 且没有 PCIe 条目** ⇒ 任何 `DCGM_EXP_*` 都不可能是 go-dcgm 的真 field id，这个写法只能出现在文档/注释里（复现 `grep -rn 'DCGM_EXP_PCIE_REPLAY_TOTAL' dcgm-exporter`）。
- P2P：走 `dcgm.GetNvLinkP2PStatus()`，label `peer_gpu` + `link_status`（`p2pStatusToString(...)`），UUID label 逐字 `uuid := "UUID"` / 开 `--use-old-namespace` 时 `"uuid"`；fake 时喂的就是上文那对合成 `{0,1},{1,0}`。

### 7. 本轮的抓取边界（省你时间，别重复踩）

- 小于约 5–6 KB 的文件能整取；6–40 KB 只给 head+tail（中段丢）；大于 100 KB 会落成可 grep 的本地 spill，但 **spill 也硬截在约 100 KB**（161 KB 的 CRD 只能拿到前 1,934 行）；269 KB 直接超时。GitHub blob 网页与 `?plain=1` 全线失败；目录枚举与 404 判定用 `api.github.com/repos/<org>/<repo>/contents/<path>?ref=<ref>` 最稳（带 `size`+`sha`）；本轮 `web_search` 端点返回 HTTP 402，所以二手信息只能靠 raw 文件，这也是部分 [UNCERTAIN] 迟迟收不拢的直接原因。
- 已确证 404、别再试的路径：`gpu-operator/docs/gpu-operator`、`gpu-operator/main/values.yaml`（仓库根）、`internal/pkg/signalcatalog/testdata`、`tests/host/testdata/nvml-injection`、`api/nvidia/com/v1`、`api/nvidia/common/v1alpha1`（真路径是 `api/nvidia/v1/clusterpolicy_types.go`）、`docs/official-dashboard-migration.md`。

---

## 第三轮逐字补充（GPU Operator：一份可直接 apply 的 ClusterPolicy + 怎么绕开 initContainer 门槛）

对应新文件 [gpu-operator-clusterpolicy.yaml](gpu-operator-clusterpolicy.yaml)（5 个对象：Namespace → seed ConfigMap → preflight DaemonSet → 计数表 ConfigMap → ClusterPolicy），校验脚本 [_check_cp.py](_check_cp.py)（68 项断言：CR 顶层字段名必须是 CRD 里核实过的、env-only 开关必须恰好一条、CSV 每一行都要能在 [newnames-counters.csv](newnames-counters.csv) 里找到 ACTIVE 出处、preflight 必须和 asset 的 initContainer 逐字同视角、注释里必须保留 逐字/[推断]/[UNCERTAIN] 三档标注……当前 `RESULT: ALL OK`）。

### 1. CR 本体的定案依据（本轮新抓全的原文）

- `apiVersion: nvidia.com/v1` / `kind: ClusterPolicy` / `metadata.name: cluster-policy` 是**逐字抄** `deployments/gpu-operator/templates/clusterpolicy.yaml`（模板里没有 namespace）。是集群级还是命名级**现查**：`kubectl get crd clusterpolicies.nvidia.com -o jsonpath='{.spec.scope}'`。
- 顶层字段名只有这 26 个是逐字核实过的（`api/nvidia/v1/clusterpolicy_types.go` 第 47–105 行，ClusterPolicySpec 全文）：`operator daemonsets driver toolkit devicePlugin dcgmExporter dcgm nodeStatusExporter gfd mig migManager psp psa validator gds gdrcopy sandboxWorkloads vfioManager sandboxDevicePlugin vgpuManager vgpuDeviceManager cdi kataManager ccManager hostPaths kataSandboxDevicePlugin`。写错的名字会被 CRD **静默剪掉**（不报错、也不生效），所以 YAML 里只用这些。
- 其中 `operator/daemonsets/driver/toolkit/devicePlugin/dcgmExporter/dcgm/nodeStatusExporter/gfd` 在 Go 里没有 `,omitempty` ⇒ 通常是 CRD required [推断]，所以文件里**九个都写出形状**（`operator: {}` 也行），不赌默认值。`kataManager` 的注释是逐字 `// Deprecated: This field is no longer honored by the GPU Operator.` ⇒ 不碰。
- 本轮 `deployments/gpu-operator/values.yaml`（21 KB）**整取成功**，所以默认值都是逐字的：`dcgmExporter {repository: nvcr.io/nvidia/k8s, image: dcgm-exporter, version: 4.9.0, imagePullPolicy: IfNotPresent}`、`dcgm {repository: nvcr.io/nvidia/cloud-native, image: dcgm, version: 4.7.0-ubuntu24.04, enabled: false  # disabled by default to use embedded nv-hostengine by exporter}`、`serviceMonitor {enabled: true, interval: 15s, scrapeTimeout: 10s, honorLabels: false, additionalLabels: {}}`、默认 **true 因而被我们逐个关掉**的：`gfd`、`migManager`、`vgpuDeviceManager`、`vfioManager`、`ccManager`（`psa`、`nodeStatusExporter`、`sandboxWorkloads` 本来就 false）。
- 两条 CRD 校验细节也逐字进了注释：image 字段带 `+kubebuilder:validation:Pattern=[a-zA-Z0-9\-]+`（名字不能有点/下划线）；`OperatorSpec.RuntimeClass` 带 `+kubebuilder:default=nvidia`（**没法置空**，躲不掉，见下面方案 D）。
- 逐字旁证（同一个 values 文件的注释）：“It is an invalid configuration for both CRs to exist.” ⇒ ClusterPolicy（本文件）与 DRA 那条 GPUCluster 二选一；values 默认 `clusterPolicy.deployCR: true` / `gpuCluster.deployCR: false`。

### 2. env-only 的 fake 开关为什么只能这么写

- CRD 的 `DCGMExporterSpec` **同时**有 `args` 和 `env`（逐字），但 operator chart 的 values 里 `dcgmExporter` 段**只有 `env`、没有 `args`**（`args` 只出现在 validator/operator/driver/toolkit/devicePlugin 等段）⇒ 走 Helm 的人没有命令行通道，只有 env；直接 apply CR 就有两条通道。本文件默认用 env：
  ```yaml
  dcgmExporter:
    env:
      - name: DCGM_EXPORTER_USE_FAKE_GPUS
        value: "true"
  ```
  （`args: ["--fake-gpus"]` 作为注释备选；`-o` 只改 label 不改指标名。）
- 老账没变：`--fake-gpus` / `DCGM_EXPORTER_USE_FAKE_GPUS` 在 4.9.0 里**只被 P2P 状态采集器读**，注入的是 `NvLinkP2PStatus`（两条 GPU 的 `Link_State`）+ synthetic UUID；温度/功耗/利用率/NVLink 流量不会因此凭空出现。想在无 GPU 节点上“凭空造设备”只有 NVML 注入（需要 development build + root），落点在 `spec.dcgm`（见下）。
- 计数表：`dcgmExporter.config.name` 的字段与要求逐字（“ConfigMap name with file **`dcgm-metrics.csv`** …”，而且 [values 原文](dcgm-exporter-fake-values.yaml) 说这个 ConfigMap 必须和 release 同 ns）。**默认不开启**：asset 的主容器 env 里写死了 `DCGM_EXPORTER_COLLECTORS=/etc/dcgm-exporter/default-counters.csv`（逐字），而 4.9.0 镜像烤了 `config.yaml` + `DCGM_EXPORTER_CONFIG_FILE`，官方 `etc/README.md` 原文警告“把卷挂到 `/etc/dcgm-exporter` 上会把 `config.yaml` 遮住，exporter 启动即报错”。operator 到底怎么挂你给的 ConfigMap（整目录？单 key？会不会顺手改 env？）在 main 上读不到渲染代码 ⇒ **[UNCERTAIN]**，YAML 里给了打开后立刻要跑的两条验证命令 + 回退动作。

### 3. 无 GPU 节点上的两个硬门槛（本轮最有用的逐字发现）

1. **每个 operand DaemonSet 的 initContainer**（`assets/state-dcgm-exporter/0800_daemonset.yaml`、`assets/state-dcgm/0400_dcgm.yml` 全文都读到了，两处**逐字相同**）：
   ```sh
   until [ -f /run/nvidia/validations/toolkit-ready ] && { grep -qsx live /sys/module/nvidia/initstate || [ -e /dev/dxg ]; }; do echo waiting for nvidia container stack to be setup; sleep 5; done
   ```
   它 `privileged: true`，**只挂 `/run/nvidia`**（`mountPropagation: HostToContainer`）⇒ `grep` 和 `test -e` 是在**这个容器自己的视角**里判断的（主容器同样没有 `/sys`、`/dev` 的挂载）。好消息：判据只是“文件在不在”，`test -e` 连普通文件都认 ⇒ 宿主机造假文件就有戏（两支是 `||`，`/sys/module/nvidia/initstate` 那支在无驱动节点必然不成立，靠 `/dev/dxg` 这支）。
2. **nodeSelector 写死在 asset 里**，逐字：`nvidia.com/gpu.deploy.dcgm-exporter: "true"`、`nvidia.com/gpu.deploy.dcgm: "true"`。`DCGMExporterSpec` 里**没有** nodeSelector 字段（1000–1118 行全文读过，只有 pod annotations/labels/resources/env/args/config/serviceMonitor/…）⇒ 只能靠给节点打 label。operator 自己会不会打、会不会把手工加的擦掉 = **[UNCERTAIN]**（`internal/consts/consts.go` 全文只有 `nvidia.com/gpu.present`、`nvidia.com/gpu-operator.state`、`nvidia.com/last-applied-hash` 这类常量，没有 `deploy.*`），所以 YAML 里放了 label 看门狗循环。
- 另一条同源风险：asset 的 `nvidia-dcgm-ctr`（独立 hostengine）**没有任何 volumeMounts**，`DCGMSpec` 也没有 volume 字段 ⇒ `NVML_YAML_FILE` 指的那个 YAML 只能**烘进你自己的镜像**里 [推断]；而且 asset 里**没有** hostengine endpoint 的环境变量，`spec.dcgm.enabled: true` 之后 exporter 怎么连过去 = [UNCERTAIN]（给了一条 grep 现查）。

### 4. 绕开门槛的五条路（YAML 注释里有完整做法与验证命令）

| 方案 | 做法 | 代价 / 风险 |
| --- | --- | --- |
| **A（默认）** | 本文件的 preflight DaemonSet 往宿主机写 `/run/nvidia/validations/toolkit-ready`、`/dev/dxg`（`mknod` 失败退回 `touch`），并把 seed 复制一份 | 它的 securityContext/挂载和 asset 的 initContainer **逐字一致**，所以它自己打印的 `GATE PASS/FAIL`、`DXG PASS/FAIL` 就是 initContainer 会不会退出的答案。`DXG FAIL` ⇒ 特权容器的 `/dev` 是自己的 tmpfs，这条路不通，改用 B/C |
| **B** | `spec.operator.initContainer` 换成“永远 exit 0”的镜像（3 行 Dockerfile：`FROM busybox` + 覆盖 `/bin/sh` 为 `exit 0`） | `InitContainerSpec` 整块注释是逐字 `// Deprecated:` ⇒ 主分支还认不认 **[UNCERTAIN]**，apply 后必须 `kubectl get ds … \| grep -A12 initContainers` 验；image 名受 `Pattern=[a-zA-Z0-9\-]+` 限制 |
| **C** | `kubectl patch ds nvidia-dcgm-exporter --type=json -p='[{"op":"remove","path":"/spec/template/spec/initContainers"}]'`（dcgm 同理） | operator 按 `nvidia.com/last-applied-hash` 强推 asset（常量+注释逐字）⇒ 手工 patch 很可能被回写 [推断]；被回写就挂 cron 或回 A/B |
| **D** | RuntimeClass：`kind: RuntimeClass / metadata.name: nvidia / handler: runc`（把名字留给 operator，handler 指回 containerd 本来就有的 runtime） | 只有在 pod Pending 且事件报 RuntimeClass 时才需要；`spec.operator.runtimeClass` 的默认值是 `nvidia`（逐字）且不能置空 [推断] |
| **E** | 完全不用 operator 跑这部分：apply [dcgm-exporter-fake-daemonset.yaml](dcgm-exporter-fake-daemonset.yaml) 或独立 chart + [dcgm-exporter-fake-values.yaml](dcgm-exporter-fake-values.yaml) | 指标形态完全一样（同一颗开关、同一个镜像），只是没有 operator 帮你建 Service/ServiceMonitor，也没有独立 dcgm pod |

### 5. 这份 CR 里还留着的 [UNCERTAIN]（宁可空着也别猜）

ClusterPolicy 的 scope；手工 label 会不会被擦；`spec.validator` 在 main 上**没有 `enabled` 字段**（`ValidatorSpec` 只有 plugin/toolkit/driver/cuda/vfioPCI/vgpuManager/vgpuDevices 这些子块 + repository/image/version/imagePull*/resources/args/env/hostNetwork）⇒ 千万别写 `spec.validator.enabled`（会被静默剪掉）；顺带发现 chart 模板引用了 main 的 `OperatorSpec` 里并不存在的 `operator.defaultGPUMode` ⇒ **chart 与 CRD 有 drift**，装哪个版本就看哪个版本的 CRD；`InitContainerSpec` 是否还生效；发行版 dcgm 镜像里有没有 `libnvml_injection.so`；NVML 注入 YAML 的字段结构（本文件的 seed 只给注释骨架）；operator 怎么挂载自定义 counters ConfigMap；operator 是否给 operand pod 写 `runtimeClassName`。本轮新增的抓取失败：`raw.githubusercontent.com` 两次 `TypeError: fetch failed`（重试即通），values 改用 `cdn.jsdelivr.net/gh/...` 一次成功。

### 6. 顺手修的 README 结构缺陷（这就是 `_check_readme.py` 的由来）

- 新脚本 [_check_readme.py](_check_readme.py)（8 项）管 README 自己：围栏必须闭合、开启的围栏要带语言标签、每张表格每行列数必须和表头一致、本地链接指向的文件必须真存在。
- **它第一次跑就抓到一件真事故**：第 11 节那张「项目 / 核实结果」表是 **2 列**，但后加的 6 行各自多写了一列“出处”（`hack/task/test-e2e-mocks.sh`、diffstat 之类）。GitHub 风格的表格**超出表头的单元格会被丢掉** ⇒ 那 6 行的依据在渲染出来的页面上**从来没有出现过**，只在 raw 文本里。已把这 6 行的第三列折回第二列（写成“；**出处**：…”），执行脚本 [_fold_table_cells.py](_fold_table_cells.py) 留着：每条替换都断言“原文里必须恰好出现 1 次”，不敢批量盲改。
- 第二处小缺陷：两处 shell 代码围栏没写语言标签（第 11 节的 `until` 原文、以及本节引用同一条命令的地方），已补 ` ```sh `。
- 校验脚本本身也被修了两处：`_check_dash.py` 原先把 dashboard 自己的 `"uid": "gpu-sim-dcgm"` 误判成“硬编码 datasource uid”（那是导入用的稳定 id，不是数据源引用），现在只看 panel 的 `datasource` 对象，并额外要求 dashboard uid 落在 `[a-zA-Z0-9-]+`；`_check_yaml.py` 与 `_check_dash.py` 现在都会打 `checks run: N, failing: M` + `RESULT: ...`，所以第 0 节那条 sweep 只要筛 `RESULT` 就能一把看全绿。
- 本机当前状态（9 个脚本全绿）：`_check_yaml` 29 项 / `_check_fakedm` / `_check_exp` / `_check_values` / `_check_cp` 68 项 / `_check_readme` 8 项 / `_csv_check` / `_alias_check` / `_check_dash` 8 项，都是 `RESULT: ALL OK`。

### 7. 上手顺序（就三条命令，其余在 YAML 注释里）

1. `kubectl apply -f gpu-operator-clusterpolicy.yaml`，然后 `kubectl -n gpu-operator logs ds/gpu-sim-operator-preflight --tail=30` 看 `GATE/DXG` 那几行是 PASS 还是 FAIL。
2. `kubectl label node <node> nvidia.com/gpu.deploy.dcgm-exporter=true nvidia.com/gpu.deploy.dcgm=true --overwrite`（两颗都是 asset 里写死的 label）。
3. `kubectl -n gpu-operator logs ds/nvidia-dcgm-exporter --tail=40` + `… exec -c nvidia-dcgm-exporter ds/nvidia-dcgm-exporter -- sh -c 'wget -qO- 127.0.0.1:9400/metrics | grep -iE "p2p|nvlink|synthetic"'`：看到 fake 注入的 P2P/NVLink 状态行 + synthetic uuid 就算成；看不到就先确认那颗 env 真进了 pod（`kubectl get ds nvidia-dcgm-exporter -o yaml | grep -A4 DCGM_EXPORTER_USE_FAKE_GPUS`）。
