# MiLAi 自进化训练：方法、运行任务与实验开发规划

**版本：2026-12-04。执行方式：现有训练服务器上的 Codex。**

本次从 R3 的真实问题出发，交付一个可运行的 Codex 任务监督器、可测的策略投影内核、PyTorch 拟合模块、原子请求预算与机器证据验收。完整自然任务实验由服务器任务继续实现接入和运行。此文件不是已获得 MiLAi 新收益的声明。

## 1. 当前判断

现阶段最需要解决的不是再换一个模型名称，而是把三个问题拆开并在同一任务中闭环：

1. **基线知识是否进入小模型。** R3 在收益训练前，学生宏质量已经从 PQ-A 的 24.55 降为 16.62；编码器来源、pooling、可见信息与训练量都必须核验。
2. **反馈是否能区分动作。** R3 M/B1 的 38/48 个评价单元完整 Reader 请求相同；观测质量差来自其中两次独立 Reader 回答。相同请求的随机波动不应被误认作动作优势。
3. **学习信号是否真的进入权重。** R3 收益训练只有 2+4 次接受更新。loss、目标分布、真实参数差异、被最终 checkpoint 保留的优化步数和原生任务收益必须各自报告。

以上事实来自固定 [R3 结果报告](https://github.com/minguselandy/MiLAi/blob/91993f5b725903a42ef9bf2281bd337275ae1901/MiLAi-Lab/docs/MILAI_MEMORY_CONTROL_V13_R3_RESULTS.md)。2026-12-04 远端分支核验没有发现后续 R4 实现；未连接服务器就不能判断服务器是否存在尚未推送的工作。

**推荐主线：真实终局估计 → 有限 KL 策略改进 → 充分小模型拟合；外层使用证据驱动的候选修改与真实复验。** 先把这条链路训练有效，再研究自动课程和更细记忆表示。不要同时扩展成长期写入、删除、检索和大模型联合训练。

## 2. 方法检索：采用什么，为什么

| 研究 | 已核验出处 | 本任务中的用途 | 不作的推论 |
| --- | --- | --- | --- |
| Darwin Gödel Machine | ICLR 2026；[官方论文 PDF 索引](https://openreview.net/pdf?id=pUpzQZTvGY)、[作者项目](https://sakana.ai/dgm/) | 保留父候选、代码补丁、失败原因与真实评测结果；按实测选择修改 | 编码任务自改进不证明 MiLAi 的小模型训练会提高 |
| MPO | ICLR 2018；[原论文](https://arxiv.org/abs/1806.06920) | 将收益优化和参数拟合分开，减少少量 noisy policy gradient 的直接不稳定性 | 不能直接继承精确 Q/无限容量条件下的保证 |
| DAgger | AISTATS 2011；[论文集](https://proceedings.mlr.press/v15/ross11a.html) | 在学生真实访问状态补教师标签，处理训练分布偏移 | 模仿教师不是超越教师的证据 |
| Prioritized Level Replay | ICML 2021；[论文集](https://proceedings.mlr.press/v139/jiang21b.html) | 依据可学习性和覆盖情况分配 TRAIN 根，用于有诊断依据的课程候选 | 不直接把 TD error 机制套到没有 critic 的方法上 |
| Population Based Training | 2017 原论文；[arXiv](https://arxiv.org/abs/1711.09846) | 在固定总额内保留最多两个修复候选；训练中选择有用分支 | 不在两卡上铺大种群，也不把超参数搜索包装成新理论 |
| Reflexion | NeurIPS 2023；[论文集](https://proceedings.neurips.cc/paper_files/paper/2023/hash/1b44b878bb782e6954cd888628510e90-Abstract-Conference.html) | 记录失败尝试和下一次可验证预测，避免机械重复 | 原方法通过文字记忆调整行为；它不替代本任务的权重训练 |
| Memory-R1 | ACL 2026；[ACL Anthology](https://aclanthology.org/2026.acl-long.583/) | 结果驱动的记忆策略学习依据，供后续范围明确的外部基线 | ADD/UPDATE/DELETE 与当前 READ/grain/HANDOFF 不是同一动作合同 |
| MemRL | 2026 arXiv；[原论文](https://arxiv.org/abs/2601.03192) | 非参数记忆效用学习基线，分离检索表更新与控制器训练 | 它明确是非参数方法，不能当小模型权重更新有效性证据 |

DGM 会议信息来自官方 PDF 的搜索索引；本次直接打开 OpenReview 页面遇到验证页，没有声称读完该 PDF。其他方法事实以链接的一手来源为准。将这些机制组合到 MiLAi 是待实验检验的设计。

## 3. 真正有研究价值的算法对象

### 3.1 精确终局共享估计

动作不同，最终交给 Reader 的请求可能完全相同。对这个条件请求重复独立回答、再分别赋给动作，会制造虚假的效用差。为同一冻结窗口内的相同完整请求建立共享均值，能消除这一特定差异来源。

匹配键必须包含研究 tier、轮次/评价窗口、数据角色、任务/原生组、Reader 身份、完整有序消息与参数、scorer 身份和 Mu 完整 bundle。单独某段文本相同、embedding 相近、输入 token 数相同都不构成等价。

先生成所有 continuation 和终局 wire，再看当前窗口结果；轮间使用新反馈，避免策略适应旧幸运答案。共享的是条件 Reader 均值，不能删除 continuation 的随机性。不同 Mu bundle 不部分共享 companion；先算每次原生 pair 指标，再平均。

### 3.2 保留未测动作的概率投影

在冻结策略 p 的已测动作集合 S 上，令 `m = sum(p[S])`。定义完整动作目标 q：

\[
q_a = p_a \;(a\notin S),\qquad
q_a = m\frac{p_a e^{\widehat Q_a/\eta}}{\sum_{b\in S}p_b e^{\widehat Q_b/\eta}}\;(a\in S).
\]

固定 `beta=0.05`，先令 eta=beta；仅当完整 `KL(q||p)>0.02` 时增大 eta。该目标同时含 soft KL 惩罚与 hard KL 上限。只用 hard KL 时，极小收益差也可能走满允许步长；固定 beta 可以抑制这种噪声放大。

其精确目标是面板内实测期望效用减 beta KL，且面板总概率与外部概率固定。q=p 是可行解，因此对**提供的实测 Q 值**局部目标不减。有限采样 Q 不是未知真 Q，神经拟合也不等于精确 q；不能由此宣称真实任务单调提升。

当两个面板内动作具有相同的估计效用时：

\[
\frac{q_a}{q_b}=\frac{p_a}{p_b}.
\]

结合精确终局共享，这使策略不被同请求的独立回答噪声诱导出虚假动作偏好。这是可测试不变量，不是新的全局强化学习定理。若动作跨面板内外，该比率性质不成立；一次采样相同请求也不证明整个续走分布等价。

### 3.3 充分拟合与直接法强对照

训练损失为完整菜单 `CE(q,pi_theta)`。当前实现按来源和原生组等权，严格分开 TRAIN-fit 与 projection-select。选择最优 target-fit checkpoint 时报告该 checkpoint 真正保留的 epoch/update，不把后来被撤销的步数算进去。

实际 KL 在拟合时约束 fit/select 各自组均值，并同时报告逐状态最大值；不能冒称所有未来状态都满足 KL 上限。回滚同时恢复模型与 AdamW 状态。默认至少 10、最多 40 epoch；有改善且未拟合时才使用 R4 允许的额外总更新额度，不能无限跑。

直接法 D 使用相同真实面板与反馈，在相同 beta 和报告的实际 KL 下进行充分训练。MPO 风格分解是候选方法；若 D 更有效，就保留这条结果，并进一步判断收益来自噪声处理、表示还是优化算子。

## 4. 本次已实际运行的算法实验

为了先证伪实现错误，已在当前 CPU 环境运行五个固定 seeds `[13,29,47,71,101]` 的有限合成记忆选择实验。每 seed 256 个训练状态、512 个未见合成状态、8 个动作/4 个精确终局类；使用真实 NumPy Adam 更新 6 参数线性控制器。所有可执行方法共享同一组原始合成反馈，累计 20,480 个 Bernoulli draws；**真实 Reader 请求为 0**。

| 方法 | 未见合成状态平均效用增益 | 五 seed 接受更新数 |
| --- | ---: | ---: |
| 直接 noisy advantage + KL | 0.022101 | 172 |
| 未共享终局的投影拟合 | 0.013185 | 2,000 |
| 精确共享终局的投影拟合 | 0.016592 | 2,000 |
| 已知真 Q 的 oracle 投影拟合 | 0.025484 | 2,000 |

共享投影相对不共享的五个配对差都为正，平均 +0.003406；同终局别名的虚假效用差均值绝对值由 0.323535 降为 0。效用差 1e-6 时目标 KL 约 4.9999996e-11，确实没有用满 0.02。

**直接法在这个实验里更强。** 直接控制器的别名特征相同，其梯度自然平均别名反馈；它是合理强对照。拟合后的实际 KL 与近似误差也可能不同，不能仅凭结果归因于一种优化机制。本次观察支持“共享估计消除特定噪声”，不支持“投影法普遍优于直接法”。

完整数值报告在 `MILAI_SELF_EVOLVE_MICROBENCHMARK_20261204.md`；机器结果以同目录 evidence 下的 JSON 保存。此实验不验证真实 GTE encoder、Host、多步 continuation、三数据集或 A100 效果。禁止将其导入自然实验完成验收。

## 5. 自动反思的实现机制

```mermaid
flowchart TD
    A[读取运行状态与证据] --> B[执行当前训练阶段]
    B --> C{阶段验收}
    C -->|通过| D[推进下一阶段]
    D --> B
    C -->|失败| E[诊断并提出可反证假设]
    E --> F[单项修改与受控复验]
    F --> A
    C -->|完整实验证据| G[记录正负结果与限制]
```

运行器不是一直调用“请继续”的空循环。每周期结构化记录 `observation/hypothesis/change/predicted_effect/actual_evidence`。方法修订另有 `revision_kind`、唯一 `revision_id` 和 `parent_hypothesis`；最多六个方法修订，普通实现修复与方法探索分开计数。达到六次后关闭新的方法搜索，继续允许固定已选方法的充分训练和最终评价；不因候选额度用完而提前取消full对照。同原因三次失败后必须换假设。每个候选保留父版本与补丁，不能改名隐藏历史失败。

| 诊断信号 | 自主下一步 | 禁止的捷径 |
| --- | --- | --- |
| 梯度为零、参数不变或维度错误 | 修特征、action binding、autograd，复跑真实 batch | 把 loss 输出当训练完成 |
| TRAIN 保真低 | 校准教师 encoder/pooler/classifier，充分拟合 | 直接增加 Reader 量 |
| TRAIN 好、访问分布差 | 当前学生轨迹上的单教师 DAgger | 移动选择/确认组进 TRAIN |
| q 有明显改善而模型拟合差 | 多 epoch、合理 LR、完整 optimizer backtracking | 首次 KL 超限就整个实验停止 |
| q 几乎不动 | 查 panel mass、不同终局数、噪声和真实效用差 | 任意降温把噪声放大 |
| 同 wire 分数差大 | 修 exact pooling 与 receipt 绑定 | 挑更高的一次回答 |
| 冷启动差、suffix 好 | 来源均衡下调整已登记 TRAIN 根覆盖 | 用 suffix 成绩替代真实冷启动 |
| DEV 小样本区间宽 | 按预定 full 训练推进，记录不确定性 | 反复测 DEV 直到显著 |
| 额度耗尽或六个方法修订仍无收益 | 输出完整负实验、最强基线与失败定位 | 提高额度或降低成功标准 |

可选自动课程只在出现覆盖问题后启动：50% 来源均衡均匀根，25% 高 target-fit 误差根，25% 低覆盖/陈旧根；这是待验证候选，必须与均匀采样按真实反馈预算比较。不要把“最失败”直接当“最有学习价值”，高噪声或不可解任务可能吸走预算。

## 6. 实验规模、模型与计算

主模型：迁移后的约 306M 冻结 GTE 表示，加当前约 4M 的两层集合注意力头。主要训练小 head；不要求 JEPA/JEV 系，不默认引入 3B/7B 可训练控制器。只有明确表示瓶颈时才比较局部 LoRA 或多槽结构，并作为新登记候选，不能与主方法同时无对照更换。

| 阶段 | 规模/设置 | Reader 总额 |
| --- | --- | ---: |
| 迁移与 DAgger | 9k→13.5k→18k 状态，教师动作监督 | 默认 0 新 Reader |
| startup | D/M 三轮，各 48 根，T/S0/D/M DEV48 | cap 7,500 |
| full | 从共同 S0 重启，D/M 三轮各 192 根，DEV120，成本曲线 | 新增 cap 25,000 |
| 全任务 | 上述含失败、重试和自动修复 | cap 32,500 |
| 外环 | 24 Codex 周期、48h、6 方法修订、90min/周期 | 不另开隐藏账户 |

每轮 48 根物理请求上界 960；192 根上界 3,840。首轮只有 root/reference/random/window 全合同一致时 D/M 才能共享。主任务不默认启动额外 F/QR/确认调用；按 R4 文档列预算后另行研究。上限是明确的任务资源合同，实际服务器 Reader 账单与调用数单列。

各来源使用原生任务指标，在原生组上配对 bootstrap；输入成本匹配误差≤5%才声称同成本优劣。DEV 重复用于任何方法选择后，其地位明确是探索集。确认集未运行时固定标 `DEVELOPMENT_ONLY`。

## 7. 本次代码交付与真实接入边界

| 文件 | 已实现的职责 | 服务器仍须完成 |
| --- | --- | --- |
| `tools/run_memory_control_self_evolve.py` | 真实 Codex 非交互循环、锁、恢复、超时、结构化修订与证据驱动完成 | 在已认证的真实服务器运行 |
| `tools/launch_memory_control_self_evolve.sh` | 选择既有 Python 环境并启动 preflight/run/status | 首次由服务器终端/Codex启动 |
| `methods/terminal_policy_projection.py` | 面板质量保持、soft/hard KL、精确一维求解 | 接真实 Q 估计 |
| `runners/control_projected_fit.py` | 真实 PyTorch CE/AdamW、选择集、backtracking、checkpoint恢复 | 真实 torch/GTE batch 与长训练测试 |
| `runners/evolution_attempt_budget.py` | SQLite 原子 bundle 预占、重启不清零、总额与 tier 额度 | 每条 provider dispatch 前接线；不能只导入不用 |
| `tools/verify_self_evolve_completion.py` | 文件/收据/组隔离/真实更新/完整对照的证据一致性 | 原生重评分与真实产物出口 |
| `tools/verify_terminal_policy_projection.py` | 可复现有限合成参数训练与机制验证 | 不代替自然实验 |

这些是完整 GitHub 基点上的新增补丁。尚未完成的 R4 encoder/visibility/teacher、采集池、统一实验 driver 要由本任务在服务器补齐。不要把新的任务驱动器直接当作已完成的训练系统。

### 请求预算如何真正接线

初始化一个整个任务共享的 `AttemptBudget`，在实际发送 Reader 请求前调用 `reserve_bundle(bundle_key, attempt_keys, tier, provenance)`；只有返回 True 才能派发。False 表示该 bundle 已有预占，必须查原 receipt，不能再发。Mu 两成员原子预占；明确失败后的重试用新 attempt_key，继续占用总额。

unknown 预占继续占额度，先对账；不能退款再盲发。ledger 预占数和实测 dispatch 数分开。该模块不能拦截任意外部 HTTP 客户端，因此实现阶段必须检查所有 Reader 调用都经过唯一 dispatcher，并用中断/并发测试验证。不得声称单凭监督器 prompt 就能硬限制子进程调用。

## 8. 服务器启动与恢复

使用独立 worktree，避免覆盖服务器现有分支。从已有 MiLAi 仓库执行（目标目录不存在时）：

```bash
git fetch origin feat/memory-control-self-evolve-20261204
git worktree add -b run/milai-self-evolve-20261204 ../milai-self-evolve-20261204 origin/feat/memory-control-self-evolve-20261204
cd ../milai-self-evolve-20261204
bash MiLAi-Lab/tools/launch_memory_control_self_evolve.sh preflight
```

若预检通过，前台启动：

```bash
bash MiLAi-Lab/tools/launch_memory_control_self_evolve.sh run
```

需要退出终端后继续时，使用服务器已有的任务会话管理器；普通 shell 也可：

```bash
nohup bash MiLAi-Lab/tools/launch_memory_control_self_evolve.sh run > /cra/milai-experiments/v13-qrag/r4-self-evolve-20261204/supervisor-console.log 2>&1 &
```

后台命令只能在 preflight 已创建 output 后执行。记录返回 PID；不要同时前台与后台启动。监督器单实例锁会拒绝第二份。Codex 每次周期也应核验独立训练 job 身份，丢失 shell 句柄不授权重启。

```bash
bash MiLAi-Lab/tools/launch_memory_control_self_evolve.sh status
```

中断后同一 `run` 命令恢复。注册合同变化时创建新的 child study/output，并引用旧预算/曝光账本；不能改个目录名就重复得到 32,500 次新额度。启动前若服务器 Python 位置不同，设置 `MILAI_TRAIN_PYTHON` 为已有训练环境的解释器；不得在运行中随意升级 torch/transformers。

`codex exec` 使用正常 workspace-write 和现有审批；不传 bypass、ignore-rules 或自动信任参数，不更换已有模型。官方方式与结构化输出见 [Codex 非交互执行文档](https://developers.openai.com/codex/noninteractive)。新模型服务、认证或权限缺失属于真实外部阻塞，任务应保留实际错误而不循环伪造运行。

## 9. 完成与结论的区别

监督器只接受外部验收器的真实文件结果；模型输出 COMPLETE_PROPOSED 仅请求验收。至少具备完整 full 三轮训练、源组隔离、实际非零梯度与 checkpoint 变化、Reader 收据、三来源 T/S0/D/M 配对评价、原生重评分、资源统计和可复现报告。

- `DONE_VERIFIED + COMPLETED_POSITIVE`：开发实验完整并报告正效应；是否独立确认由单独字段决定。
- `DONE_VERIFIED + COMPLETED_NEGATIVE`：实验完整，新方法未胜基线；保留负结果与强基线。
- `DONE_VERIFIED + COMPLETED_INCONCLUSIVE`：实验完整，但证据不能区分方法；不包装成收益。
- `EXHAUSTED_WITH_RESULT`：预算/周期耗尽但尚不满足完整验收；报告已发生的训练与缺口。
- `BLOCKED_ENVIRONMENT/PERMISSION`：有具体外部阻塞，不声称训练运行。

这不是“循环到指标变好”，而是在固定任务合同内持续修复可修问题，最终产生可复核的算法实验。创新结论应回答：在足够强的初始化、充分训练与同反馈强基线下，终局估计/表示/局部改进哪个机制贡献了真实任务收益，成本是什么，哪些条件下失效。

## 附录：机器证据导出合同

根文件 `experiment_evidence.json` 至少含：

```json
{
  "schema_version": 1,
  "study_id": "milai-r4-self-evolve-20261204",
  "data_kind": "natural_reader_experiment",
  "completed_tier": "full",
  "experiment_status": "COMPLETED_INCONCLUSIVE",
  "confirmation_status": "DEVELOPMENT_ONLY",
  "protocol": {"path": "resolved_registration.json", "sha256": "实际值"},
  "split_manifest": {"path": "split_manifest.jsonl", "sha256": "实际值"},
  "root_manifest": {"path": "full_roots.jsonl", "sha256": "实际值"},
  "round_training_summary": {"path": "round_training_summary.jsonl", "sha256": "实际值"},
  "receipts": {"path": "reader_attempts.jsonl", "sha256": "实际值"},
  "training_log": {"path": "training_updates.jsonl", "sha256": "实际值"},
  "evaluation": {"path": "eval_primary.jsonl", "sha256": "实际值"},
  "native_scoring_audit": {"path": "native_scoring_audit.json", "sha256": "实际值"},
  "report": {"path": "RESULTS.md", "sha256": "实际值"},
  "checkpoints": []
}
```

上面是导出结构示例，不是可提交的运行结果。每个 artifact 必须是 output 内实际文件；checkpoints 每个 D/M 都包含 initial/final，记录实际 hash和tier=full。protocol 至少记录 study_id、reader_call_cap、reader_frozen、native_scorer_frozen、full_roots_per_round=192、full_fit_roots_per_source=51、full_select_roots_per_source=13、primary_budget=2048、evaluation_budgets=[1024,1536,2048]、action_seeds=[101,202]、reader_repeats=[0,1]、dev_groups_per_source={来源:实际组数}；每来源少于40个DEV组时须有冻结的dev_capacity_limitation说明。

`split_manifest`：source、native_group、role（train_fit/projection_select/teacher_select/dev/confirm）；同一原生组只能一个角色；DEV行还必须冻结task_ids数组，评价不能丢弃其中失败问题。MuSiQue组另存reader_bundles={focal_task_id:[主任务ID,companion任务ID]}，实际两个ID必须不同；DEV task_ids只统计focal，不把companion追加成第二个独立评价根。

`root_manifest`：data_kind=natural_reader_experiment、tier=full、arm、round、root_id、source、native_group、task_id、role、receipt_ids；full每来源51 fit+13 select，共192个不同原生组根，各臂三轮。不能把重复Reader回答当新根；receipt的source/group/task及round必须与根对应，不能拿旧轮反馈冒充新轮。

`round_training_summary`：tier=full、arm、round、epochs_completed、accepted_updates、selected_optimizer_step、selection_role=projection_select、fit_root_count、select_root_count、select_target_kl。至少10 epoch，每臂每轮至少10实际接受步，最终选择checkpoint须保留至少10个实际接受更新；达到次数不自动证明拟合合格，还需target-fit曲线。若实测所有Q相同而正确地产生零信号，不能伪造梯度，报告未达到参数改进验收并保留完整无信号结果。

`training_log`：data_kind=natural_reader_experiment、tier、arm、round、optimizer_step、accepted、gradient_norm、parameter_delta_l2、role=train_fit、native_groups=[{source,native_group}]。每条 accepted 需要有限正梯度/权重变化，按round顺序递增，不得把尝试/回滚步冒充接受更新。

`receipts`：receipt_id、physical_attempts=1、data_kind、tier、source、native_group、task_id、round（训练反馈必需）、reader_bundle_id（Mu一次完整双成员重复的标识）、status=returned/failed、provider_response_id、input_tokens；未知请求未对账不能完成。失败请求仍计预算，同provider响应不能重复记成两次请求。Mu每个reader_bundle_id必须恰有两个已登记实际成员；root可链接多个完整bundle，单条eval repeat只链接一个完整bundle。不能用focal ID覆盖真实companion task_id。

`evaluation`：data_kind=natural_reader_experiment、tier=full、arm、source、native_group、task_id、budget、action_seed、reader_repeat、native_quality、actual_input_tokens、missingness、receipt_ids。2048预算包含T/S0/D/M，1024/1536包含T/M；每个配对单元有两action seeds和两Reader repeats。主比较配对且来源完整；先按原生组聚合再来源宏平均，额外预算曲线单独报告。

`native_scoring_audit`：recomputed_from_saved_reader_responses、mismatch_count、records_verified、command、scorer_identity。必须真实重算，不手填“通过”。这个一致性验收器不能代替独立审查；原始终局、回答、评分、组角色和训练曲线都应可追溯。

## 交付时的执行边界

本会话已运行的是 NumPy 数学/参数训练验证、监督器与预算测试、真实环境预检；本环境没有 `/cra`、GPU、torch/transformers 或已登录 Codex。用户已明确选择由服务器上的 Codex 执行，因此这次交付不会假报远端训练 PID、Reader 收据或完成收益。服务器首次启动后，任务才从实现与训练阶段取得真实执行证据。
