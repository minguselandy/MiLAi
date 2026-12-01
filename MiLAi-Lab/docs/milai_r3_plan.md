# MiLAi R3：记忆 Token 策略迭代——方法研究、算法设计与训练实验规范

**版本**：研究候选 v1，2026-12-01（北京时间）。  
**状态**：`ALGORITHM_DESIGN_READY / REAL_TRAINING_NOT_STARTED`。  
**适用范围**：MiLAi-Lab 的合法记忆读取、粒度升级、材料交付与停止控制。  
**实验依据**：MiLAi V13-R2，固定提交 `cf723bb777c0d1a60f6a02da07de4044d0709a3f`。  
**交付目的**：给 Codex 一个可实现、可证伪的统一算法规范；不把训练设计、数学核验或他人论文结果写成 MiLAi 的已验证收益。

## 0. 决策摘要

建议下一轮研究主线采用**记忆 Token 策略迭代**（暂称 Memory-Token Policy Iteration，MTPI）。名称仅作工程标识，不代表已确立新算法优先权。

核心是一个小策略、一个实际效用目标和一个闭环：

1. 将合法可见的候选预览、已获得证据、实际交付状态和预算编码为记忆 token。
2. 在同一个动作分布内选择记忆对象、合法读取粒度或 HANDOFF。
3. 冻结当前策略，真实执行不同首动作，其后仍由这个合法策略继续至任务终局。
4. 根据冻结 Reader 的实际任务质量与成本，直接改进动作概率。
5. 先在真实成功路径的后段学会必要的后续读取，再重新测量前段动作；逐轮回到冷启动任务。
6. 在线只运行当前小策略和真实 Host 操作；训练期的分支测量成本单独登记。

改变的重点是**价值标签由什么未来策略产生、模型真正优化什么、以及什么信息允许进入模型**。不继续以给 ADV-X 增加损失项作为主线。

### 本方案已经完成什么

- 核对 R2 报告与相关控制器代码，区分已知事实、合理机制假设与未证实根因。
- 检索并核实 Beam Retrieval、CoRAG、Q-RAG、主动特征获取及推理加速工作的原始来源。
- 完成统一策略、完整 continuation、STOP 锚定估计器、反向课程和成本合同的设计。
- 运行独立 NumPy 数学核验：重要性估计器、梯度、公共 logit 偏移不变性和互补读取反例。

**没有执行真实 MiLAi 新训练，没有新增 Reader 终局，没有证明本方案超过 PQ-A。** 数学脚本中的后续策略是人为规定的，不是训练得到的。

## 1. R2 实验究竟支持什么判断

