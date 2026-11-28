# MiLAi V13-R1：记忆控制训练、停止决策学习与算法优化开发计划

**文档日期：2026-11-28，北京时间**  
**用途：交给 Codex 实施的训练、开发、实验与结果交付规范**  
**已核实代码：feat/memory-control-v13-qrag-20261125 @ 4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c**  
**公开快照时间：2026-11-26 11:31:45；本次重新查询相关分支，HEAD 未变。**  
**状态：本文是新的执行计划，不代表以下改动、训练或实验已经执行。**

## 0. 本轮决策与第一交付

本轮保留已经完成的 GTE 初始化、真实反馈包、原版 Q-RAG 学习曲线和 MiLAi 运行器，集中解决三个已被观测到的问题：

1. 原版 REF 的 10,000 次更新被设成正式反馈采集的硬前置，主实验停在共同 2k。
2. 控制器过度读取；现有质量差配对项对质量平局赋零权重，没有直接强化大量“质量相同、读取更贵”的停止比较。
3. 四个共享骨干价值头存在共同错误，低分歧不足以识别当前主要决策风险。

**第一交付是：原 V13 的 6k 完整任务结果、2k/6k 过读误差分解，以及两个同数据目标消融。**

| 决策 | 本轮执行方式 |
| --- | --- |
| 主方法基线 | 保留原 Q-RAG-Reference、Q-RAG-MiLAi、DQ、PQ-U、PQ-A |
| 主骨干 | 已训练 GTE-reranker 306M；不重新训练整套 S1 |
| 主反馈环境 | 沿用原 V13 的候选、预算、Reader、原生评分与完整续跑 |
| 执行顺序 | 按实际资源轮转 REF 和项目主实验；移除不必要的 REF 完训前置 |
| 立即诊断 | 读取已有 2k 净效用误差分解；缺字段才重新前向 |
| 新损失候选 | TIE-U：保留观测平局约束；NET-U：学习净效用差 |
| 初期新标签费用 | 两个新目标复用相同 warm/均匀 6k 包，新增训练 Reader 调用为 0 |
| 6k 同期评价 | 原四学习方法＋两新目标＋B1/冻结 GTE，共 8 个部署配置 |
| 下一阶段 | 依据真实任务结果选择有限候选，再进入 12k/24k 与确认 |
| 创新范围 | 停止与条件收益学习优先；采样、候选扩展、多粒度分别验证 |

第一阶段新增主反馈上限为 14,000 次，完整同期评价上限为 1,200 次。以已报告的 5,104 次项目请求为历史起点，对应计划累计上限为 20,304 次。实际兼容复用、执行时已完成的新工作和失败费用按现有账本结算，不能把该推演写成已发生费用。

## 1. 已执行事实与仍然缺少的证据

### 1.1 当前基底

本次直接核验了分支 HEAD 与公开报告。以下数字来自固定提交的项目报告，不是对实验服务器当前进程、SQLite 或权重的实时读取。[S1–S7]

| 项目 | 已执行事实 | 尚未完成的内容 |
| --- | --- | --- |
| 原版 REF | 首次到 4,160 updates 后退出，最佳在 3,700；相同 seed 重跑已记录到 2,100 | 10,000 updates 正式完整曲线与终评 |
| GTE S1 | seeds 11/29/47 各 3,732 updates、119,394 根状态 | 三种子最终任务收益 |
| 共同 warm | 2,000 个实际新 Reader 请求、550 个根状态 | 主采集的 6k/12k/24k |
| DQ/PQ warm | 各 54 updates、三次遍历、1,650 根状态曝光 | 完整自然任务收益优势 |
| QR-MiLAi | 48 次 S0 Reader 请求，30 主轨迹＋18 companion，4 次更新 | 正式在线训练结果 |
| 项目 Reader 总账 | 5,104 次，含 warm、S0、开发、校准、诊断 | 不能把全部 5,104 次当训练反馈 |
| 独立确认库 | 6,065 题、610 原生组，确认 Reader 请求为 0 | 最终方法选择与正式确认成绩 |

原版 REF 最佳检查点的支持 F1 为 0.51594→0.77934，支持集合完整覆盖为 86/300→200/300。同一训练权重固定首次排序只完成 77/300，动态重新排序完成 200/300。这支持继续研究小模型多步条件选择。它来自 MuSiQue-Ans 的开发集检索评价，最佳点在该队列的多个检查点中选择，不能直接当成 MiLAi 最终 QA 或新鲜确认收益。[S2]

GTE S1 的弱证据宏 AUC 为 0.7885→0.8724；可比较标签来自 75 题、42 个原生组。冻结相关性模型和 S1 的输入组织不同，因此该结果支持初始化，但不单独隔离所有表示因素。[S1,S3]

### 1.2 当前问题的直接证据

| 问题 | 观测 | 解释范围 |
| --- | --- | --- |
| 过读 | 72 个 before 中有 61 个净负读取机会；DQ 读了 52 个，PQ 读了 55 个 | 小规模、已曝光、有限动作池的开发诊断 |
| 配对信号稀疏 | 每遍 1,155 对中 157 对权重非零；455 个净负 READ/HANDOFF 中 423 个质量平局 | pair 项为零，不代表绝对质量/成本回归为零 |
| 共享头盲区 | 55 次过读只有 5 次获正采样分，覆盖 regret 为 3.17% | 不等于整个 6k 包采样已经失败 |
| 召回限制 | 完整证据前 8 可达 Mu 10/25、Q 27/39、P 8/48 | 是预算和操作数限制前的上界 |
| 粒度限制 | 330 个 Mu warm 根无双粒度；P 的 51 对中 49 对 R3 更贵且质量未升 | 不能用 Mu 结果证明多粒度贡献 |
| 工程收益未成立 | 冻结 GTE 在 TUNE605 宏质量 23.71，B1 为 25.57；输入 token 省约 32.6%，含加载平均时延增加 6.44% | 是冻结策略的开发结果，不是训练后模型结论 |

上述观测的分母、协议与固定报告见 [S1,S4,S5]。原 72 个 before 继续用于开发诊断，不恢复为盲测，也不以对它们调出的阈值宣称泛化。

## 2. 与 2026-11-25 计划的关系

本文是 V13 的后续修订，标记为 v13_r1_20261128。它调整执行顺序、增加明确的目标消融和解释边界，不要求清空旧实验或重建项目。

### 保留

- 原数据角色、来源分组、合法观察、已获取/已交付区分。
- 终端 Reader、γ=1、完整 continuation、MuSiQue companion/native scorer。
- GTE306M 骨干、共享粒度编码、四头均值部署、现有成本单位。
- 原 DQ/PQ-U/PQ-A/QR 的已登记配置和结果身份。
- 共同 2k、固定池 6k、各自策略 12k/24k 的解释区分。
- 已有数据账本、模型注册、恢复能力、评价工具和确认库。

### 修改或补充

- 项目采集不再以 REF 恰好达到 10,000 updates 为科学前提。
- 对现有 2k 模型立即分解过读，不等待尚未完成的 6k。
- 增加 TIE-U 与 NET-U，并控制 pair 标量系数总量的变化。
- 原 PQ-A 作为冻结旧采样方案继续完成一次 6k；新采样改进单独版本化。
- 严格 R3 对照只报告受限菜单的部署后果；纯粒度分析增加共同动作支持。
- 进入 12k/24k 的方法数量由证据收敛，不默认所有新目标与采样器全组合。

