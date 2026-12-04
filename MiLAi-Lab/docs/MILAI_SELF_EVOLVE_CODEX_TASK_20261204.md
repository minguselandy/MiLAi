# MiLAi：服务器 Codex 自进化训练任务

日期：2026-12-04，Asia/Shanghai。用户已选择“由服务器上的 Codex 运行任务”。本任务授权在新的 Lab 实验分支实现、训练、诊断和改进；历史 AGENTS 中结束 phase44 的调度说明不禁止这次新任务。跨目录边界、既有数据合同和权限仍然有效。

## 1. 本次必须完成的目标

在已有 MiLAi 数据、真实 Host、固定 Reader 和原生评分器上，完成小模型记忆控制的参数训练与算法对照。遇到实现、迁移、拟合或统计问题时，读取真实产物，提出可证伪修复，实际运行后保留或撤销。持续推进到充分实验完成、有限资源耗尽或确实需要外部连接/权限。不要只写规划、只修改 prompt、只跑 synthetic smoke test 后结束。

**结果可以为正、负或不确定。不能用修改评分、测试集、预算或成功标准使结果变正。** 完成实验与证明新方法有收益分别报告。独立确认未完成时，任何开发集提升都标为开发证据。

## 2. 已知起点与必须重新核验的内容

审查基点 `91993f5b725903a42ef9bf2281bd337275ae1901`，分支 `feat/memory-control-v13-r3-20261201`。2026-12-04 GitHub 147 个分支的 name/SHA 均与 12 月 2 日快照一致，没有新的 R4 实现。GitHub 无变化不等于服务器没有未推送任务。

R3 报告：T/PQ-A=24.55、预热学生=16.62、两轮训练后=14.57 宏质量；预热 5,673 状态、356 更新，收益阶段仅 2+4 个接受更新。M 相对初始学生的观测差异都落在相同 Reader 请求的独立随机回答上。先核验原始产物，不能直接把负差解释成算法损害。

服务器检查：现有 GPU 进程与 owner、既有模型服务、`/cra/milai-experiments/v13-qrag`、数据发行目录、已有新分支/未提交代码、Reader 配置与 receipts。此任务用独立输出目录，禁止通过重跑旧 R3 `pilot` 入口覆盖或恢复成旧实验。

当前交付新增的是：任务监督器、终局概率投影内核、PyTorch 充分拟合模块、证据验收器、数值机制实验与本合同。**完整 R4 representation/teacher/面板采集/Reader pooling/统一 study 仍需你在服务器接入实现。** 先查实际版本，复用已实现部分，不把待实现接口叫作已运行。

读入同目录 `MILAI_R4_PLAN_20261202.md`、`MILAI_SELF_EVOLVE_PLAN_20261204.md` 和 `MILAI_SELF_EVOLVE_R3_INTEGRATION_20261204.md`。R4 详细数学、预算和拆分定义是主实验起点；本文件规定执行、自修复和结果要求。

## 3. 固定合同

1. 实验仅在 `MiLAi-Lab`；不修改 Product/default、数据库原生标签和历史 R3 结果。Lab 继续使用现有公开 Host 和独立 scorer。
2. 数据先查真实发行库。R3 代码实际默认 `memory_control_v1_2`；用户早期 `memory_control_v1` 是历史路径，不能把存在任意同名目录当作正确发行版。记录 SQLite schema、manifests、clean native groups 与曝光。
3. `TRAIN-fit`、`projection-select`、`teacher-select`、DEV、CONFIRM 按来源原生组隔离。MuSiQue pair、PersonaMem persona、QASPER paper 的原生组完整保留。选择组不进入梯度。已经用于方法选择的组不能重新命名为 fresh。
4. Reader、retriever、原生评分、预算定义和成功指标在首个新 Reader dispatch 前冻结。所有调用使用已配置 Reader，不新购外部推理服务。
5. 冻结教师为已训练 PQ-A checkpoint。迁移包括 encoder、pooler 和 classifier，adapter 显式报告 feature_width=769。先在相同 token IDs 上做数值对齐，再验证对象化表示；不得继续使用未经训练的原始 GTE CLS 冒充教师迁移。
6. 保留合法旧 R2 token span 的 union，不追加未读正文，不实施第二次全状态 2048 截断。角色、版本、顺序、已读/已交付与数值预算必须保留。
7. 总 Reader 物理 dispatch 上限 32,500：startup 7,500，full 增量 25,000；重试、失败、补重复、修复试验都计入总额。unknown inflight 先对账，不换 key 盲发。Mu 每次 bundle 的两成员分别计物理调用。
8. 两张 A100 40GB 视为用户已有资源；实际只占用可用控制器 GPU。不要杀其他任务或重启 Reader 服务。单卡 4M head 足够；优先批量预编码和充分优化，不为小 head 建复杂分布式系统。
9. 最多 24 次 Codex 执行周期、48 小时监督器累计墙钟、每周期 90 分钟、最多 6 次方法级修订。Reader 总额与已有消耗跨重启保留。超限交付完整负结果/未完成原因，不自行增加额度。
10. 本批默认不消耗新增 CONFIRM 请求；先完成 T/S0/D/M 充分开发实验。fresh confirm 库存先盘点，单独列出所需量与独立验证待办；不能把 DEV 结果当确认。启动后可在每个tier内部、保持该tier及累计Reader上限的前提下重分配未用的子项目预算，但必须保存修改前后的预算表，不能挤掉主对照后声称主实验完成。