权威入口：[固定提交的 R2 完整结果](https://github.com/minguselandy/MiLAi/blob/cf723bb777c0d1a60f6a02da07de4044d0709a3f/MiLAi-Lab/docs/MILAI_MEMORY_CONTROL_V13_R2_RESULTS.md)。原始 `/cra` JSON、账本和权重未在本次工作区完整提供；以下统计依据已发布报告，不冒充独立重算。

| 已有证据 | 对算法设计的约束 |
| --- | --- |
| ADV-X 相对 ADV-S，三拟合种子 TUNE605 宏质量差 −0.12 个百分点，种子与原生组联合区间 [−1.57,+1.32]；Reader 输入平均增加 2.45% | 跨状态损失还不能作为有效改进。继续放大训练不能替代目标重构 |
| R2 标签已来自 `pi0-fixedcontext-4` 的完整 episode | 不能把 R2 误诊为只看即时奖励；真正限制是所有标签的未来策略固定 |
| 480 个 TRAIN 条件单元中，105 个观测到非零跨状态质量差；MuSiQue、Persona 均为 13/160 | 375 个观测零值不等于真实无价值；需要区分续走失败、Reader 噪声、奖励分辨率和没有互补关系 |
| TRAIN 仅 16/480、DEV 0/48 的跨状态对同时匹配步数与剩余预算 | 旧差分不能纯解释为已读语义的作用；新机制实验从同一真实根状态分支 |
| 在固定诊断 λ=0.05 的 48 个 DEV 单元中，ADV-X 对 17 个观测净正机会有 15 次交接 | 停止错误值得研究，但该比率不是实际部署 λ=0 的总体误停率 |
| 早期质量差 MAE 改善而有限动作 regret 未相应改善 | 回归更准不等于动作更好；主训练目标应直接连接选择与终局效用 |
| DEV150 上冻结 PQ-A 原菜单宏质量 26.80；混合检索后为 31.49，差 +4.69，区间 [−0.39,+10.09] | PQ-A + 相同混合检索是强开发对照；检索迁移还不是确认性胜利 |
| 同一 ADV-X 的 150/150 个相同终局请求，两次独立回答宏质量相差 1.72 点 | 单次小收益、叶子最大值、观察到的反转都可能受 Reader 随机性影响 |
| 当前合格、未曝光确认原生组为零 | 可以继续开发；最终泛化结论必须另建合规的新组确认集 |

### 1.1 最重要的机制假设

R2 主要估计的是

\[
A^{\pi_0}(h,a)=Q^{\pi_0}(h,a)-Q(h,\mathrm{HANDOFF}).
\]

如果某个桥接记忆只有在之后读取另一条记忆时才有用，而固定 \(\pi_0\) 从不完成那一步，则这个桥接动作可能持续得到负标签。增加同类标签或提高回归精度，不能让数据中不存在的成功续走自动出现。

这是与当前设计一致、需要实验验证的解释。不能据此声称已经逐条证明 R2 失败都由这个原因造成。

### 1.2 需要保留的工程成果

R2 已有合法菜单、真实完整轨迹、支付/请求账本、原生指标、来源隔离、批量 GPU 前向和 checkpoint 恢复。新方法应复用这些设施。训练前后向成功和费用对账是必要的工程条件；算法有效性仍需独立的自然任务收益。

## 2. 检索结果：哪些方法可以成为真正的起点

下表只概括对本方案有直接用途的机制。正式会议信息以论文集或作者原始页面核验；预印本单列。

| 方法 | 正式状态 | 值得借鉴的部分 | MiLAi 的迁移边界 |
| --- | --- | --- | --- |
| [Beam Retrieval](https://aclanthology.org/2024.naacl-long.96/) | NAACL 2024 主会 | 明确把 passage 对应 token，把问题对应起始 token；用小编码器学习条件检索链 | 原方法联合编码候选正文；MiLAi 读取前只能用合法预览。记忆对应 token 本身已有先例 |
| [CoRAG](https://proceedings.neurips.cc/paper_files/paper/2025/hash/566aad4fac1acf17fd1ae8c3aef75326-Abstract-Conference.html) | NeurIPS 2025 主会 | 由完整检索链的最终结果构造训练数据，学习依赖已有证据的下一步 | 原工作还训练生成回答；这里冻结 Reader。最佳链模仿作为基线/初始化，不把单次最大回报当真实期望 |
| [Q-RAG](https://proceedings.iclr.cc/paper_files/paper/2026/file/372dee09e0c3c17df69d990b4735adac-Paper-Conference.pdf) | ICLR 2026 主会 | 小状态/动作编码器，多步价值学习；附录已包含 Q 值 beam planning | 原论文训练奖励是 support-fact 完成，真实回答质量留作未来工作。MiLAi 已有 QR 基线，不能把恢复 Q-learning 宣称新方法 |
| [ACO](https://proceedings.mlr.press/v235/valancius24a.html) | ICML 2024 | 信息获取需考虑联合贡献，以及当前已观察信息下的条件期望 | 表格的固定特征坐标与文本候选不同，不能直接移植 kNN oracle |
| [Stochastic Encodings for AFA](https://proceedings.mlr.press/v267/norcliffe25a.html) | ICML 2025 | 对未观察信息的多种可能实现进行推理，突破逐步贪心 | 不能把其潜变量模型直接视为已经可靠的文本世界模型 |
| [Learning-To-Measure](https://proceedings.mlr.press/v306/kobayashi26a.html) | ICML 2026 | 在缺失观测、少标签条件下学习信息获取 | 主要为表格与条件互信息；信息熵下降不等于冻结 Reader 的任务收益 |
| [MEM1](https://openreview.net/pdf/a70d71af6f6555e8e0365b37d60dd779fe1274fa.pdf) / [MemAgent](https://openreview.net/pdf/ab03c506ec1c904b39c9bdcf89578ce2ad49d3d2.pdf) | ICLR 2026 主会 | 多轮真实记忆状态与终局奖励连接；训练注意力条件应与 rollout 实际可见状态一致 | 主要是 7B/14B 生成式状态更新或流式压缩，不能直接保证 306M 选择器有效 |
| [Fine-Mem](https://aclanthology.org/2026.acl-long.900/) | ACL 2026 主会 | 记忆操作的局部反馈和终局信用分配 | 写记忆与读控制不同；被检索到不等于因果必要。当前公开训练代码不足以作为直接底座 |
| [Quest](https://proceedings.mlr.press/v235/tang24l.html) | ICML 2024 | 重要性随当前查询而变；稳定存储与动态激活分离 | KV 点积上界不是 Reader 收益上界，不能直接当记忆安全裁剪证明 |
| [NSA](https://aclanthology.org/2025.acl-long.1126/) | ACL 2025 主会 | 概览与细节分层、按需要精化 | 当前候选少、输入短，先解决重复编码，暂不开发稀疏 CUDA |
| [EAGLE-3](https://papers.neurips.cc/paper_files/paper/2025/hash/c7b5a35ea98b62512a869c19ea7b03cb-Abstract-Conference.html) | NeurIPS 2025 主会 | 直接训练真正要执行的选择；训练中覆盖自身展开的状态 | speculative decoding 的精确验收保证不能迁移成外部记忆选择的无损保证 |

### 2.1 训练理论的直接来源

- [AggreVaTeD，ICML 2017](https://proceedings.mlr.press/v70/sun17d.html)：通过 rollout cost-to-go 训练可微策略。
- [Conservative Policy Iteration 的原始研究](https://hunch.net/~jl/projects/RL/RL.html)：评估当前策略并保守改进。神经网络的平均 KL 正则不自动继承原始理论保证。
- [Reverse Curriculum Generation，CoRL 2017](https://proceedings.mlr.press/v78/florensa17a.html)：从离成功更近的真实状态开始，逐步回到更早起点。
- [Set Transformer，ICML 2019](https://proceedings.mlr.press/v97/lee19d.html)：集合交互的结构基础，不保证任务效用单调或次模。

2026-11-19 预印本 [Active Feature Acquisition by Distilling an Oracle Teacher](https://arxiv.org/abs/2611.26598) 已研究训练期 oracle ranking 向可部署学生蒸馏。因此“特权教师→小模型”也不是空白方向。它尚未在本次核验中确认为顶会论文。

### 2.2 方法取舍

本轮采用：条件记忆表示、真实 continuation、直接策略改进、合法后段课程。

暂不采用：文本世界模型、MCTS、GFlowNet、多个独立奖励头、同时叠加 PPO/GRPO/IQL/CQL。它们各有合理场景，但目前会增加额外估计问题和归因困难。尤其不能由一个从未读全文构造的潜在状态，在选择 READ 前免费预测收益。

## 3. 正确的问题定义与信息合同

### 3.1 控制范围

本轮是**读取与交付控制**。没有完成持久记忆写入、合并、遗忘、跨用户权限或长期记忆全生命周期的学习。继续使用既有 Host 作为合法性和预算的执行者。

部署观察为

\[
h_t=(q,P_t,O_t,D_t,H_t,b_t,s_t),
\]

其中：

- \(q\)：原始任务。
- \(P_t\)：Host 实际公开的候选预览及导航信息。
- \(O_t\)：已经合法获取、但不一定交付的材料。
- \(D_t\)：Reader 将实际收到的材料及其顺序/版本。
- \(H_t\)：真实操作历史与最后一次 Host 结果。
- \(b_t,s_t\)：剩余材料预算、剩余操作次数。

未读正文、参考答案、gold evidence 标识、未来成功与否、未执行分支的隐藏内容都不属于 \(h_t\)。离线训练可用答案计算 reward、用支持标注发现课程路径，但不得混入部署特征。

### 3.2 动作以 Host 为准

记忆动作通常是 `READ(index, expand_context)` 与 `HANDOFF(parameters)`。正式实现读取 Host 当前完整菜单，禁止依据论文公式另造一份简化菜单。

以空参数 `HANDOFF({})` 为锚定终止动作 \(a_0\)。如果 Host 还提供其他带参数 HANDOFF，它们仍是合法动作：应按实际交付结果评价，不得全部折叠成同一个 STOP。

令

\[
\mathcal A_+(h)=\mathcal A(h)\setminus\{a_0\}.
\]

当其他合法动作全部是 READ 时，\(\mathcal A_+\) 就是 READ 集合。下文公式使用这个更一般的定义，避免把可能存在的其他终止动作漏掉。

### 3.3 效用与成本只定义一次

主实验：

\[
U(\tau)=R_{\rm native}(\tau)-\lambda\frac{C_{\rm input}(\tau)}{2048}.
\]

`R_native` 为来源原生任务指标，统一在 [0,1] 尺度，保持 MuSiQue 题对门控；`C_input` 为构成该终局评分的实际 Reader 请求输入成本，按既有每题/题对合同换算。对同一根状态，比较采用完全相同的成本定义。需要 companion 的分支，其另一成员也按同一冻结策略和评分协议执行；允许的结果复用显式留档，不能混入另一策略的 companion 后仍标为同一个 \(Q_k\)。

材料 token 是 Reader 输入的一部分，**不得再把同一材料 token 作为第二份成本相加**。控制器计算、首次编码、索引构建、输出 token、排队与端到端延迟分别报告。将来若要优化加权总计算费用，另立含明确单位的实验合同。

硬预算继续由 Host 执行，首轮保留 2048 材料 token 与既有操作上限。`2048` 的成本归一化与控制器文本截断是不同概念，不能互相替代。

\(\lambda\) 是预登记的效用取舍，不是 R2 旧读出阈值的直接沿用。最小原型固定一个值，不在每个 DEV 结果之后重选。后续改变 \(\lambda\)、候选检索器或预算时，必须重新定义 continuation 及其数据身份。

### 3.4 记忆效用不假设单调、可加或次模

桥接证据可能满足单条无效、两条共同有效；额外材料也可能干扰固定 Reader。算法允许正互补、冗余和负干扰，不使用“所有成功包的子集都失败、超集都成功”一类伪标签扩展。

如果两种隐藏正文对应完全相同的合法预览，控制器只能学习条件期望，不能知道这个具体实例的未读内容。需要提高合法预览信息量时，必须修改观察合同并给所有基线同样信息。

## 4. 模型：把注意力落实为可执行的记忆选择

### 4.1 首版架构

保留现有 [GTE multilingual reranker base](https://huggingface.co/Alibaba-NLP/gte-multilingual-reranker-base)。官方模型卡是 306M、encoder-only、联合 query/passage reranker；不能直接把它当作已经训练好的独立语义 embedding。

采用以下分解：

\[
e_i=\operatorname{GTE}_{\rm frozen}(q,\text{visible-text}_i),
\]

\[
z_t=\operatorname{SetAttention}_\theta
(e_{1:n},\text{roles},\text{history},\text{budget}),
\]

\[
\pi_\theta(a\mid h_t)
=\operatorname{softmax}_{a\in\mathcal A(h_t)}
\left(\ell_\theta(z_t,a)+\log p_{\rm base}(a\mid h_t)\right).
\]

首版建议 2 层、宽度 384、6 个 attention heads、FFN 宽度 1536。两层主体约 3.55M 参数，加投影和动作读出后约 4M；上线前必须实测参数清点。

```mermaid
flowchart TD
    O["Host 合法观察"] --> E["冻结文本编码与缓存"]
    E --> P["记忆 token 策略"]
    P -->|READ 或升级| H["执行真实获取"]
    H --> O
    P -->|HANDOFF| R["冻结 Reader 终局"]
    R --> T["训练期分支回报"]
    T --> U["小策略更新"]
    U -->|冻结下一轮| P
```

每个可见对象先用 query–passage pair 编码。候选读取前只编码预览，读取后才编码实际获取的正文。对象间交互和“已读后还缺什么”交给小 attention 模块。该分解是待验证的新表示假设，**不等价于旧 cross-encoder 对整个状态与候选的联合编码**。

### 4.2 一种动作分布

每个 `READ(i,g)` 由对象 token、合法粒度 embedding 和公开数值特征构造 action token。HANDOFF 使用专属状态读出，读取预算、已获得证据和实际交付信息。若有多个参数化 HANDOFF，每个动作还要编码自己的完整公开参数与所选交付，不能共用不可区分的 STOP logit。所有动作的 logit 一起归一化。

固定基础测度 \(p_{\rm base}\) 按对象与粒度分配，避免同一对象仅因多一个合法粒度就获得更多初始概率质量。例如仅有 READ 与一个 STOP 时，可令 STOP 概率质量为 1/2，READ 总概率质量为 1/2，再均分到对象及其合法粒度。所有 same-head 对照使用同一个基础测度，所有合法动作保持正支持。\(\log p_{\rm base}\) 持续作为固定偏置，决定初始动作分布，但不是效果保证。

集合交互层输入对象槽，动作 token 在读出端构造。不要把同一对象的每种粒度都复制进对象集合；否则多个动作入口还会改变中间 attention 份额，仅修正输出先验不足以抵消。

共同 final-logit 偏移满足

\[
\operatorname{softmax}(\ell+c\mathbf1)=\operatorname{softmax}(\ell).
\]

因此不再要求同一输出偏置同时拟合绝对 Reader 分数和带正负号的 READ 优势。它消除这一特定参数化冲突，但不消除错误数据、状态混淆或错误停止。

内部 attention 权重只用于表示交互。对外可执行的是动作分布及 Host 结果；不能把 attention heatmap 当成某条记忆的真实因果贡献。

### 4.3 缓存合同

缓存是**同一任务内的 query–passage 完整前向缓存**，不是双向编码器的自回归 KV-cache，也不是跨任务全局记忆向量。

缓存键必须包含：

`task/query identity, visible text identity, view version, encoder checkpoint, tokenizer revision, pair template, truncation manifest, pooling rule`。

要求：

1. 骨干冻结且始终处于 eval 模式。head 的 train 模式不能顺带打开骨干 dropout。
2. 新读取或新版本材料需要首次编码；计入端到端成本。
3. 同一材料作为 acquired 与 delivered 时去除重复编码，以角色标志表达差异；保留 Reader 的实际呈现顺序和历史。
4. 每对象槽数固定上限。首版一个 CLS 槽；只有表达诊断明确失败后，另测少量分块槽。更多分块不能免费增加可见文本或注意力份额。
5. 先按冻结 R2 textview 规则生成并截断全部合法文本，再拆成对象编码，保存每个策略实际可见文本清单。每个 pair 或分块不能重新获得一份全状态 2048 配额。
6. 解冻 GTE 时必须重新前向并建立计算图，不能继续用 detached 旧缓存训练。固定 checkpoint 推理仍可缓存。

### 4.4 推理加速的来源与检验

旧控制器重复为多个候选编码相同已读状态；新结构把稳定的 query–object 编码与动态集合交互分开。理想复杂度变化是：每次内容/版本变化做必要文本编码，每步只更新少量记忆 token。

这是计算结构推导，不是已测加速比。必须比较 cold-cache、warm-cache、首次读取编码、控制器单步以及整体 Reader 时延。当前 8 个左右候选、短控制输入，不以长上下文论文的 GPU 倍率作为目标或结论。

## 5. 核心训练目标：STOP 锚定的期望效用策略迭代

### 5.1 冻结策略的真实价值

第 k 轮冻结完整策略 \(\pi_k\)。首动作 a 执行后，每个后续动作只能使用当时的合法观察，并由同一 \(\pi_k\) 选择：

\[
Q_k(h,a)=\mathbb E[U(\tau)\mid h,a,\text{后续由}\ \pi_k\ \text{执行}].
\]

若 a 本身是终止动作，直接请求 Reader；若是 READ，继续执行到真实终局。不能在读取各个隐藏分支后挑一个最幸运的后续路径，再把它记作 \(Q_k\)。

### 5.2 一个改进目标

\[
\max_\theta\ \mathbb E_{h\sim\mathcal D_k}
\left[
\sum_{a\in\mathcal A(h)}\pi_\theta(a\mid h)\widehat Q_k(h,a)
-\tau\operatorname{KL}(\pi_\theta(\cdot\mid h)\|\pi_k(\cdot\mid h))
\right].
\]

只优化新策略概率，回报与参考策略均停止梯度。这里不训练独立 V、A、成本或“充分性”辅助头，不加入局部优势 MAE 和跨状态差分损失。

它属于已有 cost-sensitive policy improvement 的工程化应用。有限带噪数据、共享神经参数和平均 KL 正则，不提供无条件单调改进保证。

### 5.3 只测少量分支的正确估计器

每个 root 先保存不可变 Host snapshot。锚动作与每个不同分支分别从这个 snapshot 独立 fork/reset，不能在已经执行 HANDOFF 的同一会话上接着采样。真实测一次锚动作 \(a_0\)，得到 \(\widehat U_0\)。从所有其他合法动作中独立、有放回抽 K 个动作：

\[
\mu_+(a\mid h)
=\frac{1}{2|\mathcal A_+(h)|}
+\frac12\frac{\pi_k(a\mid h)}{\sum_{r\in\mathcal A_+(h)}\pi_k(r\mid h)}.
\]

首版 K=4，所有非锚动作有正支持。数值退化时明确使用 uniform fallback，并保存实际 proposal。如果菜单只有锚动作，执行 forced terminal、登记真实结果，策略无选择梯度；不构造空 proposal、不对空集合抽样。

训练损失为

\[
\boxed{\mathcal L_h(\theta)
=-\frac1K\sum_{j=1}^{K}
\frac{\pi_\theta(a_j\mid h)}{\mu_+(a_j\mid h)}
(\widehat U_j-\widehat U_0)
+\tau\operatorname{KL}(\pi_\theta\|\pi_k).}
\]

依据是恒等式：

\[
\sum_a\pi_\theta(a\mid h)Q_k(h,a)
=Q_k(h,a_0)+\sum_{a\ne a_0}\pi_\theta(a\mid h)[Q_k(h,a)-Q_k(h,a_0)].
\]

第一项与 \(\theta\) 无关。由此得到以下不可修改的实现条件：

- 分子必须使用**包含锚动作的完整策略概率**，不能变成条件 READ 概率。
- 不需要再乘参考策略的 READ 总概率。
- 未测动作不是零收益；其贡献由已登记的随机抽样估计。
- 不放回采样需要正确的 inclusion probability，不能继续套用上式。
- 重复抽中同一动作可复用一个真实结果，但必须保留 multiplicity，且不视为独立 Reader 重复。
- 共享 STOP 样本会产生相关噪声，统计单位仍为 root/native group。
- 单个有益分支不能因结果缺失而填零；恢复策略、缺失量与动作依赖性需记录。
- 首动作重要性权重不能修正“后续换了策略”的偏差；continuation identity 必须完全对应。

### 5.4 为什么不直接蒸馏每题的分支赢家

对固定 \(\theta\)，线性目标满足

\[
\mathbb E\!\left[\sum_a\pi_\theta(a)\widehat Q_a\right]
=\sum_a\pi_\theta(a)\mathbb E[\widehat Q_a].
\]

但一般有

\[
\mathbb E[\operatorname{softmax}(\widehat Q/T)]
\ne\operatorname{softmax}(\mathbb E[\widehat Q]/T).
\]

例：合法观察相同，A 以 0.4 概率得到 1、否则为 0，B 恒得 0.35。A 的期望更高，逐实例赢家模仿却有 60% 的标签指向 B。学习“最常赢的动作”与学习“最高期望效用的动作”并不相同。

特权教师仍可用于初始化或成功路径发现。这里限制的是把事后最优回报直接当成部署前能实现的价值。

### 5.5 不能夸大的性质

线性估计器不等于无噪声训练。若每个独特 root 只有一次回报、模型记住所有样本并过度拟合，经验最优仍可能近似

\[
\pi_{\rm new}(a)\propto\pi_k(a)\exp(\widehat Q_a/\tau),
\]

再次偏好幸运分支。需要小幅更新、原生组泛化、预登记重复测量及下一轮新 rollout。

同样，若 continuation 使用随机 \(\pi_k\)，部署的 greedy argmax 是另一个策略。主实验默认 continuation、策略概率计算与部署使用同一采样政策；动作 RNG 独立于 Reader RNG 并留档。greedy 可作为单独部署候选，必须重新完整评价，不能套用随机策略结果。

## 6. 多跳训练：先学会后半段，再重新评价第一步

### 6.1 一个最小反例

令质量满足

\[
R(\varnothing)=R(\{a\})=R(\{b\})=0,\quad R(\{a,b\})=1.
\]

为说明机制，把终局 Reader 输入成本简化为每包含一条材料付出 0.1，空包公共成本忽略；不再额外重复计读取成本。

- 旧策略读 a 后停止：首 READ 的效用 −0.1。
- 在真正读过 a 的状态，立即交接的效用为 −0.1，继续读 b 后交接的效用为 0.8；继续相对交接的优势为 0.9。
- 当后段策略学会读取 b，重新执行并评价初始 READ(a)：完整效用 0.8。

旧标签 −0.1 不能直接重新命名为新策略标签 +0.8。必须改变 continuation 后重新测量。这是策略迭代解决信用传播的具体位置。

### 6.2 课程状态怎样产生

只在 TRAIN 原生组上操作：

1. 从既有真实成功轨迹、官方训练支持标注或公开预览驱动的有限探索，寻找可重放路径。
2. 通过 Host 逐步真实执行路径，保存所有合法 prefix。
3. 从离成功较近的 prefix 构建 suffix roots。保留已付成本、已用步数、剩余材料预算、获得/交付差异、实际顺序。
4. 在这些 roots 上，仍用当前冻结、合法的 \(\pi_k\) 测量全部抽中分支；成功路径不强行指定“正确的后续选择”。
5. 更新策略后，回到更早 prefix 或冷启动任务，重新获取新 continuation 的标签。

路径挖掘可用训练答案筛成功样例，但其次数和失败路径要登记。分支训练保留所有按 proposal 抽中的结果，不按 outcome 只保留赢家。

### 6.3 三轮默认课程

| 轮次 | 后段合法 prefix roots | 自然冷启动及实际访问 roots | 目标 |
| --- | ---: | ---: | --- |
| 1 | 50% | 50% | 学会已有部分证据时的继续/停止 |
| 2 | 25% | 75% | 检验早期桥接动作在改进 continuation 下是否获得真实价值 |
| 3 | 0% | 100% | 检验从原始任务出发的可部署策略 |

这是预登记的初始课程，不是已验证最优比例。若正向轨迹根本无法进入成功后段，必须解释候选覆盖、预览可辨识性或后段能力不足；不能靠增加课程样本宣称冷启动成功。

suffix 分布一般不是 \(d_{\pi_k}\)。前两轮是 cost-sensitive surrogate 训练，不宣称其梯度是初始任务期望收益的无偏 policy gradient。自然轨迹可以按所有有效决策均匀抽样并保留来源权重；若按轨迹再取均值，应明确改变了时长权重。有限 horizon 的终止吸收状态也需要清晰约定。

## 7. 数据合同与旧数据复用

### 7.1 记录单位

每个完整 root 记录至少包含：

```yaml
root_id: unique
source: musique_full | qasper | personamem_v2
native_group_id: native_group
split_role: TRAIN | CALIBRATION | DEV | CONFIRM
origin: natural | legal_suffix
task_and_pair_ids: [...]
retriever_version: frozen
host_protocol_version: frozen
reader_model_prompt_scoring_version: frozen
prefix_trace: actual_actions_and_results
observation_manifest: actual_visible_fields_and_text_versions
legal_actions: complete_host_menu
anchor_action_id: empty_parameter_handoff
continuation_policy_id: checkpoint_and_sampling_semantics
reference_log_probs: all_legal_actions
proposal_probs: all_non_anchor_actions
sampled_actions_with_multiplicity: [...]
budget_and_steps: actual
outcomes:
  - action_id: ...
    continuation_trace: ...
    terminal_wire_identity: ...
    physical_response_ids: [...]
    native_score: ...
    actual_input_tokens: ...
    independent_repeat_id: ...
    missingness_status: complete | unresolved
```

这些是拟议 schema 字段；Codex 应遵循仓库现有类型规范实现，不复制成另一套无校验字典系统。

### 7.2 可以复用什么

- R2 的合法文本、真实路径、支持标注和完整可验证成功轨迹：可用于表示初始化、行为 warm start 和课程路径发现。
- 对完全相同的 terminal wire，旧结果可明确作为旧测量复用；必须保留 Reader 版本和原 response ID，不视为独立重复。
- R2 `Q^{pi0-fixedcontext-4}`：仅作为其自身 continuation 的标签或固定策略对照。

### 7.3 不可以如何复用

- 新 \(\pi_k\) 的主标签不能直接借旧 \(\pi_0\) return。
- 改混合检索菜单后，不能仅替换 candidate ID 就沿用旧标签。
- 改粒度后不能复制旧粒度收益；新动作有自己的真实结果。
- 改 \(\lambda\) 可计算同条轨迹的另一种效用，但不能据此声称生成轨迹的 continuation 也变成了新 \(\lambda\) 条件策略。
- 不能把一个 persona 的多个状态当成多个独立原生组。
- 不将 gold evidence 覆盖、attention、检索分数或教师判断写入 `native_score`。

### 7.4 检索条件

主开发环境建议冻结 R2 已实际评估的混合检索器，所有新方法与 PQ-A 使用同一菜单、预算和 Reader。其作用是减少候选缺失对算法的硬上限；不预设它已在确认集获胜。

因此主 R3 需要在新环境重新采集分支。旧菜单结果作为历史参考，不与主结果直接相减归因。首个回归核验可在旧菜单上重放已有轨迹，无需新的 Reader 请求。

## 8. 可用模型与训练配置

### 8.1 首版必须隔离算法变量

| 配置 | 用途 | 参数/训练方式 | 不能作出的归因 |
| --- | --- | --- | --- |
| 冻结 GTE + 原 pair 相关性标量 | 表示与读取基线 | 沿用已有权重 | 不能因基线不含已读语义而代替所有强对照 |
| 冻结 GTE + 同结构 attention head | 首版 MTPI 及同结构对照 | 约 4M 可训练参数，最终实测 | 提升归因于学习方法需相同 head 对照 |
| GTE 末层解冻或 LoRA | 仅在冻结表示成为瓶颈后 | 单独实验，缓存处理重做 | 不与首次算法改动同时进行 |
| [Qwen3-Embedding-0.6B](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B) | 后续独立向量骨干对照 | 官方 Apache-2.0，0.6B，最大 1024 维，32k 标称上下文 | 不能同时换骨干、放宽上下文、换算法后将收益全归算法 |

GTE 官方模型卡同为 Apache-2.0，标称最大 8192 token；首轮仍保持实验约定的可见信息额度。标称上下文不等于可以免费增加控制器输入。

### 8.2 原型配置起点

```yaml
algorithm: memory_token_policy_iteration_v1
encoder: Alibaba-NLP/gte-multilingual-reranker-base
encoder_frozen: true
encoder_mode: eval
head:
  layers: 2
  hidden: 384
  attention_heads: 6
  ffn_hidden: 1536
  slots_per_visible_object: 1
  dropout: 0.0
sampling:
  branch_draws: 4
  replacement: true
  uniform_proposal_mass: 0.5
  deploy_matches_rollout_sampling: true
optimization:
  optimizer: AdamW
  learning_rate: 0.0001
  weight_decay: 0.01
  gradient_clip: 1.0
  max_new_data_passes_per_round: 2
  root_batch_size: 32
  initial_kl_coefficient: 0.05
  development_mean_kl_limit: 0.02
  utility_lambda: 0.05
  utility_cost_scale: 2048
rounds: 3
curriculum_suffix_fraction: [0.5, 0.25, 0.0]
source_macro_weights: [0.333333, 0.333333, 0.333334]
```

这些数值是可执行的首轮起点，尚未经 MiLAi 调优。R2 的来源权重为 0.60/0.30/0.10；新方案对齐三来源等权的主目标，同时保留分来源分析。最小探索只允许一次预登记的学习率或 KL 强度修订；每次修订完整登记，不能在 DEV 上无上限筛选。

平均 KL 超过限制时停止当前更新并保留上一个合法 checkpoint。该限制是数值稳定策略，不是实际质量改善保证。新回报只做少量 passes，避免把稀少带噪 roots 拟合到经验最优。冻结骨干与策略 head 的概率计算均使用确定性前向（head dropout=0）；动作随机性来自显式登记的 categorical sampling。

warm start 单独进行：从 TRAIN 合法状态模仿冻结 PQ-A 的行动，及利用真实支持路径学习基础条件选择；加入已完成证据、无用读取、失败路径和 STOP。先冻结最多 6,000 个合法 TRAIN roots 的组归一清单，不足时用全部合格库存；最多 2 个 passes，batch=32 时最多 376 个 updates。该清单、实际数量、总 updates 与 checkpoint 由所有同结构臂共享。已有合法路径与弱标注的重放不新增 Reader 请求；新成功路径发现占用阶段 B 的 96 次或阶段 C 的 384 次预算。

该阶段的支持证据目标单列，不能混入主效用标签。warm start 的完整策略作为 \(\pi_0\)，而非对 deterministic teacher 的 one-hot 概率直接计算反向 KL。若使用 teacher 动作与支持路径两类监督，固定其采样比例与构造规则，再训练一次共享初始化；不根据各臂 DEV 结果单独选择 warm start。

### 8.3 两张 A100 40GB 的执行方式

小 head 训练与冻结 pair 编码可分开，目标首先是数据采集效率与泛化。不能把更低显存占用直接当算法质量提升。

R2 实际记录是 Reader 使用物理卡 0/1，训练使用 2/3。如果仍有这两组资源，按既有隔离执行；若本轮总共只有两张卡，不复制四卡并行命令。由于本轮 Reader 只在终局调用，可先运行冻结控制器与 Host 生成合法完整 prompt 队列，再释放控制器 GPU、启动 TP2 Reader 批量评分，之后训练小 head。若后续环境在中间步骤依赖 Reader 输出，需要另行验证共存显存或调度，不能继续套用该拆分。

每阶段实测记录 GPU 型号、进程驻留、峰值显存、有效文本 token、pair 首次编码次数、缓存命中和实际用时。不承诺尚未测量的吞吐或总训练小时数。

## 9. 实验设计：最小矩阵与分阶段预算

### 9.1 核心对照

| ID | 方法 | 用途 |
| --- | --- | --- |
| B0 | 冻结 PQ-A + 同一混合检索器 | 当前最强开发参考，必须同窗口重测 |
| B1 | 同一缓存架构、同一 head，仅 warm start | 区分表征变化与真实 outcome 训练收益 |
| B2 | 同一 warm-start \(\pi_0\)、head、线性目标、来源/分组规则、suffix 比例与新采集预算，但 continuation 始终固定为初始 \(\pi_0\) | 直接检验更新 continuation 是否必要；自然访问状态可因策略不同而异，按同一规则抽取并报告 |
| M | 完整 MTPI：逐轮 continuation 更新 + 合法 suffix 课程 | 主方法 |
| A1 | MTPI 去掉 suffix 课程 | 在 M 显示收益后，验证多跳信用来自什么；需独立对应采集 |
| A2 | 同容量 MTPI 屏蔽已读语义，保留历史、预算、角色、槽数与菜单 | 检验条件记忆语义，不能用删 token 改预算的方式消融 |

Q-RAG 作为外部方法基线保留。先核验仓库现有 QR 与官方算法的更新次数、transition、support 奖励和状态/动作编码差异，再实现相同信息合同下的适配版。标注 `Q-RAG-support adapted`；改变奖励或可见信息后，不称为原论文完整复现。不能以 R1 有限更新的负结果断言 Q-RAG 方法无效。

CoRAG/Beam 思路可形成“成功完整链行为模仿”对照，使用同一小 head；不要求先训练 8B 生成模型。它用于回答直接效用迭代是否优于完整链模仿，列为主方法通过最小验证后的增强基线。

### 9.2 阶段 A：零新增 Reader 的实现核验

完成观察合同、编码缓存、完整合法菜单、STOP 锚定损失、离线重放、冻结骨干梯度和数据身份核验。

必须能够：

- 改动未读隐藏正文而保持全部合法公开观察不变时，部署输入和 logits 不变；这里同时固定公开预览、菜单、metadata、preflight token/cost、预算和历史，不能把合法数值变化误判为泄漏。
- 候选顺序置换后，按真实对象身份还原的概率一致；真实 Reader 顺序特征不能被同时抹掉。
- 缓存与相同冻结 pair 的重算一致，新增 view/模型版本正确失效。
- 完整动作求和与 proposal 估计器的枚举期望、梯度一致。
- 无可读动作时由 Host 正确交接；非法动作概率严格为零。
- 同时存在多种 HANDOFF 参数时，不误用唯一 STOP 假设。
- 不同 continuation ID 或菜单版本的标签不能进入同一价值目标。

### 9.3 阶段 B：小规模闭环试验

固定一个拟合/采集种子。两轮，每轮 48 个 root 单元，三来源各 16。每 root 测锚动作与 4 个抽样分支。每轮再预登记 12 个 root（每来源 4）做独立全组重复。

计费按 MuSiQue 需完整 companion 的保守上界：

| 项目 | 上界请求数 |
| --- | ---: |
| 两轮主分支：每轮 \(16×5×2+32×5\) | 640 |
| 两轮独立重复：每轮 \(4×5×2+8×5\) | 160 |
| TRAIN 路径挖掘：36 单元，每来源 12，每单元最多 2 个终局 | 96 |
| 48 个 DEV 单元，每来源 16，B0/B1/M 三配置 | 192 |
| 合计计划上界 | 1,088 |
| 阶段硬预留上限，含故障额外支出 | 1,200 |

这里“单元”按一个可评价 episode root 定义，MuSiQue 原生对照含必要的另一成员。若现有 roster 已将两成员分别计入 task 数，不再重复乘二。执行器从实际 roster 生成账本，不靠表格猜请求数量。

继续条件：合法信息核验全部通过；后段任务存在可重复的真实正收益；更新后的 continuation 在重新测量的早期状态产生可解释的变化；M 相对 B1 的自然任务结果有发展价值。仅训练 loss 下降不触发扩大。

### 9.4 阶段 C：主开发循环

每轮 192 roots，三来源各 64；3 轮共 576 roots。K=4；每轮随机预登记每来源 8 roots 独立重复。保留实际 native group 数，Persona 不足以每个状态都用新组时显式登记重复与组权重。

| 每条独立算法循环 | 主终局/请求 |
| --- | ---: |
| 主 terminal evaluations | \(3×192×5=2,880\) |
| 含 MuSiQue companion 的主物理请求上界 | 3,840 |
| 每轮 24 roots 的独立重复，三轮 | 480 |
| 一条完整循环合计 | 4,320 |

M 与 B2 的 continuation 不同，各自需要对应数据，不能只让 M 用新 rollout、B2 重复旧 R2 标签后宣称等预算比较。两臂计划为 8,640 次；共享、合法可复用的 TRAIN 课程路径挖掘另设最多 384 次，合计 9,024 次。这仅是 M/B2 主循环预算，不含阶段 B、开发评价、其他算法/消融及正式确认。

一个轮次的数据不能因为多 seed 拟合就算多次独立采集。若要验证整套算法的采集随机性，三个完整闭环需要分别运行；单臂约 12,960 次是按上述默认规模的主训练/重复上界，另计路径发现和评价。只复用固定数据做三 seed 时，结论明确限定为拟合随机性。

### 9.5 开发评价预算与选择规则

可先采用 120 个 DEV 单元（每来源 40），一个配置含 companion 约 160 次；B0/B1/B2/M 四配置共约 640 次。四个冻结配置在同窗口做第二次独立 Reader 评价，再付约 640 次。原生完整 task roster 优先于估算。

主比较提前固定 final round checkpoint。中间 round 只用于训练诊断；若用它们挑 checkpoint，必须重新登记开发选择，不能将同一数据继续称为未使用确认。

机制实验使用另外固定的 DEV 单元，真实执行 STOP、单独读取 a、单独读取 b、读取 a→b。48 单元（每来源 16）的四分支约 256 次，两轮独立重复约 512 次。未被实际测量的子集不填值；若四分支中的动作不合法，该样本按原因分层，不伪造可比组。

## 10. 怎样证明训练确实有效

### 10.1 三级证据分开报告

| 层级 | 要证明的内容 | 合格证据 |
| --- | --- | --- |
| 数学与实现 | 损失计算、信息边界与缓存正确 | 枚举/梯度核验、真实 Host 重放、未读正文干预 |
| 机制 | 学会互补读取、冗余停止、合理粒度 | 同根真实分支、独立重复、无语义/无课程/固定 continuation 对照 |
| 算法效果 | 冷启动任务泛化与质量成本改善 | 新原生组、冻结 Reader/检索/预算、完整运行、配对置信区间 |

前两级不能代替第三级。

### 10.2 主终点

预登记一个主目标：**在实际平均 Reader 输入相对 B0 位于 ±5% 范围内，三来源等权自然质量改善**。发展目标可设点估计至少 +1 个百分点；最终确认要求配对 95% 区间下界大于 0。这个阈值是验收目标，不是预计能达到的结果。

如果成本不匹配，应报告不同预算下的实际质量成本曲线，不能把高输入点称为等成本胜出。质量不降而省成本可作为另行预登记的效率主张，不在看到结果后替换原主目标。

控制器首次编码与 p50/p95 端到端时延必须同时报告，避免缓存把计算费用移到计时窗口外。单个来源明显退化时，不用宏平均隐藏；MuSiQue 的完整题对门控始终保留。

### 10.3 机制终点

1. **桥接读取**：单条质量不改善、组合显著改善时，第一步被选择的概率是否提高；独立 Reader 重复确认组合效用。
2. **更新 continuation 的贡献**：相同早期首动作，在 \(\pi_0\) 与 \(\pi_1\) 完整续走下的回报差，按 group 配对；不能用旧 outcome 重新标记。
3. **停止质量**：有益 READ 被误停、无益 READ 被执行的两类错误同时报，含机会数、置信范围与真实部署配置。
4. **已读语义**：A2 保留所有结构后是否仍明显差于 M；与固定预算/步数条件一起解释。
5. **粒度**：粒度变化对真实材料包和 Reader 结果的影响，不用“选择细粒度次数”代替效果。
6. **召回上限**：报告全任务效果及有完整证据进入合法菜单的诊断子集，后者不能替代主总体结果。

### 10.4 统计单位与新确认集

按原生 group 配对 bootstrap，来源宏平均先按任务合同计算，再合并；三个 source 的指标不同，不简单合并所有 episode 得单一精度。共享 STOP、companion、同 persona、多随机 seed 与相同 wire 重复必须保留相关结构。

R2 库存中三来源合格新确认组数均为零。阶段 B/C 可以使用已有开发角色继续研究。正式确认必须在方法、模型、预算和选择规则冻结后引入未曝光原生组，并再次检查 persona/document/pair 隔离。已有 RESERVED MuSiQue 的归属不能擅自改变。

确认样本量用 DEV 的配对组方差与预登记效应目标规划。对于等权三来源的近似标准误：

\[
\operatorname{SE}(\widehat\Delta)\approx
\sqrt{\tfrac19\sum_{s=1}^{3}\sigma_s^2/n_s}.
\]

真实功效还取决于组大小、缺失和拟合/采集随机性，用 roster 仿真核实。没有方差与新组库存时，不承诺 100 或 300 个样本就能确认 1 点收益。

## 11. Codex 开发工作包

以下是拟议模块名与接口方向，尚不是仓库已有命令。实现前遵循仓库当前目录、类型系统、依赖边界与测试规范；不另造 Product 接口。

| 工作包 | 建议内容 | 交付与验收 |
| --- | --- | --- |
| W0 | `memory_policy_observation`：复用 Host online，形成可见文本/角色/顺序/动作清单 | 隐藏正文干预、旧轨迹重放、粒度和 HANDOFF 语义明确 |
| W1 | `memory_pair_cache`：冻结 query–passage 编码与版本缓存 | 重算一致、失效规则、cold/warm 实测，未增加文本权限 |
| W2 | `memory_token_policy`：小集合交互与完整动作概率 | 合法 mask、对象/粒度先验、STOP 状态读出、可重载 checkpoint |
| W3 | `policy_iteration_rollouts`：冻结策略、分支 proposal、终局账本 | continuation/proposal 概率可审计，物理请求与独立重复可区分 |
| W4 | `policy_iteration_objective`：锚定估计器 + 单一 KL | 全菜单基准、抽样期望、梯度、锚动作变体全部正确 |
| W5 | `legal_suffix_curriculum`：真实 prefix reset 与轮次分布 | 预算/步数不重置，冷启动不送证据，成功链只用于状态课程 |
| W6 | `run_policy_iteration`：采集→训练→冻结→下一轮 | 不复用错误 continuation 的 value labels；恢复时 ledger 不重付 |
| W7 | `report_policy_iteration`：自然任务、机制、成本、统计 | 同窗口强基线、真实 group、缺失、三类随机性和失败结论齐全 |

### 11.1 主循环伪代码

```python
policy = warm_start_from_train_only()
for round_id in range(3):
    reference = freeze(policy, include_sampling_semantics=True)
    roots = collect_actual_roots(
        reference,
        suffix_fraction=curriculum[round_id],
        preserve_host_budget_and_history=True,
    )
    training_roots = []
    for root in roots:
        snapshot = root.host.immutable_snapshot()
        menu = snapshot.legal_menu()
        anchor = exact_empty_parameter_handoff(menu)
        anchor_result = execute_and_score(snapshot.fork(), anchor, reference)
        if menu.only_contains(anchor):
            record_forced_terminal(root, anchor_result)
            continue
        proposal = make_full_support_non_anchor_proposal(menu, reference)
        draws = iid_sample_with_replacement(proposal, k=4)
        branch_results = []
        for action in distinct(draws):
            result = execute_first_then_frozen_policy(
                snapshot.fork(), action, reference)
            branch_results.append(record_real_result(result, proposal, draws))
        training_roots.append(join_root_record(
            root, anchor_result, branch_results, proposal, draws,
            full_reference_log_probs=reference.log_probs(root.observation, menu),
            legal_action_mask=menu.mask(),
        ))
    reconcile_all_terminal_requests()
    policy = improve_small_policy(
        reference, training_roots,
        loss="anchor_expected_utility_plus_kl",
        max_data_passes=2,
        keep_outcomes_detached=True,
    )
    verify_round_and_save(policy)
evaluate_frozen_complete_policy_on_registered_roles()
```

若存在非锚 HANDOFF，`execute_first_then_frozen_policy` 应立即终止并评分。`improve_small_policy` 创建可训练 head 副本，参考策略始终冻结；不能在优化时连同 reference 一起更新。运行中不能在 action logits 生成后读取 hidden body 来调整菜单或 proposal。

### 11.2 必须与报告一起交付的证据

- 模型、骨干、tokenizer、prompt、Host、检索器、评分器与观察配置身份。
- 每轮 TRAIN root 数、原生组数、后段比例、有效候选及完整轨迹数。
- continuation 与部署采样语义；seed 分为拟合、动作采样、Reader 重复和采集。
- `policy.pt` 与加载后行为核验；冻结/可训练参数清点。
- proposal 概率、抽样 multiplicity、完整动作 mask、锚/非锚终止动作身份。
- 真实 terminal 账本、provider response ID、缺失/重试、用量及复用来源。
- 同窗口 B0/B1/B2/M 的主结果、来源结果、质量成本图和配对区间。
- 对失败与未完成的明确结论，不用数千个训练 updates 替代结果。

## 12. 失败时如何定位与调整

| 观测 | 优先解释/行动 |
| --- | --- |
| 后段已读充分材料，Reader 仍难成功 | 先分析 Reader 提示、材料顺序、题对门控；保持 Reader 不变的控制算法有真实上限 |
| 只在 gold 指定后段成功，实际采样无法到达 | 检查候选覆盖与合法预览可辨识性；课程不能给冷启动免费知识 |
| TRAIN 改善、独立新 rollout 回落 | 单次 outcome 过拟合、KL 更新过大、组复用或特征捷径；减少 passes、增加预登记重复与新组 |
| B1 与 M 相当 | outcome 数据尚未带来可测训练价值；不能把新结构收益归因策略迭代 |
| B2 与 M 相当 | 更新 continuation 没有产生额外价值；检查真实后续行动/路径是否改变，而非继续扩轮数 |
| A1 与 M 相当 | 课程不构成贡献；删除不必要机制，保留更简单算法 |
| A2 与 M 相当 | 可能主要学预算、计数或静态相关性；条件记忆语义主张未成立 |
| 质量提升但总成本更高 | 报告不同前沿位置，重新做预算条件实验，不称等成本胜出 |
| 缓存快但质量下降 | 分解表示能力不足；先增加少量合法槽或单独解冻，不立刻叠加世界模型 |

## 13. 创新性应落在哪里

### 13.1 已有工作做过的部分

passage/token 类比、pointer/set attention、cost-to-go、策略迭代、KL 正则、反向课程、oracle 蒸馏、beam search 都有直接先例。本方案不把这些概念重新命名后声称原创。

### 13.2 有机会成立的 MiLAi 方法贡献

研究问题是：**在未读内容不可见、信息粒度受控、Reader 效用非单调且有噪声的真实 Host 中，能否通过可部署 continuation 的反向课程策略改进，训练一个廉价的条件记忆策略，稳定学会互补读取和及时停止？**

贡献候选包括：

1. 将真实获取/交付状态和粒度动作放进同一记忆 token 策略，形成能够遵守信息边界的计算分解。
2. 用 STOP 锚定分支估计器直接对齐决策效用，并通过真实可部署 continuation 的更新向前传播多跳信用。
3. 证明训练期昂贵分支测量的收益能保留到不在线搜索的小策略中，同时计入首次编码与 Reader 成本。

是否达到论文级方法创新，需要与 Q-RAG、完整链模仿、固定 continuation、无课程和同结构静态策略进行实质比较。没有这些证据时，只能称为有依据的算法候选。

### 13.3 后续只保留一个推理计算扩展方向

核心循环成立后，可研究把**额外编码计算本身**建模为合法计算动作：当前已可见材料先廉价编码，策略判断是否值得做更细编码，再选择读取/交付。

这吸收 NSA 的粗细分层与 EAGLE 的计算分配思路，但必须区分“已经可见文本的计算深度”和“获取尚未可见正文”。增加前者也有时延成本，增加后者需要 Host READ。不能把两种成本混为免费注意力，也不能套用 speculative decoding 的无损保证。该方向不进入首轮主矩阵。

## 14. 已完成的独立数学核验

本次研究运行 NumPy float64 完整枚举，使用三个不同的 full-support proposal，分别取 K=1 和 K=3，共六种情况。

| 核验 | 结果 |
| --- | --- |
| 锚定估计器期望与完整动作期望 | 最大误差约 1.11×10⁻¹⁶ |
| 与解析 logit 梯度的有限差分误差 | 最大约 2.31×10⁻¹¹ |
| 精确可表示的公共 logit 偏移 | 本次概率误差 0 |
| 互补 toy，旧 continuation | 第一 READ 价值 −0.1 |
| 互补 toy，规定新后段 continuation | 第一 READ 价值 +0.8 |

脚本未调用 MiLAi 模型或 Reader，也未训练后段策略。它确认公式与若干实现约束，不能当作真实任务上的算法有效性证据。

## 15. 执行优先级

第一优先级是完成 W0–W5 和阶段 B，回答三个具体问题：

1. 合法观察下，小 attention 策略能否利用已读内容改变下一步选择？
2. 学好后段后，真实重测是否使早期桥接动作的价值提高？
3. 这种改变能否从冷启动任务改善冻结 Reader，而不是只改善训练或后段状态？

三项取得实测支持后，运行 M 与 B2 主开发循环，再做机制消融及新组确认。任何阶段都以真实行为和终局结果推进，不以更多 loss、更大模型或更多训练轮数作为默认答案。