**旧协议原样保留为对照。任何新目标、候选集合、续跑策略或采样更新频率都有新方法身份，不能中途替换后继续连接成同一条学习曲线。**

## 3. 本轮研究问题

| 编号 | 问题 | 可支持结论的比较 |
| --- | --- | --- |
| RQ1 | 真实结果训练能否学会较好的读取/停止？ | DQ/PQ 与冻结 GTE、B1 的自然任务与成本比较 |
| RQ2 | 平局监督或净效用目标能否改善控制？ | 相同反馈、同骨干、同曝光下 PQ、TIE-U、NET-U |
| RQ3 | 主动反馈是否比均匀反馈更有效？ | 原 MECH-A/MECH-U 的共同池 6k，以及独立采集重复 |
| RQ4 | 当前失败有多少来自候选不可达？ | 同协议下候选可达诊断；另设全方法一致的 16/32 扩展 |
| RQ5 | 收益是否抵消控制器成本并迁移？ | 同期完整任务、未训练预算、最终新鲜组、实际时延与资源 |

这是一份基于已观测问题制定的开发计划。新目标不能追认成旧实验的预注册内容。新的自然评价、选择与确认在执行前登记具体模型和规则即可，不再建立第二套审计系统。

## 4. P0：解除串行阻塞，同时保持真实资源边界

### 4.1 已定位的代码

tools/schedule_memory_control_v13_initial.py::advance() 当前在 S1 完成且 REF optimizer_updates==10000 时放行全部单元，否则 independent_fit 只放行 fit。QR 和 PQ 入口分别等待自己的 phase。[S8]

这项研究顺序应与资源是否可运行分离。修改目标是：

> S1、warm、公共协议和所需 checkpoint 具备后，项目工作单元可以在分配的资源窗口运行；REF 完整曲线继续独立完成。

### 4.2 最小实现

复用已有 v13_phase 的工作单元、串行 lease、draining 和现有进程恢复：

1. 接手时读取当前进程、phase owner 与最新产物一次，连接已运行作业。
2. 把“方法可执行条件”改为该方法所需真实数据和模型已存在；将 REF 完训留作 REF 自身完成条件。
3. 在完整 episode、完整 optimizer window 或已有恢复边界交接资源，先关闭当前单元，再放行下一单元。
4. 分时安排 PQ 均匀反馈、PQ 主动反馈、QR 在线、模型拟合、自然评价和 REF。
5. 每个约定窗口结束时检查下一个研究产物是否产生，避免长期只反复核验同一恢复点。

不得写入虚假的 REF 完成收据或 parallel_authorized，不以改权限标志解决顺序问题。直接改 phase 文件会被原 advance 循环覆盖，必须修改并交接实际 owner。已有活动作业不得因丢失终端句柄而重复启动。

原生 REF 训练不经过 v13_phase 的工作单元锁。轮转 owner 必须先在安全边界暂停或退出本任务实际拥有的 REF，再放行主实验；仅移除 10,000 条件并开放全部单元，不会自动停止 REF，也不等于完成资源交接。

### 4.3 两张 A100 的资源口径

用户可用训练资源是 2×A100 40GB。公开运行报告另使用既有 GPU0/1 Reader 服务、GPU2/3 训练。执行时必须明确实际边界：

- 若是两张训练卡加已有 Reader 服务：记录外部 Reader 使用量，部署总成本不省略它。
- 若整个任务仅能占用两张物理卡且 Reader 需要 TP2：采集与训练分时，仅在已有权限范围内释放/恢复本任务模型；暂停进程不等于释放显存。共享 Reader 常驻导致没有拟合空间时，采集控制可先用 CPU，但 GPU 拟合仍需真实可用的服务窗口；不能自行暂停或重启共享服务。
- 保持串行模式即可修复研究依赖，不默认增加同时活跃的 GPU。
- 只操作本任务拥有的作业，不终止共享服务器上的其他服务。

持久空间不足时，保留必要基础权重、当前恢复点和正式发布模型，使用已存在的归档方式。恢复验证已经完成的部分仅在代码或实际风险改变时复查，不再以重复恢复实验替代主反馈推进。

### 4.4 QR 的 6k 边界需要明确开发

现有 run_qrag_milai_after_warm.py 的 calls 接口只接受 12k/24k，不能编造该 wrapper 已支持 calls=6000。底层 qrag_milai_train.py 对 calls≥6000 使用 schedule_calls=24000；12k 是执行停止边界，优化与学习率 horizon 实际按 24k 规划。完整恢复点目前主要面向 12k。[S10]

首阶段要求：

- 保留真实 run 合同的 schedule_calls=24000、planned_updates 与优化配方；
- 复用完整 checkpoint 代码，增加 6k 中间暂停/恢复点；
- 保存在线/目标网络、优化器、实际 schedule_calls/planned_updates/更新步数、随机状态、轨迹/名单游标和已计反馈；不只保存部署权重，也不为恢复额外引入原实现没有的 scheduler 对象；
- 在完整任务与优化边界暂停，随后从相同训练状态继续到 12k；
- 参数化 qrag_resume.py::save_resume/restore_resume 中的 resume-12000.pt 和 binding.calls==12000，接入训练器 6k 完整 batch 边界后，才扩展 wrapper；
- 这项入口扩展标为待开发，不能宣称现有 wrapper 已支持，也不能把部署 actor 当作完整训练恢复点。

QR 中间恢复支持尚未完成时，先推进已有 DQ/PQ 的 6k；QR 列保持未完成。不要用 48 调用的 S0 结果代替正式 QR，也不要未登记就额外消耗到 12k。

## 5. P0：立即完成 2k 过读原因分解

### 5.1 优先复用已存在结果

先读 evidence-diagnostic/warm-11-sampler-signal-cuda.json 是否已有 overread_utility_error。若有，直接汇总。若没有，使用现有 diagnose_memory_control_v13_evidence.py score，对两份 warm checkpoint 重算，另存为事后开发诊断。[S9]

本步骤不调用 Reader，不产生新监督标签，不修改原预注册输出。

### 5.2 误差定义

对同状态 READ 与 HANDOFF，令 Δ 表示 READ 减 HANDOFF。质量 R 取 0–1 原生分；C 为已知首步加未来 token 代理成本；S=1912，λ₀=0.05：

\[
A=\Delta R-\lambda_0\Delta C/S.
\]

\[
\widehat A-A
=
(\Delta\widehat Q_R-\Delta R)
-
\lambda_0(\Delta\widehat C-\Delta C)/S.
\]

分别记录：

- 净收益预测误差；
- 质量增益预测误差；
- 成本低估贡献；
- 真正有益读取时的误停；
- 读取净负时的过读；
- 有限动作池 regret。

现有函数会在模型实际过读的子集上汇总。另对共同的全部可观测 72 个 before 报相同尺度误差，防止两个模型因选中不同错误子集而误解均值差。72 个状态属于 36 组，统计与展示保留原生组。

### 5.3 诊断驱动的后续选择