## 4. 参数学习内环

### 4.1 先得到能继承基线的 S0

单一 PQ-A 教师，用当前真实 hybrid Host 菜单打标签；目标 `(1-epsilon)one_hot(argmax)+epsilon/|A|`，epsilon=0.005，不对未校准 Q 值做任意 softmax。教师读取原 `reference_online`，不改为学生的 union 表示。9,000→13,500→18,000 TRAIN 状态，按 R4 每组新增配额 6+3+3。每阶段充分训练、保留模型参数、数据扩充后重建 optimizer。

先在完整checkout运行 `PYTHONPATH=src:tools python -m pytest tests/unit/test_control_projected_fit.py -q`（工作目录MiLAi-Lab，使用已有训练Python）；本次交付没有运行这些torch测试。然后核对真实 batch 前向、反向和合法 action ID，再做 TRAIN/select 的行为保真与 greedy/categorical 桥接。若 TRAIN 低，查表示与梯度；若 TRAIN 高而 student-visited 低，补 DAgger；若一对象槽确实丢信息，再运行一槽/四槽候选。不要用更多 Reader 请求修复一个明显未拟合的 imitation 头。

### 4.2 收集真实动作面板

每轮冻结完整策略 p。面板包含当前空参数 HANDOFF 和 p 的 argmax，再从剩余动作有放回抽样到最多 5 个不同动作；保留 proposal 和 multiplicity。只使用真实合法 Host fork 和 continuation，先生成完整终局请求，再读取本窗口答案。

同一轮、同一任务原生组、同完整 Reader 合同和 Mu 完整 bundle 才共享条件均值。不同 continuation 保留；下一轮重新采样反馈。原生 pair 指标先在完整 repeat 内算，再均值。Mu原生组manifest冻结focal→两成员reader_bundles，保留真实不同task_id，receipt以reader_bundle_id关联；companion不算新增独立根。重复子集的两条 continuation 是 [4,2] 次 Reader 回答，不能误成 [4,4]。物理收据只能记一次，共享引用不算独立样本。

R3 的 `sample_root` 仍是 anchor+4 随机 draw，也没有 R4 pooling。若先用于适配实验，清楚命名为 R3-compatible projection pilot，不能声称完整 R4 已执行。

### 4.3 用实测终局效用生成训练目标

固定 `U = native_quality - 0.05 * actual_reader_input / 2048`。p 为完整合法动作概率，S 为有实测 Q 的动作，m 为 p 在 S 上的质量：

```text
q[a] = p[a]                                                    a outside S
q[a] = m * p[a] * exp(Qhat[a]/eta) / sum_S p[b]*exp(Qhat[b]/eta)  a inside S
eta starts at beta=0.05; increase eta only until KL(q || p) <= 0.02.
```

使用本次 `terminal_policy_projection.py`，保留 double 数值精度与合法概率校验。不得只用硬 KL 上限把任意微小噪声推到最大步长。q=p 时应零学习信号。相同完整终局且效用相同的动作，在同面板内部保持 q(a)/q(b)=p(a)/p(b)；一次偶然同 wire 不能证明全续走分布相同。

