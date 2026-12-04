# MiLAi R3 真实实验接入笔记（2026-12-04，本轮提交前的只读快照）

本笔记描述新自进化任务实现前的远端基点；新增任务代码与验证见同目录自进化规划和VALIDATION文档。

## 1. 已核验远端事实

- 仓库：`minguselandy/MiLAi`。
- 当前完整分支清单 147 个；逐个 `(branch, SHA)` 与 2026-12-02 保存的完整快照完全一致。无新增、无删除、无变化。这比只检查分支名字更强。
- 最新实验分支仍是 `feat/memory-control-v13-r3-20261201`，HEAD `91993f5b725903a42ef9bf2281bd337275ae1901`，提交时间 2026-12-01 16:16:32 UTC，即北京时间 2026-12-02 00:16:32。
- 最新实现提交 `1f83c0142c41068b7641498f0b164c70a487900a`；HEAD 是报告校正。
- Git 树完整未截断；没有当前记忆控制 R4 实现（树中的其他历史 r4 命名不是此次 R4）。
- HEAD 的 Actions run 数为 0，check-runs 数为 0。最近全仓 Actions 是 R1 的 2026-12-01 工作流，不是 GPU 训练作业。
- 这只能证明远端发布状态，不能证明训练服务器上没有未推送作业。启动前仍须在真实服务器检查活跃进程和输出目录所有者。
- 主报告：[R3 RESULTS](https://github.com/minguselandy/MiLAi/blob/91993f5b725903a42ef9bf2281bd337275ae1901/MiLAi-Lab/docs/MILAI_MEMORY_CONTROL_V13_R3_RESULTS.md)。
- 最新快照保存在同目录 `github_snapshot_20261204.json`。

## 2. 当前结果和接入时必须保留的基线

R3 的 B0 / B1 / M 宏质量分别为 24.55 / 16.62 / 14.57。M 相对 B1 的 -2.05 点全部出现在相同 Reader wire 的独立回答差异里：38/48 单元 wire 完全相同，其中 2 个评分不同；10/48 wire 改变而评分均相同。应先改进方差处理和合格起点，不能把该差异直接解释为参数优化造成真实退步。

R3 预热 5,673 状态、356 更新；后续只有 2+4 次被接受优化更新。训练已发生但强度很低。新实验至少同时保留：冻结强基线 PQ-A、当前预热 S0、原直接优化目标 D、新策略投影 M。若仅使用原 S0 启动，必须标注未解决 teacher→student 转移损失，不能宣称实施完整 R4。

## 3. 真实服务器已有入口（原样命令，仅用于已有 R3 恢复）

工作目录为该分支的 `MiLAi-Lab`。已发布复现命令是：

```bash
export PYTHONPATH=src:tools HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=3 MKL_NUM_THREADS=3 CUDA_VISIBLE_DEVICES=2
runner=/data/milai-experiments/20261116-small-memory-control/verification-env-v1/bin/python
"$runner" tools/run_memory_control_v13_r3.py audit
```

CLI 位置 `tools/run_memory_control_v13_r3.py`：

```text
stage: audit | warm-labels | qr-support | warm-fit | course | replay |
       score-course | first-source | pilot | verify-resume | report
--root /cra/milai-experiments/v13-qrag
--dataset /cra/milai-datasets/memory_control_v1_2
--device cuda
--source musique_full|qasper|personamem_v2
--natural-only
--qr-updates INT (default 1)
--qr-batch INT (default 3)
--save-qr
```

**新自进化实验不要直接调用旧 `pilot`。** 它固定两轮，加载/保存 `root/r3/pi0→pi1→pi2`，命中旧产物会恢复旧运行；它不是可配置新实验接口。`verify-resume` 也只验证既有 120 根记录/144 DEV 记录的特定旧运行。`report` 会重写旧 R3 报告，不应作为新方法报告入口。

## 4. 最小复用 API

### 4.1 数据、模型与 Host

```python
from pathlib import Path
from milai_lab.datasets.memory_control_store import connect
from milai_lab.methods.memory_control_dataset import MemoryControlDataset
from milai_lab.methods.memory_token_policy import FrozenPairs
from milai_lab.runners.control_r3_host import hybrid_index
from milai_lab.runners.control_r3_fit import load_head, save_head, load_view, weights
from milai_lab.runners.control_r3_rollouts import MeasuredHost, Actor, ENVIRONMENT, stream_seed

project = Path('/cra/milai-experiments/v13-qrag')
ds = MemoryControlDataset(Path('/cra/milai-datasets/memory_control_v1_2'))
db = connect(ds.path)
enc = FrozenPairs(project / 'models/gte-multilingual-reranker-base', 'cuda')
hybrid = hybrid_index(project, ds)
s0 = load_head(project / 'r3/pi0', enc).eval().requires_grad_(False)
host = MeasuredHost(project, ds, db, hybrid, enc,
                    limit=7500, study='self-evolve-20261204')
```

这里输出独立为 `project/r3/self-evolve-20261204/`。`MeasuredHost` 自带这个输出目录下唯一 `IndependentReceipts`，不要每个候选建立独立限额然后把总额漏算。整个新 runner 应再加一个锁和累计跨重启预算；已有 Meter 不提供多进程原子共享上限。

依赖资产：

- `project/models/gte-multilingual-reranker-base`：原始 GTE 编码器，约 306M 冻结参数。
- `project/models/gte-multilingual-base`：检索模型。
- `project/r2/retrieval-focus/public-index`：当前混合检索索引。
- `project/r3/pi0/{policy.pt,contract.json}`：4M 可训练集合注意力预热模型。
- `project/weights/round-models/a11-f11-PQ-A-6000/checkpoint`：强 PQ-A 基线。
- 数据库中的 `reader_config` 决定实际 Reader 设置和项目 HTTP 预算。不要另造未授权 Reader 端点。

`FrozenPairs.identity` 包含路径、尺寸、mtime、TEXTVIEW、CLS 汇聚；`load_head` 要求与 checkpoint 合同完全相同。它会写 `identity.json` 元数据，但不会修改 `policy.pt`。仅移动同名模型目录就可能触发身份不匹配，不应绕过。

### 4.2 Host 与 rollout

`host.root(tid, role)`：role 为 `train`/`dev`，返回 `HostRoot`；TRAIN 要求 `clean_role='train'`。Train 检索缓存于 `project/r3/training-retrieval`。缓存最多 6 个 root。DEV 用 `host.material_limit` 控制 1024/2048；TRAIN 的 cached_train 当前固定2048，不要声称已训练多预算。

`root.fork(prefix=('search',)) -> (session, menu)`：在真实 Host 中重放合法非终止 prefix，保证仍留至少一次操作。每次独立 fork，不手造隐藏状态。

`host.jobs(root, prefix, action_id, reference, key, action_seed, teacher=None) -> list[TerminalJob]`：

- `action_id=None` 表示正常策略执行；非空表示指定第一步干预。
- `reference` 是 MemoryTokenPolicy；内部用 Actor 的全合法菜单 categorical。
- 若 `teacher` 非空则使用其 choose 方法，如 PretrainedPolicy。
- MuSiQue 自动加入 companion，主成员指定 prefix/action，companion 独立从 search 起步。
- 返回终端作业包含真实状态、Reader wire 和完整 transition 捕获。

`host.measure(jobs, repeat_from=None) -> dict`：

```json
{"missingness":"complete", "quality":0.0, "input":1234.0,
 "utility":-0.0301,
 "members":[{"receipt":"...","response":"...","status":"...",
 "physical":1,"task":123,"trace":[],"wire_receipt":"...",
 "grade":{},"input":1234,"output":25,"costs":{}}]}
```

- 完整条件是所有成员 grade、response ID、实际 input 均存在；否则 `missingness='unresolved', utility=None`，不把 missing 当 0 标签。
- MuSiQue 先以原生 `musique_pair` 非线性组合成员评分；input 为两成员均值。
- 效用固定 `native_quality - 0.05 * actual_input / 2048`。
- 每个 episode 清空 encoder cache；新增 counter 记入 costs，不能把复用回答对应零HTTP时间当部署提速。
- 返回明确 transport error 可最多一次新 receipt 重试，实际请求会计费；unknown inflight 不盲目重试。

`host.sample_root(reg, reference, checkpoint, round_id, repeat=False) -> row`：

```python
reg = dict(id='0-0', task=task_id, source='qasper', group=native_group,
           prefix=['search'], origin='natural_cold', seed=seed)
row = host.sample_root(reg, s0, 's0', 1)
```

返回 row 含 root_id、round、source、group、role、task、prefix、origin、continuation、environment、view、online、legal_mask、anchor、logp、proposal、draws、multiplicity、action_seed、outcomes。

- 当前方案是 mandatory 空参 HANDOFF 锚 + 4 次有放回非锚混合抽样；不同动作最多5个；重复 multiplicity 保留。
- 同一动作使用一条冻结 continuation，`repeat=True` 使用同 wire 新 Reader 回答。
- **它不是完整 R4 的强制 argmax + 3/4 抽样，也不是 Reader 等价 wire pooling**。新算法若保留这个接口，是 R3-compatible local projection 的受控实验，命名需明确。
- 路径固定 `host.out/roots/r{round}-{reg.id}[ -independent].json.gz`；使用与旧运行不同的 `study` 和每轮/候选唯一 root ID。恢复时校验 continuation/environment/task/prefix/source/group/seed。
- 没有保存当前 root 完成标记时，已完成各 action receipt 仍可被 `prepare` 精确恢复；不要换 key 后重新消耗。

### 4.3 receipts 的底层接口与恢复

来自 `control_policy_iteration.py`：

```python
@dataclass
class TerminalJob:
    task: sqlite3.Row
    session: CorpusExecution
    policy: MemoryPolicy
    seed: int
    key: str
    first: MemoryAction | None = None
    setup: dict | None = None
    capture_transitions: bool = False

class Receipts:
    def __init__(self, directory, dataset, db, reuse_dirs=(), *, credited_dir=None): ...
    def path(self, key): ...
    def prepare(self, job): ...  # (record, pending)
    def measure_batch(self, jobs, prepared=None): ...
    def quote(self, jobs, prepared): ...
```

`IndependentReceipts` 仅覆盖 `match(...)=None`，保证新 key 独立实测。
恢复扫描 `*.json.gz` 并累计 `feedback_exposure`；扫描 `.inflight` 为 `reader_interrupted`，已计费记录按真实delta、未确定记录保守计1。此前已付响应不重复请求。`capture_transitions=True` 时 `prepare` 会重新运行策略轨迹并验证 wire、action_trace、transitions 完全相同，因此不能将旧 key 交给修改过的 policy。

`measure_batch` 先完成所有 continuation，再取得已有 `http_budget_scope` 所有权和 Reader 预算，通过 `VLLMClient` 串行派发。

### 4.4 拟合接口

`load_view(record)` 将 row['view'] 反序列化为 Observation；`enc.encode(row['task'], view)` 返回冻结表示。

`weights(items)` 按来源等权、每来源原生组等权、组内状态均分赋权，返回平均约1的权重。

`save_head(directory, head, encoder.identity, record)` 原子保存 `{policy.pt,contract.json}`，精确 roundtrip 验证。若目录已存在直接报错，不能覆盖历史 checkpoint。

`improve(reference, encoder, roots, kl_states, seed, expected, tau=.05, lr=.0001, passes=2) -> (head, diagnostics)` 是旧 R3 比较基线。`expected=(checkpoint, ENVIRONMENT)`。它验证全部 root 的 role、continuation/environment、无重复root，以及 reference 在相同 view 上 full logp 一致。逐batch32直接 `anchored_loss`，每步监测 calibration 平均 `KL(new||old)`；大于.02 回滚整步并**直接返回**。因此不能调用它40次声称等价长训练，反复重置 AdamW 会改变优化器；应在新拟合器明确实现优化预算、回退与状态恢复。

`control_r3_study.kl_states(host, registered, model)` 读取已登记 DEV 根并输出 `(view,pairs,old_logp)`；它不调用 Reader。用于训练裁剪的话应记录是 development-use，不作为独立确认组。

## 5. 最小新算法 runner 的建议接法

1. 新建单独 `tools/run_memory_control_self_evolve.py` 和 runner，不改旧 R3 文件/结果。
2. 启动在独立 study path 建 lock、immutable run contract、state.json、journal.jsonl。预检模型、数据/组隔离、真实GPU、Reader配置、现有作业，不仅检查文件名。
3. 从真实 `s0` 加载，第一轮可以共享相同冻结reference的训练面板给 D/M；在后续轮各方法冻结自己的 continuation，再实测。
4. 使用真实 Host/Receipts 产生合法 root 和 native utility，不用模型自评代替标签。新投影目标可在已采样动作 S 内守恒概率质量，S 外保持 reference，接 full-menu target KL拟合。
5. 反思是结构化故障类型→限定修订：fit不足延长一次；KL超限减LR/backtrack；样本噪声大只对预登记TRAIN重复子集追加；不可见证据先诊断可见性和候选覆盖。任何修订保留旧run/seed/失败。
6. 至少一条 TRAIN-fit/selection分离和固定DEV对照；不得看确认集后调整方法。若fit无效或质量不增，结果为真实负实验/未证实，不能循环改评分直到成功。
7. 重启 resume 必须恢复累计已消费调用、优化器/训练步、随机状态、当前candidate/round，且不会把旧 `.inflight` 换key重发。默认最多有限候选/总walltime/总请求。

## 6. 状态证据界线

本次只读核验没有启动GPU训练、没有修改GitHub。此前报告中的 `/cra` 结果是服务器路径，尚未读取这些原始数据。当前是否有 live service、资源和原始weights必须由具备服务器终端的执行端验证。不能用 GitHub 无新提交推断服务器没有活动任务，也不能以文档/模拟训练替代真实自然数据实验。