| 主要现象 | 优先实验 |
| --- | --- |
| 相对读取质量明显高估 | TIE-U；若仍存在，再比较只继承 S1 骨干、重置结果值头 |
| 相对未来成本明显低估 | 成本误差分布、尺度与读出；NET-U |
| 质量/成本分别尚可但动作差错误 | 同状态差值训练和选择校准 |
| 相同 wire 多次结果变化 | 区分观测噪声和模型误差，复用已有重复，不伪造确定标签 |
| 原始与语义替换输入表现几乎相同 | 集合条件利用诊断；先看反转机会分母 |

重置值头、成本专用损失和更多训练遍历都是条件实验，本轮不与新 pair 目标一起默认加入。

## 6. P1：两个最小目标修订

### 6.1 共同模型和目标单位

维持现有四头模型。每个对象一次编码输出各粒度的质量与未来成本，HANDOFF 与读取共同评分。Reader 冻结，在线输入只来自合法观察。

模型未来成本头已输出归一化值 \(\widehat c_f=\widehat C_f/S\)。部署读出为：

\[
\widehat U_h(x,a)
=
\widehat Q_{R,h}(x,a)
-
\lambda_0\left(\widehat c_{f,h}(x,a)+c_{\rm imm}(x,a)/S\right).
\]

Host 即时成本只加一次；不能把已归一的未来成本再次除以 S。

两新增目标只在同一已测完整续跑标签上比较。未知质量、未知成本独立保持 mask，未知值不是 0。

### 6.2 原对照保持不变

设 H 为现有 Huber/smooth-L1，D 为绝对质量和未来成本的原目标：

\[
L_{\rm DQ}=D
=
\operatorname{mean}_{a\in O_R}H(\widehat Q_R(a),R_a)
+0.1\operatorname{mean}_{a\in O_C}H(\widehat c_f(a),C_{f,a}/S).
\]

原 PQ：

\[
L_{\rm PQ}=D+
0.2\operatorname{mean}_{(a,b)\in P}
\left[
w_{ab}\,H(\Delta\widehat Q_R,\Delta R)
\right],
\qquad
w_{ab}=\min(1,|\Delta R|/0.05).
\]

已执行的 DQ/PQ 权重与曲线不覆盖、不重命名。

### 6.3 TIE-U：观测平局也参与质量差回归

新增质量差目标保留所有合格的已测比较，包括观测差为 0 的比较：

\[
L_{\rm TIE}=D+
0.2\kappa\operatorname{mean}_{(a,b)\in P^*}
H(\Delta\widehat Q_R,\Delta R).
\]

它将零差作为带噪声的回归观测，不把它变成“确定没有价值”的硬标签，不硬编码遇到平局就停止。

### 6.4 NET-U：在相同输入上学习净效用差

令：

\[
U_a=R_a-\lambda_0(c_{{\rm imm},a}+C_{f,a})/S.
\]

新增净效用差目标：

\[
L_{\rm NET}=D+
0.2\kappa\operatorname{mean}_{(a,b)\in P^*}
H(\Delta\widehat U,\Delta U).
\]

TIE-U 与 NET-U 共用 P*、κ、骨干、初始化、数据顺序、优化曝光及读出。两者只改变 pair 回归的目标轴。NET-U 没有同时增加排序、成功成本、单调约束等其他损失。

λ₀=0.05 是首轮冻结值。TIE/NET 的首轮比较不通过各自调 λ 获利。若后续改变 NET 的训练 λ，需由已有原始质量和成本重新计算目标并重新拟合；目标可重算不意味着旧 continuation 自动变成新策略价值。

### 6.5 控制 pair 系数总量变化

去除原效应权重会增加 pair 项总系数，改善可能只是训练强度变化。因此主消融使用整轮 TRAIN 的系数匹配。

对实际训练 root 权重 \(\omega_r\)，定义：

\[
M(w)=
\sum_{r:|P_r^*|>0}\omega_r
\frac{1}{|P_r^*|}
\sum_{p\in P_r^*}w_p,
\qquad
\kappa=M(w_{\rm old})/M(1).
\]

无合格 pair 的 root 对 pair 项贡献为 0。κ只从该轮冻结 TRAIN 和实际来源/原生组权重计算一次；warm 与新增 4k 阶段分别计算，TIE/NET 共享。不能逐 root 匹配，否则全平局 root 仍会被赋零权重。

若 M(1)=0，即整轮没有共同有效 pair，则不计算 κ、不执行 pair 项，并报告该轮无法识别配对目标效应；绝对目标按既有独立 mask 继续。不能以除零、默认伪标签或任意 κ 掩盖没有监督支持的事实。

该方法匹配标量系数总量，不匹配梯度方向、梯度范数或裁剪后的参数影响。报告 κ、有效 pair 数与实际梯度概况。若出现正结果且需要更细归因，再加一个预先固定的强度对照；首轮不展开 α 大网格。

若某新轮全部观测质量差为零而原 pair 总系数为零，该轮标记为无可匹配的非零参考；采用显式另立的固定系数实验，不能把它与原系数匹配消融混称。

### 6.6 mask 的公平性

先核对质量有效 pair 集 P_Q 与质量及成本共同有效集 P_QC。

- 若两集合相同，新增 TIE/NET 自然使用相同 pair 支持。
- 若不同，TIE/NET 主比较统一使用 P*=P_QC；绝对目标仍保留各自独立可观测动作。
- 要单独归因 PQ→TIE 的权重变化时，增加同 P* 的原 PQ 控制或明确结论同时包含 mask 差异。

新目标均不利用未执行动作、隐藏 gold、确认数据或另一任务的不可见状态。

## 7. 拟合协议：复用初始化，严格匹配曝光

| 参数 | 首轮设置 |
| --- | --- |
| backbone | 已有 GTE-reranker 306M |
| 主 seed | 11 |
| S1 parent | 已完成的 seed11 S1 |
| dtype | BF16 计算，沿用当前参数/Adam 设置 |
| effective batch | 32 个 root |
| object batch | 8，沿用当前动态分块 |
| input limit | 沿用 2,048-token 合法序列化 |
| lr | 1e-5 |
| epochs per outcome stage | 3 |
| weight decay / clip | 0.01 / 1.0 |
| source/group weighting | 原结果训练配方 |
| quality/cost coefficients | 1.0 / 0.1 |
| pair coefficient | 0.2，新增目标再乘 κ |
| cost scale / λ₀ | 1912 / 0.05 |

### 7.1 warm

TIE-U 与 NET-U 各从同一 S1 parent 出发，使用相同 550 个 warm root，各三遍。DQ/PQ 的已完成对应配置继续作为旧结果，不为方便重新调参。

先在已有 72-before 诊断上读取错误方向；本轮预算中的自然任务评价安排在 6k，warm 不另发 Reader。若单独增加 2k TIE/NET 的 DEV150 评价，需另外列出最多 300 次请求，不能暗含在首轮 1,200 次中。不得用这一小诊断挑很多 epoch、λ 或模型后直接宣布创新有效。

### 7.2 6k

原 V13 的 DQ、PQ-U 使用原均匀臂新增 4k 包；TIE-U、NET-U 复用同一新增包：

- DQ 从 DQ warm 继续；
- PQ-U 从原 paired warm 继续；
- TIE-U 从其 tie warm 继续；
- NET-U 从其 net warm 继续；
- 各自在新增包上三遍，保留相同训练曝光。