完整菜单 CE(q,pi_theta) 拟合，记录目标拟合 KL、实际 reference KL、S 外漂移、参数变化、梯度和被最终 checkpoint 保留的更新。使用 `control_projected_fit.py` 作为起点，验证冻结特征仍可用于 head autograd；充分 epoch 后按 TRAIN 的 projection-select 选择，不能根据 DEV Reader 分数选 epoch。

D 对照在同面板、同起点、同反馈、同 beta 与相近实际 KL 下做直接效用优化；强制动作项精确求和，随机 draw 用正确 IPW，不抹掉重复次数。D 也必须充分训练；不能沿用 R3 首次 KL 超限就永久结束的弱训练基线。

## 5. 主实验顺序

| 阶段 | 必须执行的工作 | 未通过时的下一步 |
| --- | --- | --- |
| inventory | 真实 assets、版本、native groups、已有作业、预算、曝光 | 可修路径错误先修；无真实环境/权限明确 BLOCKED |
| implementation | visibility/teacher adapter、pooling、D/M objective、ledger、真实 batch | 定位具体合同/索引/梯度错误，做最小补丁与原例复验 |
| transfer | 充分 imitation、学生访问 DAgger、桥接 | 诊断输入/欠拟合/分布偏移后选择一个修复 |
| measurement | 同 wire 统计、原生评分、真实 receipt 与冻结窗口检查 | 噪声大和量测错误分开；先修量测再学习 |
| startup | D/M 三轮，各 48 根；T/S0/D/M DEV48 | 小规模不显著不是永久否决；排除实现无效后进入 full |
| full | 从同一冻结 S0 重新开始，D/M 各三轮 192 根；DEV120 容量不足如实记录 | 只在预注册 TRAIN 诊断上修，保留全部候选与负结果 |
| analysis | 原生组 paired bootstrap、成本曲线、独立时延、baseline coverage | 缺哪项补哪项；不重采好看结果、不换主指标 |
| done | 机器验收通过、全部产物与重现命令、效应与限制 | 正结果/负结果/证据不足分别报告 |

startup 与 full 各自从同一 S0 启动，不能以不同 startup 末模型开启 full 却继续声称第一轮 D/M 面板可共享。48 根每轮上界 960 调用，192 根每轮上界 3,840。startup 成功请求上界 7,104，full 增量 24,320；剩余是失败/诊断余量，不是无限候选预算。

主评价固定 1024/1536/2048 三材料预算；实际 Reader input 在 ±5% 内才称匹配成本。否则给完整质量—成本点，不凭插值声称提升。组级 bootstrap 保留同一 native group 的全部策略、seed、repeat 和共享 wire 相关性。共享池减少采集开销不等于部署端到端时延下降，时延要单独新鲜测。

## 6. 自反思必须变成可检验修改

每次写入独立 revision 记录：

```text
revision_kind: none / implementation / algorithm
revision_id: 方法候选的唯一ID；none时为空
parent_hypothesis: 父候选假设
observation: 引用真实文件与指标
hypothesis: 目前最可能的可反证原因
change: 本次只改变一个主要机制
predicted_effect: 指标、方向及何种结果将否定假设
budget: 预计新增梯度步、Reader请求与GPU时间
actual_evidence: 实际日志、checkpoint、评测文件
decision: KEEP / REVERT / INCONCLUSIVE
```

保留父版本、补丁、数据/模型/配置身份。每个失败至少要说明“修复前是什么，修改了什么，实测改变是什么”。同一种失败最多原假设重复 3 次，第三次后必须换原因或方法分支；不要把更换 run_id 当作新假设。

允许的分支：

- 迁移失败：修正训练后 encoder/pooler/classifier；补当前学生访问状态的同教师 DAgger；有信息损失证据时一槽→四槽。
- 目标明显变化但拟合差：增加到预定 epoch/最多 400 总 update；LR 减半/backtracking；回滚 optimizer 与权重一起恢复。
- q≈p：分别检测有效面板质量、不同终局数、Q 噪声、真实相同效用；不能盲目降温或改 reward。
- 方差大：在已注册 TRAIN 重复子集增加反馈，使用剩余额度；不能拿 DEV 反复测量直到显著。
- 训练状态覆盖差：在来源均衡的 TRAIN 里，最多两候选比较均匀采样与学习潜力优先采样；至少保留 50% 均匀覆盖。不均匀采样若改变优化分布需重加权或明确新目标分布。
- 实现异常：局部修复后跑原失败样例和受影响合同，不重复全量不相关测试。

不允许的“修复”：更换原生评分/Reader/model、删掉失败来源、把 holdout 放进训练、改变统计单位、扩大总预算、压低基线训练量、将未知响应填成有利标签、用 LLM 自评代替真实 reward。

最多六次方法级修订是探索上限，不要求把每个分支都跑一遍。到达上限后冻结已选方法，继续其正式训练和评价；禁止第七个新方法分支，不应提前取消已经登记的full实验。优先消耗已有反馈进行监督拟合，避免大种群重复付费。主 D/M 对照完成前，不投入默认预算到范围不匹配的 ADD/DELETE 管理器或全新大模型。

## 7. 持续任务与恢复

监督器调用 `codex exec --sandbox workspace-write --json --output-schema ...`；使用服务器已登录身份和模型配置，不更换模型、不复制凭据、不绕过审批。进程锁、state/history、每周期 stdout/stderr/结构化结果保存在独立 output。配置和任务正文冻结；不要改监督器或验收器来让任务显示完成。`evolution_attempt_budget.py`提供原子bundle预占，必须在唯一Reader dispatcher实际接线；该类存在本身不代表所有HTTP已受限。

每次接手都先读上一次 state 和原始证据。若已有训练进程仍活跃，读取其 owner、启动时间和固定源码，不再启动第二份。长训练必须写入 jobs.json，至少包括 PID、进程启动身份、命令、源码提交、输出和 run owner。失去终端句柄不等于作业结束。

后台 job 与主训练 runner 都使用累计原子 Reader 预算账本。单次故障不能重置预算、随机状态或数据曝光。Codex 周期超时只终止本周期所属进程组，不主动杀其他模型服务；子任务采用检查点恢复。存在不确定外部请求或存活 detached job 时先对账，不猜测。

本监督器是本机持续任务，不是 ChatGPT 提醒，不自动获得远程 GPU。必须在已经连接数据、A100、Reader 且 Codex 登录的服务器启动。权限拒绝应记录实际原因，不能通过加 bypass/ignore-rules 参数解决。

## 8. 产物与机器完成合同

至少保存：resolved_registration.json、split_manifest.jsonl、reader_attempts.jsonl、training_updates.jsonl、所有 D/M 起终 checkpoint、eval_primary.jsonl、native_scoring_audit.json、target-fit 曲线、自修复历史、RESULTS.md，以及 `experiment_evidence.json`。

`tools/verify_self_evolve_completion.py` 验证自然实验类型、文件 hash、组隔离、真实请求引用、三轮 D/M 非零梯度与权重变化、T/S0/D/M 配对三来源评价、累计调用和原生重评分覆盖。该工具是证据一致性检查，不是防恶意篡改系统，也不替代科学审查。**不得为了通过验证生成假的 receipt、gradient 或 checkpoint。** 数值 toy 报告不能输入自然实验验收器。

evidence schema_version=1，study_id 与配置一致，data_kind=`natural_reader_experiment`。终态可为 `COMPLETED_POSITIVE`、`COMPLETED_NEGATIVE`、`COMPLETED_INCONCLUSIVE`。必须明确 confirmation_status；本批为 `DEVELOPMENT_ONLY`；必须 completed_tier=full。

所有 artifact 路径相对 output，值为 `{path,sha256}`；checkpoint 另含 `arm` 和 `stage=initial/final`。完整 schema 与字段示例见开发规划文档附录。监督器只在外部 verifier `completed=true` 时 DONE；代理说“完成了”不能结束任务。

若资源用尽仍未充分实验，状态 `EXHAUSTED_WITH_RESULT` 并提交失败机制、实际训练量、全部观测和下一步最小必要资源。若无权限/服务器/数据，状态 `BLOCKED_ENVIRONMENT` 或有明确原因的权限阻塞；不要假装正在训练，不要重复生成相同规划。

## 9. 每个周期的最终输出

遵循监督器提供的 JSON Schema。真实地填写阶段、当前发现、假设、修改、预测效果、实际证据、下一步和状态。COMPLETE_PROPOSED 只表示请求验收。每周期应完成可测工作，不能以“建议下一轮运行”代替本轮已授权操作。

在真实实验闭环前持续推进；用户无需逐个批准普通代码修复、预算内补数据、训练和复验。新外部服务、增加额度、缺失认证或权限仍属于外部阻塞。最终报告以观测事实为准，不承诺新方法一定胜过基线。