不能只给新方法把全部 6k 数据再训练三遍，使共同 warm 获得双倍曝光。需要研究 replay 时，对所有比较方法统一单列。

### 7.3 S1 不重新铺开

已有 seeds 29、47 的 S1 用于后续入选方法重复。S1 的来源裁剪系数与 acquired-only 覆盖不足属于已知诊断，不在本轮同时重写 S1 采样、损失和输入。

仅当过读分解和自然任务结果指向初始化偏差时，追加“保留骨干、重置结果值头”的同数据对照。该实验需从初始化开始匹配曝光，不能只对表现不佳的单臂临时重置。

## 8. 原 V13 的 6k 主比较必须完成

| 方法 | 6k 数据来源 | 该比较回答什么 |
| --- | --- | --- |
| QR | 自身原生终局在线反馈 | 成熟 PQN 适配表现 |
| DQ | warm＋均匀新增 4k | 直接终局训练 |
| PQ-U | 同 DQ 的反馈 | 原质量配对目标作用 |
| PQ-A | warm＋原结构化新增 4k | 原采样规则在共同池的作用 |
| TIE-U | 同 DQ 的反馈 | 观测平局质量差监督 |
| NET-U | 同 TIE-U 的反馈 | 净效用差目标 |
| B1 | 无新控制训练 | 强规则基线 |
| Frozen GTE | 无新控制训练 | 预训练相关性基线 |

PQ-U/PQ-A 的机制比较继续固定共同 TRAIN 池、π₀、预算、动作生成规则、warm parent 和来源组上限。正式采样不得读取 DEV 标签。

原实现的 2k→6k 整段使用冻结 warm sampler，直到新增 4k 完成再拟合。报告明确这是固定采样模型的批式采集；不能称已实现逐批自适应主动学习。

新 TIE/NET 对旧均匀反馈的拟合，是同数据目标实验。即使把新模型拟合到旧 PQ-A 包，也不能宣称完成了新目标驱动的主动采样；后者需要用新模型实际选包并执行，另立方法版本。

## 9. 主动采样的后续探索

先完成原 MECH-U/MECH-A 6k，不依据 72 个已暴露状态直接宣布主动采样失败。

### 9.1 立即增加的读出

使用现有记录，不新增 Reader：

- 错误状态中有正采样分的比例；
- 正分覆盖的有限池 regret 比例；
- 全部头共同判断错误的数量；
- 质量平局、读取更贵类型的覆盖；
- 主动分支、强制随机、全零回退各自的实际反馈比例；
- 未选候选计算与包定价带来的控制器成本。

分歧只作启发，不称置信区间或校准后验。原位于 TUNE 的诊断用于方法开发，不能把其具体任务身份送回采样器。

### 9.2 条件探索，最多先选一项

**候选 A：独立拟合分歧。** 使用已有 seeds 11/29/47 的 S1，分别在同一 warm 上拟合相同目标。先比较它们是否比共享头覆盖更多错误。该拟合不增加标签成本，但真实计算和三个模型前向开销要记录。若没有覆盖改善，不进入新采集。

**候选 B：采样模型分批更新。** 在共同 π₀ 与固定池不变时，每累计 1k 新反馈更新一次采样模型；均匀和主动臂使用相同更新次数、root 曝光和最终拟合规则。所有标签仍属于 π₀。不能同时改变目标、模型容量和采样包。该方案需要新的采集臂。

**候选 C：与分歧无关的覆盖分层。** 从合法状态构建 READ/HANDOFF、同对象升级、跨对象竞争等比较族，按预定配额保障停止比较覆盖。选样不能依赖候选的未知真实质量，也不能用 TUNE 错误名单定向抽 TRAIN。

新采样器首先与均匀以及原 PQ-A 比较。准备算法贡献结论时再实施已登记的 High-uncertainty/Generic EVSI-style 对照。新采集、噪声校准与评价全部另列预算。

## 10. 候选召回与粒度实验

### 10.1 候选扩展分成三个层次

1. **离线可达诊断**：8/16/32 候选的完整证据可达性；已有诊断可复用，Reader 新增为 0。
2. **零额外训练的部署扩展**：固定已有模型，统一扩所有候选方法的可见对象与动作，测实际自然任务及成本。它是协议迁移，不能改名成原 8 候选主结果。
3. **扩展协议重训**：只有部署结果显示空间，才按新候选环境重新采集完整 continuation。原 8 候选 Q 标签不能仅修改候选数后复制使用。

采用统一 16 候选作为首个扩展。若 Persona 在 32 候选仍缺证据，优先研究检索查询、索引单位或分层导航；不能假设增加精排容量可以选出候选库不存在的材料。

可探索的后续动作是按缺口扩候选或刷新检索。这属于新环境/新动作，所有主要对照必须有同等权限，重新记录动作与成本。首轮不加入无限检索或多智能体搜索。

### 10.2 公平的粒度对照

严格 R3 在 MuSiQue 首菜单只剩 HANDOFF，保留其受限部署结果，但不作为纯粒度贡献。

增加两个明确对照：

- **最低可用粒度**：每个可读对象采用最低合法级别，所有对象保留。
- **最高可用粒度**：每个对象采用最高合法级别，无 R3 时使用该对象最高实际级别，所有对象保留。

两者都保留 HANDOFF，使用相同预算、候选与停止模型。另在各路径真实具有两档选择的对象上报告粒度比较的机会数；该条件分层是诊断，不能取代全任务主结果。

R2/R3 首步不同而终态请求相同的分支要单列。对相同完整请求复用回复时，不能把复用次数当成新的独立实验。固定 R2 已经是强对照时，应允许最终方案简化为固定 R2＋学习读取/停止。

## 11. 数据角色与原生评分

### 11.1 当前资产

| 来源 | 当前 TRAIN 任务 | 当前 TRAIN 组 | fresh 任务 / 组 |
| --- | ---: | ---: | ---: |
| MuSiQue-Full | 39,848 | 19,924 pairs | 502 / 251 |
| QASPER | 2,593 | 888 papers | 569 / 160 |
| PersonaMem-v2 | 1,460 | 65 personas | 4,994 / 199 |
| 合计 | 43,901 | 按来源原生组解释 | 6,065 / 610 |

S1 有弱标签的实际覆盖少于全部 TRAIN 任务；不要将处理库存与有效监督数量混为一谈。上述数字来自公开报告，执行接手时从现有运行数据读取当前版本，不重新制作全库。[S1,S7]

### 11.2 使用规则

- TRAIN：真实拟合、采样、成本尺度、κ 计算、采样噪声估计。
- TUNE/DEV：已有自然 150/605 队列、72-before 诊断及方法选择。
- CALIBRATION：在方法族冻结后使用相同有限 λ 机会。
- CONFIRM_FRESH：仅用于最终冻结的比较；库存检查不读取答案做选择。

继续使用现有原生组、角色表、run id 和 ledger。不新增内容哈希、第二套数据库或重复审批。

### 11.3 MuSiQue-Full

保持原生 pair 门控质量，训练分支的 companion 使用同一冻结 continuation 和协议独立执行。当前任务控制器不可见 companion 内容或结果。

改变策略、预算、候选或 Reader 协议后，重新判定 companion/终端结果是否兼容。最终部署各方法独立运行 pair 的两个成员再评分。只报告可答题 F1 会遗漏停止和充分性判断。

### 11.4 弱标签与真实结果

弱证据只用于已有初始化、支持诊断与合法示范。它不能替代实际 Reader 结果。

质量平局是一次观测，不等于期望质量差确为零；完全相同 wire 的复用与独立再次请求分别计数。已知确定性成本保留，基础设施失败的未知质量不填 0。原生有效但答错的输出按原指标计分。

## 12. 自然评价、噪声与机制归因

### 12.1 第一张主结果表

第一阶段在相同自然 DEV150、54 个原生组上，评价原四学习方法、TIE-U、NET-U、B1 与 Frozen GTE。

| 必报字段 | 说明 |
| --- | --- |
| 原生质量 | Mu pair、QASPER、Persona 分别报告及三源宏平均 |
| 停止与读取 | HANDOFF 时点、读数、升级数、预算用量 |
| Reader 输入/输出 | 总量、每任务分布、实际计费/失败/复用 |
| 控制器 | 加载、前向 GPU-ms、对象数、输入长度 |
| 端到端 | 含加载与稳态两种口径、p50/p95、同期窗口 |
| 监督量 | 累计反馈曝光、物理新请求、不同 root/原生组 |
| 训练成本 | S1 前缀、结果拟合、选样计算分别记录 |
| 诊断 | 72-before 的误停、过读、有限池 regret、误差分解 |

150 题开发曲线是筛选与诊断，不能把小点差作为独立确认。两候选接近时标为未分辨，在完整 TUNE605 上对少数候选进一步比较。

### 12.2 同期运行

使用已有窗口执行与 Reader lease，在同一任务块内轮换各臂顺序。保持 Reader、解码配置、候选协议和预算相同，记录原生响应。

共享服务存在时段负载变化，应报告单次窗口的条件性。模型加载是否计入由部署情景决定，两种口径都保留，不在看完结果后选更好看的那一项。

训练反馈可复用兼容请求，但旧运行时延不能复制成新时段的实测时延。为了本轮直接比较实际效率，预算已包含 B1 与冻结 GTE 的同期复测。

同请求同 seed 并不保证 Reader 返回相同；已有重复可用于敏感性分析。新增重复只针对明确的噪声估计需求，费用单列，不把同一已付结果复制后当重复实验。

### 12.3 机制比较与完整方法比较分开

- PQ-A vs PQ-U 的 6k：共同池、共同 π₀，主要解释采样规则。
- TIE-U vs NET-U：相同均匀结果包，主要解释 pair 目标轴。
- PQ vs TIE：结合 mask 与 κ，解释监督权重变化；不能称梯度完全等强。
- 12k/24k 各方法使用自己策略访问状态：解释完整训练流程，不再单独归因 loss 或采样器。
- 新候选集合、不同粒度菜单：单列环境协议与共同动作支持。

## 13. 反馈预算与真实资源总账

### 13.1 第一阶段的新增额度

| 项目 | 新增训练反馈上限 | 新增评价上限 |
| --- | ---: | ---: |
| PQ-U：2k→6k | 4,000 | 150 |
| PQ-A：2k→6k | 4,000 | 150 |
| QR：正式 0→6k | 6,000 | 150 |
| DQ：共享均匀包 | 0 | 150 |
| TIE-U：共享 warm/均匀包 | 0 | 150 |
| NET-U：共享 warm/均匀包 | 0 | 150 |
| B1 同期复测 | 0 | 150 |
| Frozen GTE 同期复测 | 0 | 150 |
| **合计** | **14,000** | **1,200** |

QR 的 48 次是 S0，不直接抵扣正式 6k；共同 warm 已有 2,000 次，不再另造一份。

| 执行范围 | 新增总上限 | 以 5,104 为起点的计划累计上限 |
| --- | ---: | ---: |
| 原四方法 6k 闭合 | 14,600 | 19,704 |
| 加两个新目标自然评价 | 14,900 | 20,004 |
| 加同期 B1/GTE 复测，推荐范围 | **15,200** | **20,304** |

这些是成功按阶段闭合所用的费用上限设计，不是必须消费的目标。companion、付费失败和重试占用对应额度。若失败使完整产出不足，报告缺口与已付成本，不将失败删除后继续把同一额度反复补满。

臂内曝光和物理新增请求分别记录：跨臂兼容复用会减少项目实际请求，但每个方法得到的监督量仍计入曝光。原始费用已付在哪个阶段，就保留在哪个阶段。

执行前若服务器已经比公开快照更先进，以现有账本替换 5,104 起点并扣除已完成工作，禁止重复启动已关闭实验。

### 13.2 后续预算按入选路线计算

6k 后默认保留：

1. 一个研发候选；
2. 一个最强可训练对照；
3. 必要时保留 QR 作为独立方法基线。

若两条主路线各推进 6k→12k，新增训练反馈上限为 12,000；QR 若额外推进，同阶段另加最多 6,000。12k→24k 对两条主路线再增加最多 24,000；QR 另列。每个自然评价、校准、重复及新采样臂均另计。

对于仍想解释单独 loss 的后续实验，可以继续在相同冻结采集包上重拟合，不额外造标签；它与各自策略在线实验分别报告。

不再把原先 72k 当作必须全量执行的任务。若保留旧主动采样的稳定性主张，按原 S4 方案补两个独立采集种子：总臂内曝光最多 48k，两个种子各自共享 warm 后，物理新训练请求上限为 44k，评价另列。旧 11-25 文档的 48k 是保守额外上限；本轮使用已经落实的共享 warm 口径。[S5]

若改成新目标或新采样器，独立重复必须针对实际最终方法，不用旧 PQ-A 的重复替代。

### 13.3 时间估计

先读取当前吞吐，使用：

\[
T_{\rm collect}\approx N_{\rm new\ calls}/r_{\rm sustained},
\qquad
T_{\rm fit}\approx N_{\rm updates}t_{\rm update}+T_{\rm load/save}.
\]

14,000 次反馈在持续 0.5 次/秒时约 7.8 小时，在 1 次/秒时约 3.9 小时；这只是算术示例，不含模型控制、排队、阶段轮转和失败。不得据初期快照保证真实完工时间。

记录 active GPU 时间、资源驻留、排队和墙钟，分别说明。训练成本代理是 token 单位，不能自动等同于实际 GPU-seconds、价格或端到端延迟。

## 14. 推荐执行节奏

以下是工程安排，按真实资源窗口调整；无需等待所有阶段文档写完才开始已经准备好的工作。

| 顺序 | 任务 | 建议完成窗口 | 退出产物 |
| --- | --- | --- | --- |
| A | 接手当前作业、读 2k 误差、修调度依赖 | 第 1 个工作日 | 已接续作业、错误分解、实际下一工作单元 |
| B | 实现 TIE/NET 和 QR 6k 完整恢复 | 第 1–2 个工作日 | 受影响代码、必要验证、真实配置 |
| C | 推进原 uniform/active/QR 6k，复用数据拟合新目标 | 第 2–4 个工作日 | 实际反馈包与六份学习模型 |
| D | 同期 DEV150 主表与原生组比较 | 模型关闭后的首个评价窗口 | 首张完整主表、过读/成本结论 |
| E | 少量候选进入 TUNE605，收敛 12k | 依据 D 的结果安排 | 冻结后续方法与明确预算 |
| F | 24k、必要重复、独立确认 | 依据实际学习曲线安排 | 最终证据与限制 |

REF 在上述阶段间轮转继续，保持原训练合同。原版完整结果发布独立完成状态；不反过来阻塞项目已准备的工作。

连续一个可用工作窗口没有新增反馈或拟合进度时，应检查 phase owner、Reader 等待、可恢复状态或真实资源冲突，并报告具体阻塞。不要用继续添加报告、恢复演示或预登记字段替代推进。

## 15. 开发改动与完成条件

下表 tools 路径相对 MiLAi-Lab；methods 和 runners 路径相对 MiLAi-Lab/src/milai_lab。新增接口属于待开发规格。

| 工作包 | 实际修改位置 | 完成条件 |
| --- | --- | --- |
| WP0 资源轮转 | tools/schedule_memory_control_v13_initial.py；runners/v13_phase.py | REF 未到 10k 时，已准备的项目单元能在真实窗口运行；旧 owner 不再覆盖；在途 Reader 安全关闭 |
| WP0b QR 中间恢复 | runners/qrag_milai_train.py；runners/qrag_resume.py；tools/run_qrag_milai_after_warm.py | 6k 完整恢复保持实际 24k 优化 horizon，不重复付费，不丢 TD/名单位置 |
| WP1 过读诊断 | tools/diagnose_memory_control_v13_evidence.py；现有 JSON 读出 | 2k 两模型的 eU/eQ/eC 和共同分母已读出，无新 Reader |
| WP2 新目标 | methods/pretrained_objective.py::root_loss | 原模式不变；TIE/NET 的 mask、κ、单位与梯度正确 |
| WP3 目标派发 | runners/pretrained_control_train.py::TrainingRoots/fit_locked/CLI | 新目标真实得到 pair 权重；合同写明模式、κ、λ、数据阶段 |
| WP4 实验编排 | tools/run_memory_control_v13_rounds.py 的 fit 与方法清单 | 旧四方法与新两目标分别命名、共用正确数据、匹配曝光 |
| WP5 同期主表 | 已有 evaluate/report/deployment 工具 | 8 个部署配置同队列、同窗口协议，质量/实际成本均可比较 |
| WP6 条件扩展 | 原候选/粒度配置与读取运行器 | 所有对照同权限；新协议不复用不兼容 Q 标签 |
| WP7 最终收尾 | repeat/confirm 现有入口、docs 和少量配置 | 少量入选方法、真实重复、完整确认与结论 |

特别检查当前训练器中的：

~~~python
pair_weight = 0.2 if objective == "paired" else 0.0
~~~

扩展目标时同步修改这类派发与报告计数，否则新模式可能静默使用零 pair 权重。不能只在 root_loss 新增分支就宣称目标已经生效。

轮次编排也需要显式映射：当前两处使用 objective="direct" if method=="DQ" else "paired"，数据池使用 pools["PQ-U" if method=="DQ" else method]。新增方法必须同时建立 method→objective 与 method→data_pool 映射；TIE-U、NET-U 都读取 PQ-U 的均匀反馈，warm_models 缓存键区分各自目标。否则可能静默复用原 paired warm，或访问不存在的新方法数据池。

现有 pretrained_checkpoint 部署后端可复用，无需新模型结构、第二个服务层或重新实现记忆运行器。

代码在基于当前已核实 V13 的独立工作分支推进，建议名称 feat/memory-control-v13-r1-20261128。接手时读取本机有效 AGENTS/README，保留已有变更，遵守 Product/Lab 边界；本计划不授权修改产品权限、共享服务或其他研究目录。

## 16. 必要验证与停止扩测原则

只增加与本次变更直接相关的验证：

1. **平局梯度**：ΔR=0 且预测质量差非零时，TIE 的 pair 梯度非零，方向推动质量差靠近观测；原 PQ 行为保持。
2. **单位与 λ=0**：相同 mask 下，NET 在 λ=0 时退化为 TIE；S 只除一次；即时成本正确进入预测与标签。
3. **未知掩码**：缺质量/缺成本不能变成净效用负例，独立绝对监督继续使用其已知部分。
4. **κ 与归一**：整轮加权系数匹配正确；全平局 root 不因逐 root 匹配被丢弃；不声称梯度范数一致。
5. **目标派发与真实更新**：新增模式在真实批次确实启用 pair 项，骨干与值头进入优化器，原 DQ/PQ 配置仍能复现其目标语义。
6. **QR 6k 恢复**：在小规模真实边界上验证完整状态和下一工作单元，无重复费用；保留 24k 调度合同。
7. **阶段交接**：REF 暂停/恢复与 Reader 在途请求正确，未伪造完成或新增并行授权。
8. **评价配置**：旧标签没有被改 continuation；候选和粒度变更不会混入原主曲线。

现有重载、合法视图、MuSiQue pair、完整 continuation 验证在对应实现未变时复用。无需再次进行长时间逐张量恢复演示；一次有意义的验证通过后进入正式训练。

现有 V13 分支尚无 PR，因此未触发相应托管 CI。代码和必要验证形成具体结果后按项目既有授权整理 PR 与现有检查；合并不是实验启动前置。测试通过只说明相应工程行为，不代表算法有效。

## 17. 已存在的命令与待开发接口

### 17.1 已存在：2k 误差分解

下面命令形式已经由当前 argparse 与已公开路径核对；本文未在服务器执行。先检查目标结果是否已有字段，再运行需要的那份前向。

~~~bash
MILAI_R=/cra/milai-experiments/v13-qrag
CUDA_VISIBLE_DEVICES='' PYTHONPATH=src python tools/diagnose_memory_control_v13_evidence.py \
  --output "$MILAI_R/evidence-diagnostic" score \
  --checkpoint "$MILAI_R/weights/round-models/a11-f11-warm-paired/checkpoint" \
  --device cpu --utility-lambda 0.05 --require-matched-continuation \
  --result "$MILAI_R/evidence-diagnostic/warm-11-paired-error-split-r1-development.json"
~~~

Direct 使用对应 warm-direct checkpoint 和不同输出文件名。实际 Python 解释器沿用服务器已验证的 V13 环境；不要为执行一条诊断重建全部环境。

### 17.2 已存在：GTE 主流程 6k 边界

run_memory_control_v13_rounds.py 已支持 until=6000。实际启动前需要接续既有进程并完成 WP0 owner 交接，不能对相同实验目录重复启动第二个训练者。

~~~bash
MILAI_R=/cra/milai-experiments/v13-qrag
CUDA_VISIBLE_DEVICES="${MILAI_CTRL_GPU:?请先从现有owner设置控制器GPU}" \
PYTHONPATH=src python tools/run_memory_control_v13_rounds.py \
  --config configs/memory_control_v13/feedback.json \
  --root "$MILAI_R" \
  --weights "$MILAI_R/weights/round-models" \
  --s1 "$MILAI_R/weights/s1/checkpoint" \
  --curve "$MILAI_R/rosters/curve-2048.json" \
  --until 6000
~~~

MILAI_CTRL_GPU 必须来自现有 owner 已分配的训练设备，不默认使用卡 0 或硬编码其他设备。路径基于已报告的持久输出；若实际运行合同绑定的是现存别名，沿用其身份，不为统一字符串迁移已运行目录。

### 17.3 待开发

- TIE/NET 的 objective 名称、κ 计算与 CLI。
- QR wrapper 的 6k 停止与完整恢复参数。
- 旧/新方法同期窗口清单及目标比较报告。
- 若入选，新的采样器与候选扩展协议。

文档中的下节 YAML 是实现规格。完成代码后由 Codex 输出经过真实调用验证的命令；不能将规格字段假装成当前已经存在的可运行入口。

## 18. 建议配置规格

~~~yaml
experiment:
  family: memory_control_v13_r1
  base_commit: 4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c
  fit_seed: 11
  acquisition_seed: 11
  preserve_original_v13_arms: true

resource:
  mode: serial_windows
  reference_completion_is_core_prerequisite: false
  owner_handoff_required: true
  reader_service_scope: record_actual_existing_service

environment:
  inherit: original_v13
  retrieval_candidates: 32
  scored_objects: 8
  memory_budget_tokens: 2048
  max_operations: 6
  continuation: full_episode
  reward: native_terminal
  discount_gamma: 1.0

model:
  inherit: existing_gte_306m
  train_backbone: true
  bootstrap_heads: 4
  deployment_readout: mean_net_utility
  shared_object_encoding: true

training:
  objective: utility_pair_matched_mass
  initialize_warm_from: completed_s1_seed11
  warm_feedback: existing_shared_2000
  mechanism_feedback: existing_uniform_new_4000
  epochs_per_stage: 3
  root_batch: 32
  object_batch: 8
  learning_rate: 0.00001
  absolute_quality_weight: 1.0
  future_cost_weight: 0.1
  pair_weight: 0.2
  pair_mask: quality_and_cost_observed
  pair_coefficient_normalizer: stage_train_weighted_mass
  utility_lambda: 0.05
  cost_scale: 1912
  outcome_stage_targets: retain_frozen_continuation_identity

qrag:
  preserve_actual_schedule_calls: 24000
  intermediate_pause_feedback: 6000
  complete_optimizer_resume: required_new_implementation

evaluation:
  first_population: existing_natural_dev150
  original_methods: [qr, dq, pq_uniform, pq_active]
  new_objectives: [tie_uniform, net_uniform]
  contemporaneous_baselines: [b1, frozen_gte]
  paired_unit: native_group
  record_reader_noise: true
  include_controller_and_loading_cost: true

budget:
  new_core_feedback_cap: 14000
  first_evaluation_cap: 1200
  starting_reported_project_calls: 5104
  continuation_budget: choose_after_development_evidence
~~~

该文件规范不改官方 source 标签，不改变现有 Reader 配置身份。部署接口继续使用现有 backend。

## 19. 结果选择与验收

### 19.1 第一阶段完成条件

必须交付：

- 原 DQ/PQ-U/PQ-A/QR 的实际 6k 状态与可比较结果，未完成项明确列出原因；
- TIE/NET 在同数据上的实际训练与自然 DEV 读出；
- 2k 与实际 6k 的停止/过读及误差分解；
- 新增反馈、评价、GPU 和等待费用；
- 入选下一阶段的方法及理由。

54 次更新、loss 下降、更多测试、更多恢复验证均不是任务收益验收条件。

### 19.2 6k 后的研发选择

先比较来源分层质量、成本及误差方向，再在少量候选上读取完整 TUNE605。

1. 若 TIE/NET 只改善已曝光 72-before，却不改善自然任务或其质量—成本关系，不宣布目标有效。
2. 若减少过读但增加明显误停，继续查看多跳与不可答子类，不仅优化动作准确率。
3. 若同质量下成本改善，选择较简单、稳定的目标推进。
4. 若所有新目标均不优于 DQ，继续 DQ，不强行保留 pair 创新。
5. 若采样未改善反馈效率，后续使用均匀采样；仍可研究停止或召回贡献。
6. 若 6k 不确定但真实任务曲线在改善，可推进预定 12k，不因小样本点差过早淘汰。

入选不等于确认成功。开发选择允许利用已暴露数据，最终主张由冻结后的独立评价支持。

### 19.3 统计与工程目标

保留三来源原生宏质量。以 Mu pair、QASPER paper、Persona 为配对重采样单位，不能把 150 题视为 150 个独立组。

最终建议维持两项主比较：

- 最终方法对开发期选定的最强同骨干对照；
- 最终方法对开发期选定的最强实际基线。

工程目标仍为质量退化不超过 1 个百分点、实际总成本节省超过 15%；这是待检验目标。固定 token 代理不能代替完整实际成本。若完整共同成本单位无法覆盖 Reader、控制器、检索和预处理，分别报告各项，工程总成本结论保留未证实。

现有 confirmation 工具已实现来源分层、原生组、功效规划、共同方法去重、Holm 两主检验以及缺测范围，继续复用。[S7] 修改正式主张时在确认执行前更新注册，不能在看完 fresh 结果后切换标准。

### 19.4 seed 与 Reader 随机性

- fit seeds 11/29/47：相同数据下的优化随机性。
- acquisition seeds：各自采集的状态/反馈变化，费用单列。
- Reader 重复：相同/不同解码 seed 及真实 provider 请求区分。

三份 S1 完成不等于三种子最终收益；同一份反馈重复拟合不等于主动采样稳定性。

## 20. 最终确认与后续模型

610 组、6,065 题的 fresh 库已经存在。先冻结方法与 TUNE 选择，使用现有 register/dispatch/readout；无需再次重建或重复扫描整套历史。

保留现有未暴露组范围说明：检查覆盖本项目可访问历史，不声称排除了未知预训练语料或其他人的运行。

最终确认容量以真实注册方法数、完整原生组和实际预算计算。若所有 6,065 题运行四个独立部署，首调用容量为 24,260；这是条件算术，不是本轮已经计划全部执行。

Qwen0.6B 仅在 GTE 的误差分析显示表示/容量限制、且目标与候选问题已被区分后使用。ModernBERT149M 蒸馏仅在教师策略有任务收益后开展。首轮不同时展开更多骨干、PPO/GRPO、写入/遗忘与复杂树搜索。

## 21. 创新主张与反证

本轮可探索的贡献是：以真实终局效果训练集合条件下的记忆读取/停止，并在同反馈预算与实际部署成本下证明改进。

| 可能贡献 | 需要的证据 | 不足以支持的结果 |
| --- | --- | --- |
| 停止收益学习 | 同骨干自然任务质量/成本改善，误停与过读均解释 | 只有训练 loss 或已暴露诊断改善 |
| 平局/净效用配对目标 | 同数据、mask、曝光与系数控制下胜出 | 换目标同时换数据量/λ/模型 |
| 集合条件利用 | 真实条件收益变化与模型响应，完整任务收益 | 单纯 attention 热图或输入含证据字段 |
| 反馈采样效率 | 等费用学习曲线、独立采集、必要通用对照 | 四头分歧本身、训练集误差 |
| 多粒度控制 | 共同对象可用性下超越固定粒度 | Mu 严格 R3 只剩 HANDOFF 的差值 |
| 推理效率 | 含控制器的实际资源与时延改善 | 仅 Reader token 减少 |

质量差、成本敏感目标、主动探测和多粒度本身都有相关既有研究。仅把它们组合起来不能预先宣称首创。新意需来自明确机制与受控证据；若只有工程收益，就按有效工程方法交付。

可能的理论说明限于明确假设：对同一冻结 continuation 的候选动作，若净效用估计有统一误差界，贪心选择可得到相应局部 regret 界。验证集平均误差、bootstrap 分歧或少量 seed 不能自动推出统一界，也不能把这个基本性质作为新的理论发现。

## 22. 失败后的具体转向

| 观测 | 后续动作 |
| --- | --- |
| 资源窗口持续不给主采集 | 修复实际 owner/资源安排，先取得可运行的有限阶段 |
| 2k 质量高估占主导 | TIE/NET 后仍存在，再测试值头初始化；不直接扩大量级模型 |
| 相对成本低估占主导 | 检查单位、拟合尾部与成本差；同时报告 token 代理局限 |
| 新目标不优于 DQ | 保留 DQ，删除目标创新主张 |
| 主动不优于 Uniform | 保留随机采集，避免继续将大预算押在分歧分数 |
| 16/32 候选明显改善可达与任务 | 单列候选协议重训或动态扩候选 |
| 32 候选仍缺必要材料 | 修复检索/索引/导航，控制器继续用可达子集诊断 |
| 粒度 oracle 空间很小 | 固定 R2 或最高可用粒度，聚焦读取/停止 |
| 质量改善但时延恶化 | 调整精排规模、选择性调用、批处理或蒸馏，重新测总成本 |
| 仅某来源有效 | 报告该领域有效，保留其他来源退化，不用宏平均掩盖 |
| 6k/12k 仍只有弱标签改善 | 重新定位 Reader、标签与动作空间，不把更多 S1 当结果训练 |

## 23. Codex 执行指令与交付物

> 接续当前 V13 工作区和真实作业，不从较旧 main 重建实验。读取实际工作区规则，保留已有数据、模型、结果与旧协议。
>
> 先读取 2k 过读误差，修复 REF 完训对主采集的过强调度依赖；继续完成 REF，同时按照实际资源窗口推进项目 6k。保持资源权限、Reader lease 与 owner 身份，不能伪造 parallel_authorized 或完成收据。
>
> 原 DQ/PQ-U/PQ-A/QR 保留。新增 TIE-U 与 NET-U，在同一 S1、warm、均匀新增 4k、曝光和 mask 上训练。整轮 TRAIN 计算 κ，保留 λ=0.05 和 S=1912。修改目标派发、合同与报告，保证新目标实际启用。
>
> QR 的 6k 完整恢复复用现有 12k 实现，保持真实 24k 优化 horizon。没有完成恢复支持时不编造 6k wrapper 能力，不用 S0 顶替正式基线。
>
> 第一阶段闭合实际 6k 主表，使用自然 DEV150 同期评价，输出来源质量、Reader/控制器成本、过读/误停和相应不确定性。两新目标不新增训练标签，第一阶段新增主反馈上限14k、评价上限1.2k，所有费用按现有账本真实结算。
>
> 根据结果选择少量路线进入12k/24k、必要重复与独立确认。新目标、候选或采样改动不得接到旧曲线上假装同一方法。不能用测试数量、恢复演示或更多文档代替任务收益。

### 必交付

1. 当前实际接手状态及下一工作单元，明确报告时间。
2. 调度修改与 QR 中间恢复的实际代码、有限验证结果。
3. 2k/6k 过读误差分解及已曝光诊断标记。
4. 原方法与 TIE/NET 的真实训练配置、κ、mask、模型和重建命令。
5. 6k 同期自然任务主表、反馈和实际资源成本表。
6. 入选 12k/24k 的方法、未成立主张、失败案例与后续决定。
7. 最终适用时的独立确认结果、源数据角色和实际费用。

### 报告建议结构

将结果写入已有 docs 体系的一份 V13-R1 结果报告，配套少量机器可读结果。避免为每个小核验新增一个顶层长期报告。源码、配置和结论进入 Git；原始权重、数据库和逐请求运行产物继续留在实验存储。

## 24. 固定证据与参考入口

- [S1] [V13 执行报告](https://github.com/minguselandy/MiLAi/blob/4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c/MiLAi-Lab/docs/MILAI_MEMORY_CONTROL_V13_EXECUTION.md)
- [S2] [Q-RAG 原版参照](https://github.com/minguselandy/MiLAi/blob/4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c/MiLAi-Lab/docs/MILAI_MEMORY_CONTROL_V13_QRAG_REFERENCE.md)
- [S3] [GTE 实现、训练与单位](https://github.com/minguselandy/MiLAi/blob/4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c/MiLAi-Lab/docs/MILAI_MEMORY_CONTROL_V13_GTE.md)
- [S4] [采样与粒度实测](https://github.com/minguselandy/MiLAi/blob/4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c/MiLAi-Lab/docs/MILAI_MEMORY_CONTROL_V13_SAMPLING_AUDIT.md)
- [S5] [过读、条件采样与重复协议](https://github.com/minguselandy/MiLAi/blob/4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c/MiLAi-Lab/docs/MILAI_MEMORY_CONTROL_V13_S4_PROBE_PREREGISTRATION.md)
- [S6] [上一版 2026-11-25 训练计划](https://github.com/minguselandy/MiLAi/blob/4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c/MiLAi-Lab/docs/MILAI_MEMORY_CONTROL_V13_QRAG_TRAINING_PLAN_20261125.md)
- [S7] [确认库存与正式评价](https://github.com/minguselandy/MiLAi/blob/4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c/MiLAi-Lab/docs/MILAI_MEMORY_CONTROL_V13_FRESH_CONFIRMATION.md)
- [S8] [当前调度 owner](https://github.com/minguselandy/MiLAi/blob/4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c/MiLAi-Lab/tools/schedule_memory_control_v13_initial.py)
- [S9] [现有过读误差与评分入口](https://github.com/minguselandy/MiLAi/blob/4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c/MiLAi-Lab/tools/diagnose_memory_control_v13_evidence.py)
- [S10] [QR 训练与实际学习率 horizon](https://github.com/minguselandy/MiLAi/blob/4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c/MiLAi-Lab/src/milai_lab/runners/qrag_milai_train.py)；[QR 恢复](https://github.com/minguselandy/MiLAi/blob/4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c/MiLAi-Lab/src/milai_lab/runners/qrag_resume.py)
- [S11] [原目标函数](https://github.com/minguselandy/MiLAi/blob/4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c/MiLAi-Lab/src/milai_lab/methods/pretrained_objective.py)
- [S12] [训练器与目标派发](https://github.com/minguselandy/MiLAi/blob/4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c/MiLAi-Lab/src/milai_lab/runners/pretrained_control_train.py)
- [S13] [原反馈轮次编排](https://github.com/minguselandy/MiLAi/blob/4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c/MiLAi-Lab/tools/run_memory_control_v13_rounds.py)
- [S14] [现有控制器部署读出](https://github.com/minguselandy/MiLAi/blob/4f1e5fa4a0d3f5c1a87c0a7345467a1c638a661c/MiLAi-Lab/src/milai_lab/methods/pretrained_control.py)

本文新的目标、系数匹配、收敛实验顺序和开发决策是针对当前证据提出的研究设计，不是已取得的训练结果或算法保证。

