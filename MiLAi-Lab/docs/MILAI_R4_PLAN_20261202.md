# MiLAi R4 开发与训练实验规划

## 基线知识迁移、Reader 等价终局估计与局部策略改进

**版本**：R4.0 / 2026-12-02（北京时间）  
**用途**：交给 Codex 实现、制作派生训练数据、运行受控训练与实验、形成可复核结论。  
**事实基点**：`minguselandy/MiLAi`，`feat/memory-control-v13-r3-20261201`，提交 `91993f5b725903a42ef9bf2281bd337275ae1901`。  
**文档性质**：研究与实施计划。除明确标为 R3 实测的数据，所有规模、阈值、预算和收益目标均为待执行的预注册设计，不是已经取得的结果。

---

## 0. 执行摘要

R3 已接通真实记忆控制闭环，但质量收益尚未成立。下一轮应解决两个连续问题：第一，怎样把已验证的 PQ-A 能力迁移到记忆 token 控制器；第二，怎样从有限、带噪声的真实 Reader 反馈中学习更好的读取和交接决策。

本方案采用一条主线：

1. **保留基线知识**：复用 PQ-A 已训练的编码器、pooler 和相关性输出；在当前 hybrid Host 状态上，用单一 PQ-A 教师建立行为保真训练集，并通过 DAgger 补充学生实际访问的状态。
2. **统一可见信息**：从旧控制器实际看到的 token span 构造共享记忆视图，删除 R3 额外的全状态 2048 token 截断；可见信息量与实际编码计算量分别记账。
3. **共享同一 Reader 请求的效用估计**：不同记忆操作若最终产生相同完整 Reader 请求，使用同一条件质量均值，避免把 Reader 随机回答差异训练成动作偏好。续走策略的随机性单独保留。
4. **先求局部改进目标，再拟合小模型**：只在已测动作面板中重新分配原策略已有的概率质量，未测动作的目标概率保持不变；用 KL 约束求目标分布，再通过完整菜单蒸馏更新控制器。
5. **用对照证明贡献**：强 PQ-A、合格预热学生、采用相同采样和反馈的直接策略梯度、固定续走对照、当前方法，以及训练充分的 Q-RAG 适配基线，分别回答不同问题。

这里的 DAgger、KL 投影、基线概率约束均有明确先例。**不能把这些原理改名后声称原创。** MiLAi 的创新候选是：在合法的记忆读取流程中，利用 Reader 请求等价性处理终局别名和反馈噪声，并把有限测量下的策略改进蒸馏到可缓存的记忆对象注意力模型。是否构成有价值贡献，取决于后文的消融、样本效率和独立任务收益。

### 0.1 本轮必须交付的结果

| 层级 | 必须回答的问题 | 合格产物 |
| --- | --- | --- |
| 知识迁移 | 新模型为什么曾经低于 PQ-A，修复了什么？ | 同状态可见信息、编码器、动作分布与任务表现的对照 |
| 可训练性 | 控制器能否拟合明确的完整菜单目标？ | 训练/保留状态 KL、动作概率、收敛曲线、真实更新数 |
| 方法作用 | 改进是否来自新策略学习，而非预热修复或 Reader 噪声？ | 同初始化、同数据、同物理调用预算的对照 |
| 工程价值 | 是否在质量保持下减少调用、输入或延迟？ | 质量—实际输入—端到端时延曲线 |
| 科研结论 | 哪些效果可推广，哪些仍为开发证据？ | 原生组隔离、独立采集种子、未曝光确认或明确的证据边界 |

### 0.2 执行范围

本轮聚焦既有 Host 中的 `READ`、读取粒度及 `HANDOFF` 参数选择。检索器、Reader、原生评分器先冻结。写入、遗忘、跨会话合并与持久记忆更新不纳入本轮主结论。支持证据可在 TRAIN 中用于构造合法探索前缀；不能作为部署输入或冒充真实 Reader 效用。

文档给出的是开发入口设计；`control_r4_*` 和 `run_memory_control_v13_r4.py` 是需要新建的接口，不是已存在且已运行的命令。

## 1. R3 证据与诊断边界

### 1.1 已确认的结果

| 项目 | R3 实测报告记录 |
| --- | --- |
| 冻结骨干 / 可训练头 | 305,959,681 / 4,017,025 参数 |
| 预热 | 5,673 状态，356 次优化更新 |
| 真实策略迭代 | 两轮，各 48 主根；接受更新 2 + 4 = 6 次 |
| 冷启动评估 | 48 原生组，每来源 16 组 |
| B0 / B1 / M 宏质量 | 24.55 / 16.62 / 14.57 |
| B0 / B1 / M 实际输入 | 1319.3 / 1161.9 / 1195.7 |
| M−B0 | −9.98pp，95% 区间 [−21.84,+0.68] |
| M−B1 | −2.05pp，95% 区间 [−6.25,+0.09] |
| M、B1 的完整 Reader 请求相同 | 38/48，其中 2 个质量分数不同 |
| M、B1 的请求不同 | 10/48，其中 0 个质量分数不同 |
| 实际物理请求 | 1108，硬上限 1200；包含 DEV、补测、挖掘和复测 |
| 扩展状态 | 阶段 B 后结束，阶段 C 未进入 |

输入列是三来源等权的每成员平均，不是全部物理请求的简单 token 平均。MuSiQue 的配对成员共同决定原生分数。不能将 96 个主根、409 个不同首动作终局和 1108 次物理调用相互替代。

上述事实来源于固定提交报告 [G1]。本规划审查了 GitHub 源码与报告；服务器 `/cra` 中的权重、SQLite、原始收据和完整结果尚需执行阶段逐项读取重算。不能把本文件称为原始数据独立复验报告。

### 1.2 已确认的结构差异

| 差异 | 代码事实 | 当前不能作出的因果断言 |
| --- | --- | --- |
| 编码器迁移 | R3 `FrozenPairs` 加载原始 GTE；PQ-A 教师从已训练 checkpoint 加载 | 不能说只要复制权重就一定恢复质量 |
| pooling | PQ-A 使用 `pooler_output` 及 classifier；R3 使用 `last_hidden_state[:,0]` | 不能认定 CLS 必然不够用 |
| 文本额度 | R2 每个去重对象构造最多 2048 的 joint 输入；R3 又施加一次 state-wide 2048 | 需要实际 span 审计才能确认关键证据损失 |
| 教师 | R3 预热混合 PQ-A hard action 与 support demo | 混合监督可能冲突，但尚未证明是下降原因 |
| 分布 | warm 直接读取历史 `online`；运行使用当前 hybrid Host | 未读取旧 SQLite，不能断言所有历史菜单均不同 |
| 执行规则 | B0 argmax；B1/M categorical | M 与 B1 的采样方式一致，不能把这一差异指认为 MTPI 内部错误 |
| 反馈噪声 | M−B1 的全部样本分数差发生在相同请求组 | 不能外推为两策略真实平均收益完全相同 |

预算信息仍通过数值状态特征进入 R3；不能因序列尾部可能截断就写成“模型完全看不到预算”。R3 的主损失、合法动作 softmax、带放回采样次数、冻结续走与实际成本实现，没有发现可直接推翻结果的硬错误。[G2–G8]

### 1.3 需要修正的研究设计

上一版方案把“新表示的知识迁移”和“新增策略学习”合在一起，并用固定少量预热步数替代了行为保真验收。R4 将两者拆开。保真诊断用于找到可修复原因，不能成为遇到一次小样本负结果就永久停止训练的门槛。

## 2. 研究问题与成功标准

### 2.1 三个主问题

**RQ1：表示迁移。** 在同一个合法状态、同一菜单、同一信息集合与同一执行规则下，记忆对象表示能否保持 PQ-A 的行为和任务能力？

**RQ2：训练信号。** 当不同记忆操作产生相同 Reader 请求时，消除这部分反馈噪声是否减少错误偏好、提高真实调用的利用效率？

**RQ3：策略改进。** 在合格初始化上，有限动作面板的概率约束与目标分布蒸馏，是否比直接优化高方差收益估计更容易学到可泛化的记忆控制策略？

### 2.2 证据层级

1. **数学与实现正确**：概率、投影、Host 观察、共享统计和计费等价性成立。
2. **目标可拟合**：学生在未参与拟合的原生组状态上也能接近目标分布。
3. **开发有效**：完整冷启动任务质量—成本曲线改善；局部正例仅作解释。
4. **独立确认**：冻结方法后，在未曝光原生组和独立采集种子上复现。

前一层不自动推出后一层。反过来，48 组的小试验区间很宽，也不能据此判定所有相关方法无效。

### 2.3 预注册的主终点

主终点保持三个来源等权的原生宏质量。Reader 实际输入、实际调用数、控制器时延、端到端 p50/p95 和 GPU-hours 分别报告。

允许两类成功声明，执行前选定主声明，另一项保留为次要分析：

- **质量提升**：在实际输入可比较的预算点，M 优于强基线，独立配对区间支持正增益。
- **成本改善**：质量达到预设非劣界，同时实际输入、调用或端到端延迟有可复现改善。

建议确认阶段的质量非劣界为 2pp、来源级监测界为 5pp。这是本方案的工程/研究取舍，不是文献定理；需在确认数据曝光前锁定。不能把“差异不显著”解释成非劣，也不能只凭更低的 token 数宣称更优。

## 3. 文献依据与创新边界

| 方法与来源 | 可迁移设计 | 本轮采用方式 | 边界 |
| --- | --- | --- | --- |
| DAgger，AISTATS 2011 [P1] | 在学习者诱导的状态分布上继续询问教师 | 当前 hybrid Host 中收集学生访问状态，用同一 PQ-A 教师重标 | 教师能力是迁移目标，不是最优策略保证 |
| MPO，ICLR 2018 [P2] | 先构造非参数改进分布，再监督拟合参数化策略 | 完整菜单 KL 投影与软目标蒸馏 | 不能把 exp(Q/温度) 写成全新目标 |
| SPIBB，ICML 2019 [P3] | 对缺少可靠数据的动作保留基线概率 | 面板外概率固定，面板内概率质量守恒 | 原论文保证依赖其假设；小样本神经网络不自动继承 |
| Poly-encoders，ICLR 2020 [P4] | 用少量交互表示兼顾编码复用与关系建模 | 共享对象表示；单槽不足时才比较少量多槽 | 不直接复制论文时延倍率 |
| ColBERTv2，NAACL 2022 [P5] | 延迟交互与表示压缩的质量—计算权衡 | 提醒单向量压缩要实测；保留对象内细粒度诊断 | 本轮不是复现 ColBERT 检索系统 |
| Q-RAG，ICLR 2026 [P6] | 训练 embedder 完成多步检索，冻结回答模型 | 外部训练基线；比较支持反馈与真实 Reader 反馈 | 当前 1 次适配更新不能算有效基线 |
| Memory-R1，ACL 2026 [P7] | 用终局反馈训练记忆管理与利用 | 支持以任务结果验收记忆决策的研究方向 | 其操作空间与模型规模不同，不能直接声称等价复现 |
| Mem-α，2025 预印本 [P8] | 用下游问答训练记忆构建 | 将“记忆操作有用”与“语义相关”区分 | 本文件未核验正式录用，按预印本引用 |
| MemRL，2026 预印本 [P9] | 将相似性与运行时记忆效用区分 | 支持候选召回与后续效用选择分层 | 它主要更新非参数记忆效用，不替代本轮小模型训练 |
| Gated DeltaNet，ICLR 2025 [P10] | 对内部状态做选择性保持、更新和擦除 | 作为未来长轨迹压缩状态的备选研究 | 当前只有少量槽位，不因其“记忆”名称就替换控制器 |

本轮主线不引入 JEPA/JEv、额外世界模型、多个价值头或生成式大控制器。需要先证明现有可用编码器与小注意力头能在正确数据和反馈下工作，再决定是否需要新的模型家族。

### 3.1 可争取的贡献

**候选贡献 A：Reader 请求等价的训练统计。** 将终局依赖相同完整请求的记忆动作共享条件效用估计，针对 MiLAi 中实际出现的“相同材料、不同回答造成策略偏好”问题，验证其方差、错误更新率和调用效率。

**候选贡献 B：部分测量下的记忆策略改进。** 将已有的基线约束和 KL 投影落实到真实合法记忆分支，在未知动作不填零的情况下构造可监督拟合的目标；与同反馈、同初始化的直接法比较。

**候选贡献 C：保真迁移与推理复用。** 将已训练的联合编码能力迁移到对象级记忆注意力表示，量化首次编码、缓存、关系建模和信息保留的代价。

单独增加注意力层、换 pooling、提高一致率、或把已有算法组合起来，都不足以自动构成论文创新。需要至少一项贡献得到对应消融支持，并显示对完整任务有效。

## 4. 工程架构与信息流

```mermaid
flowchart TD
    H[真实 Host 状态] --> V[合法可见信息清单]
    V --> E[迁移后的冻结编码器]
    E --> C[按对象与版本缓存]
    C --> P[小型记忆注意力策略]
    P --> A[合法动作与真实续走]
    A --> H
    A --> W[完整 Reader 请求集合]
    W --> U[共享条件效用估计]
    U --> Q[局部 KL 改进分布]
    Q --> T[完整菜单蒸馏]
    T --> P
```

运行时控制器只接受当前合法观察；训练记录中的答案、支持证据标签、终局得分和未来动作不进入输入。原始记忆正文只有经真实 READ 获得后才能编码。缓存只能复用已经合法获得的表示。

### 4.1 模块职责

| 模块 | 职责 | 不应承担的职责 |
| --- | --- | --- |
| Host | 检索、读取、预算、动作合法性与材料交付 | 用隐藏答案替控制器选择动作 |
| 可见信息构造 | 保留来源、角色、版本、顺序和 token span | 静默改变实验的信息额度 |
| 冻结编码器 | 编码 query 与合法对象内容 | 在训练 head 时意外打开 dropout 或更新参数 |
| 注意力策略 | 依据已读材料与候选关系选择完整合法动作 | 把注意力权重直接解释成真实效用 |
| Reader 池 | 执行真实请求、保存独立响应、估计条件质量 | 把复用次数当独立回答次数 |
| 策略改进器 | 构造局部改进概率目标 | 给未测动作伪造零收益或最优标签 |
| 实验报告器 | 连接分组、策略、wire、质量、成本和区间 | 从少数正例推导总体有效 |

### 4.2 固定合同

沿用 R2/R3 已验证的 Host 与 hybrid 检索入口，冻结原始任务版本、Reader 模型与生成参数、评分器、最大操作数、材料预算及支持路径规则。默认材料预算仍为 2048；成本曲线使用预登记的额外预算点。

`2048 材料 token`、`旧 joint encoder 每对象输入上限 2048`、`新模型全状态独特可见 token 数`、`真实 encoder 处理 token 总数`是四个不同量，必须分别命名。

## 5. 可见信息与编码器迁移

### 5.1 先做零新增 Reader 的对齐审计

对 R3 已有 warm、真实 rollout、冷启动 DEV 中可重放的状态，生成：

```text
state_id / native_group / role
legal_action_ids + full_parameters
R2 joint 输入的逐字段 token span
R3 slot 输入的逐字段 token span
每条 span 的 source object、revision、角色、原始位置
完整数值预算与实际交付顺序
teacher argmax / student argmax / teacher-action probability / entropy
```

输出 `visibility_audit.parquet`、`teacher_fidelity.json`、`encoder_identity.json`。分来源、冷启动/已读、READ/HANDOFF、短/长粒度汇总。关键证据覆盖仅在有已知证据标签的诊断子集统计，不替代总体质量。

编码器核对必须读取真实 checkpoint 的配置和权重身份，确认 PQ-A 是否以及哪些层已更新。不能根据目录名推断权重相同。缓存键使用实际编码器版本、tokenizer、pooling、pair 模板与可见 span 身份。

### 5.2 可见信息合同：保留旧决策实际接触的信息

定义旧控制器对状态 h、动作 a 的保留 span 集为 V_R2(h,a)。新对象表示的候选信息集合取：

\[
V_{union}(h)=\bigcup_{a\in A(h)}V_{R2}(h,a).
\]

并集按来源对象、版本、字段和原始位置去重；相同字符串出现在不同来源或角色时不能无条件合并。新模型不得引入并集以外的隐藏正文，不再对并集重新施加一份全状态 2048 限额。

这匹配的是旧控制器一次决策全部前向接触的总信息集合。它不意味着每个动作的表示与旧 joint 表示数学等价；新模型在槽位间交互的方式本身就是架构变量。报告需同时保留每动作的旧可见 mask，以解释差异。

若需要相同计算预算，另设 compute-matched 对照，明确降低对象表示、分块数或上下文配置；不能在主保真实验里偷偷删除文本。原始可见文本的所有部分都必须有可追踪的编码归属，超过 pair 上限时按原始 token 位置切块，不使用隐藏答案挑块。

### 5.3 优先复用已经训练好的编码路径

新增 `FrozenMemoryPairs.from_controller(checkpoint, device)`：

1. 调用已有 `PretrainedControl.load` 加载 PQ-A 训练后的模型与 tokenizer。
2. 抽取其真实使用的 reranker/base model、pooler、classifier；整体 `eval()` 并冻结。
3. 先输入完全相同的旧 joint token IDs，验证适配器输出与旧 `_encode` 数值相容。
4. 再切换到 query–合法对象分解编码。默认使用旧路径的 pooled 表示与相关性输出作为对象特征，经小型投影层进入现有 d=384 的两层集合注意力。
5. 对象状态、acquired/delivered 角色、实际交付顺序与预算数值单独编码；候选列表排列不应改变对象身份，交付顺序则应被保留。

适配器必须暴露 `feature_width`。旧 `_encode` 的输出为 `hidden_size+1`，当前为 769 维；fit、load、checkpoint architecture 与缓存元数据统一引用这个值，不能继续从 `encoder.config.hidden_size=768` 推断学生输入宽度。编码器或 pooling 改变后，旧缓存版本失效。

不能声称第 3 步的数值等价自动延伸到第 4 步。joint→对象编码的分布变化必须由后续教师保真数据解决。

### 5.4 模型选项与触发条件

| 选项 | 用途 | 是否默认训练 |
| --- | --- | --- |
| 原 PQ-A 完整路径 | 强教师、可用性能参考、编码适配数值检查 | 冻结 |
| 迁移编码器 + 单对象 pooled 表示 + 现有注意力头 | R4 首选学生 | 是 |
| 原始 GTE + 同一头 | 隔离 encoder 知识迁移影响 | 离线保真对照 |
| 同文本、1 槽→少量多槽 | 已确认单槽表达瓶颈时，测试压缩损失 | 条件触发一次 |
| 编码器末层小规模适配 | 同合同多槽仍无法拟合、且 teacher adapter 本身正确时 | 后续分支，不能同时扩大所有因素 |
| 生成式 3B–7B 控制器 / 新 recurrent backbone | 操作空间显著扩大后的研究候选 | 不进入本轮主矩阵 |

多槽方案至多保留 4 个对象内摘要槽，使用已合法编码的同一 token 内容；先在对象内部归一并汇聚为一个对象 token，再进入集合注意力，避免对象仅因分块较多而自动获得更多注意力份额。增加的前向、缓存和注意力成本单列。解冻编码器后必须重算特征，旧 detached 缓存不能用于反向传播。

## 6. 当前环境上的单教师预热与 DAgger

### 6.1 角色与分组

沿用现有 V1 发行库和原生组定义：MuSiQue 成对任务、QASPER paper、PersonaMem persona。官方数据不重写，新增 R4 派生表与 manifest。历史 735 persona 重叠及排除清单继续生效，实际排除数量以当前构建报告为准。

在现有合法 TRAIN 原生组内部再划分 `teacher_fit / teacher_select / operator_check`。它们用于 R4 开发，不因重新划分就成为独立确认集。检查教师 checkpoint 的训练曝光；若这些组已用于教师训练，报告这一事实。

在A1之前从operator_check预留projection_select组，禁止它们进入学生warm、DAgger、20%保留状态或任何后续actor梯度池。若受库存限制只能使用已参与warm的组，则指标明确标为“收益标签保留组”，不能称全阶段未见组泛化；更不能因重切分恢复确认资格。

每个源、每个原生组归一加权，限制每组状态数，避免长轨迹来源支配训练。保存去重后的 `native_group + task + history + menu + visibility_version`，不能把同根不同重复当新增独立状态。

### 6.2 数据制作顺序

1. 从当前 hybrid Host 重建教师访问的合法轨迹；在每个决策状态保存完整菜单与 PQ-A 动作。教师始终使用原始 `reference_online`、原PQ-A serializer、numeric与action bindings；学生union表示不能反过来改变教师输入。
2. 首轮只用 PQ-A 教师标签，support demo 不混入保真目标。
3. 训练第一版学生后，由学生真实访问状态；在这些状态询问 PQ-A，聚合进教师数据。
4. 做两轮 DAgger 状态补充，冻结组级选择集，所有标签都在状态生成时的实际菜单上重新计算。
5. 支持证据只能用于 TRAIN 的探索前缀来源；前缀经 Host 重放并保留已花预算。它不能替代教师动作标签或终局收益。

预热状态采集可以在 HANDOFF 前终止，不调用 Reader；因此不要把扩大预热数据误解成必须扩大昂贵回答反馈。仍需计入检索、Host、教师编码与 GPU 成本。

目标上限为 **18,000 个去重状态**：初始教师状态 9,000，随后两轮各补充最多 4,500；三个来源尽量等额。每原生组最多 12 状态，分阶段预留 6+3+3，避免初始教师状态挤掉后续学习者错误状态。若某来源合法组不足，保留全部合格组并报告实际覆盖，不能复制状态填满名额。teacher_select 与 operator_check 另取组，不从训练状态随机切行。

### 6.3 显式处理确定性与随机策略

教师固定为 R3 B0 的 `weights/round-models/a11-f11-PQ-A-6000/checkpoint`，`utility_lambda=0.1`；实际路径由实验根解析，权重身份、完整菜单顺序和稳定的 argmax tie-breaking 写入 `teacher_identity`。这与本轮终局效用中的成本系数 0.05 是不同量，不能混用。

PQ-A 原部署为 argmax，不能直接把其效用数值当已经校准的概率 logits。定义用于随机保真的教师目标：

\[
p_T(a\mid h)=(1-\epsilon)\mathbf 1[a=a_T(h)]+\epsilon/|A(h)|,
\qquad \epsilon=0.005.
\]

此值是首轮预注册起点，不是理论最优。用完整合法菜单交叉熵拟合 p_T；不使用“未选择动作就是错误”的二值效用标签。

保真评估同时报告四个策略：PQ-A greedy、PQ-A 按 p_T 采样、学生 greedy、学生按自身完整分布采样。这样可以分开表示迁移损失与随机执行损失。主 MTPI 训练、续走和部署统一使用学生 categorical；若未来改 greedy，必须重新定义 continuation 和重新采集对应价值。

### 6.4 拟合配置与收敛

默认冻结骨干，使用缓存后的 ragged 特征批量拟合 head：AdamW，学习率 `1e-4`，weight decay `0.01`，有效 batch 128，梯度裁剪 1.0，bf16 前向、fp32 概率与 KL。至少完成 5 个有效 epoch；按组隔离选择集每 epoch 评估，最多 20 epoch。18,000 状态的 20 epoch 约为 2,820 次更新，实际次数按真实状态数和 batch 记录。

三个数据阶段依次为 9,000、13,500、18,000 状态上限；保留模型参数继续拟合，每次扩充后重建 optimizer 并重置阶段 epoch 计数，分别执行 5–20 epoch。若均取 20 epoch，总更新约为 6,360 次，而非 2,820 次；报告累计状态曝光、重复曝光、optimizer 更新与每阶段选择依据。40 epoch 的扩展只对最后一次已完成 DAgger 的池开放一次。

若训练、选择损失均仍下降，按预登记扩展到最多 40 epoch；若训练损失已低而选择集失败，补 DAgger 分布或改变表示，不以堆 epoch 代替诊断。每次扩展写入 phase manifest，不重新利用最终 DEV 调参。

工程验收建议：非强制动作状态的宏 top-1 教师一致率 ≥98%，每来源 ≥95%；教师动作平均概率 ≥0.98；HANDOFF 与粒度错误单列。以上阈值用于定位与启动有限反馈研究，不是任务质量保证。若 near-tie 教师动作很多，另报教师分值间隔分层，不能用删除难例的方式凑门槛。

自然任务小样本评估用于判断是否存在明显迁移损失；必须报告区间。小样本未证明非劣时允许进入受限方法诊断，但状态应标为 `TRANSFER_UNCERTAIN`，不能称基线能力已获统计确认。

## 7. 主算法：共享终局估计与面板内概率投影

### 7.1 保持研究目标，改变测量与优化方式

冻结第 k 轮完整策略为 p=π_k。对合法状态 h 与首动作 a，真实执行 a，再由同一 p 续走至 Reader 终局：

\[
Q_k(h,a)=\mathbb E[U(\tau)\mid h,a,\text{continuation}=\pi_k],
\]

\[
U(\tau)=R_{native}(\tau)-0.05\,C_{input}(\tau)/2048.
\]

质量与实际输入分别保存。成本项沿用 R3，不把为了估计噪声而执行的额外 Reader repeats 全部扣到一次部署动作上。训练采集总成本另行求和。MuSiQue 使用既有原生配对评分，成本按成员平均。

R3 已优化 expected-Q 加 KL 正则。本轮不声称发明新的奖励目标；重点是降低同请求造成的伪偏好、显式处理部分动作未测量，以及提高有限反馈上的拟合充分性。

### 7.2 面板选择与随机样本合同

令 0 为当前状态的空参数 HANDOFF 锚，a_ref 为 p 的最高概率合法动作：

空参数 HANDOFF 表示按 Host 当前默认交付集合交接，并不表示清空已读材料。其他带交付子集/顺序参数的 HANDOFF 仍是独立合法动作，必须纳入采样与完整 softmax。

\[
F(h)=\{0,a_{ref}\},\qquad K(h)=5-|F(h)|.
\]

从 A(h)\F(h) 独立有放回抽取 K 次，proposal 为：

\[
\mu(a)=\tfrac12\operatorname{Uniform}(A\setminus F)
+\tfrac12p(a\mid a\notin F).
\]

面板 S 为 F 与抽样动作的去重并集，至多 5 个不同动作。保留原始 draw 列表和每次 proposal 概率；重复抽中动作不要求重复生成同一首动作测量，但在直接法的估计器中保留重数。A\F 为空时跳过随机项；只有一个合法动作的状态直接执行，不作为可学习决策充数。

必须包含 a_ref，否则当 p 已接近确定性时，随机面板可能只有极小概率质量，投影即使成功也难以影响部署。均匀混合保证其他合法动作有被测量机会；不能由教师或 gold label 只选择看起来会赢的动作。

S 是一个受限改进域，不能把它描述为整个动作空间的无偏完整评估。

### 7.3 先生成终局请求，再读取答案

每轮先冻结所有臂的策略，按预登记根与 continuation seeds 在真实 Host 上完成合法续走，得到完整终局请求。此时不根据本轮 Reader 的答案调整面板或增加候选。

每条记录包含：root、source/native_group、首动作及参数、policy checkpoint、完整 action trace、实际预算消耗、continuation seed、Reader 请求和配对成员身份。

同一动作的多个 continuation 样本仍是独立轨迹样本。它们可以产生不同 Reader 请求；不能把首动作相同就视为相同 Q 标签。

### 7.4 Reader 等价池

在同一采集轮、同一 split role 内，使用完整请求身份建立统计池：

```text
round_id + split_role + task/native_group identity
+ Reader model/revision + full ordered request payload
+ generation parameters + scorer/version + native bundle structure
```

允许排序不影响请求含义的 JSON 键；不得删除消息顺序、材料顺序、角色、交付参数、版本或影响生成的字段。仅文本相似、相同证据 ID 或 embedding 接近，不足以合并。按任务与评分合同隔离，防止同一文本在不同答案标准下错误共用分数。

固定每个请求的独立回答次数后，估计：

\[
\hat\mu(w)=\frac1{n_w}\sum_{j=1}^{n_w}R_{native}(Y_{w,j}).
\]

对动作 a 的 r 个实际 continuation 请求 w_a1…w_ar：

\[
\hat Q_k(h,a)=\frac1r\sum_{j=1}^{r}
\left[\hat\mu(w_{aj})-0.05C_{input}(w_{aj})/2048\right].
\]

**MuSiQue 特殊要求**：w 表示完整有序成员 bundle；每个 Reader repeat 先得到两成员结果，再调用原生非线性评分器，最后对 repeat 的原生分数取平均。不能先平均成员分数再计算 pair gate。

第一版只共享完整 bundle，不在两个不同 bundles 间复用某个 companion 回答。一个 MuSiQue bundle repeat 对应两次物理 Reader 调用，四次 repeat 对应八次调用；每个 repeat 保留两名成员的 receipt/provider ID、原始答案与 usage。这样保留 §10 方差分析所需的跨 bundle 原始随机样本独立性。

策略间可共享同一轮、同一完整请求的 Reader 条件均值；不能共享别的策略的 continuation 请求频率作为本策略 Q。为了减少自适应复用偏差，主方案每轮生成新 Reader pool，旧轮回答只用于历史分析，不自动当成新轮独立反馈。

### 7.5 共享估计的含义

若两个采样终局具有完全相同的 Reader 请求、评分合同和输入成本，它们获得相同经验效用；这避免把单次回答的随机差异变成偏好。

但相同 sampled wire 不意味着两个动作真实 Q 相同：动作在另一个 continuation seed 下可能到达不同请求。必须分别报告 Reader 随机性与 continuation 随机性。

固定 trajectories 与测量数量、不按回答结果筛选时，共享相同条件分布的样本均值不会改变期望。在相同物理样本集合下，它能减少或保持动作差值中的 Reader 方差；完整条件与推导见 §10。若以更少调用实现复用，需重新比较方差—调用曲线，不能直接套用“相同样本数”的结论。

### 7.6 面板内概率质量保持的 KL 改进

设：

\[
m=\sum_{a\in S}p(a\mid h),\qquad p_S(a)=p(a\mid h)/m.
\]

构造完整菜单目标 q：

\[
q(a)=p(a),\quad a\notin S;
\qquad
\sum_{a\in S}q(a)=m.
\]

在这些约束下求解带固定正则项与上限的目标：

\[
\max_q\left[\sum_{a\in S}q(a)\hat Q_k(h,a)-\beta D_{KL}(q\|p)\right],
\qquad D_{KL}(q\|p)\le\delta,\quad \beta=0.05,\ \delta=0.02.
\]

等价地，通过有效温度 η≥β 求 Gibbs tilt：

\[
q(a)=m\frac{p_S(a)\exp((\hat Q_k(h,a)-b)/\eta)}
{\sum_{u\in S}p_S(u)\exp((\hat Q_k(h,u)-b)/\eta)},\quad a\in S.
\]

b 可取 HANDOFF 的效用，用于数值中心化；它不改变解。以 log-sum-exp 实现。先取 η=β；若目标已在 KL 球内直接使用，否则在 [β,+∞) 一维搜索 η 使约束满足。若全部效用相同，目标直接取 p。保留 double 精度求解和误差容限。

固定 β 必不可少：只有硬 KL 上限的线性优化对效用正比例缩放不敏感，极小的噪声差也可能用满步长。固定 β 使微小效用差产生微小目标移动，上限仅约束较大的更新；不新增第三个温度超参数。

注意完整 KL 为 m·KL(q_S||p_S)，不能忘记 m。这里保持的是概率质量，不是答案质量；效用还包含成本权衡。

这种局部概率约束与 SPIBB 有明确关系，KL 投影和随后监督拟合与 MPO/REPS 同类。R4 的适配点在于合法记忆分支、精确 Reader 请求共享统计和可训练对象表示，不在于重新命名这些数学原理。

### 7.7 完整菜单蒸馏

将 q 作为冻结目标，用同一个训练入口拟合：

\[
\mathcal L_{fit}(\theta)=\mathbb E_h\left[-\sum_{a\in A(h)}q_h(a)\log\pi_\theta(a\mid h)\right].
\]

每轮从 π_k 参数初始化，默认 batch 64、AdamW `2.5e-5`、gradient clip 1.0；至少 10 epoch，最多 40 epoch，每 2 epoch 检查组隔离状态上的目标 KL。192 个主根对应的步数按实际可学习根数计算，不能把低于十步的结果写成“已充分拟合”。

每轮面板预算本身包含按原生组预先划定的 `projection_fit` 与 `projection_select`：48 根时每来源 13/3，192 根时每来源 51/13。选择组也采集完整面板和真实反馈并生成 q，但不进入梯度拟合；其组身份在全部轮次中固定。`teacher_select` 只有 PQ-A 目标，不能替代这个收益目标选择集。计划中的 48/192 根都是两者合计，不另行隐瞒选择集反馈成本。

拟合批次由 80% 当前投影目标、20% 保留状态组成。保留状态的目标必须重新由当前 π_k 生成；旧轮终局 Q 不能在 continuation 已改变后直接沿用。来源与原生组归一，保留批次及有效权重。

若40epoch后训练目标仍明显欠拟合、选择组误差仍改善且实现核验已过，可按预登记将本轮扩展到最多400次总optimizer updates。若选择组恶化则保留最优合格checkpoint，不为凑步数继续训练。D使用相同最大优化额度并报告实际接受/回溯次数；它可以通过充分优化成为强对照，不保留R3的欠训练作为人为弱基线。

主模型不增加 Q/V/Adv heads。目标分布可多次拟合，不需要为每个梯度步重新调用 Reader。训练停止依据监督目标的拟合与组级泛化，而不是每步都在少量 DEV 上碰到 KL 阈值就立即结束。

蒸馏后必须检查：完整 KL(q||πθ)、面板外 L1 漂移、πθ 对 π_k 的 KL、预测期望效用变化。若目标存在明确改进但学生无法拟合，先解决优化或表示问题；不能把这类失败归因于“没有有益记忆”。

严格的 S 外不变只成立于非参数目标 q。共享神经网络的实际输出可能偏离这个约束，尤其在未见状态上；必须实测，不能宣称部署策略具有硬性的全局保持保证。

### 7.8 不确定度处理

主版本采用固定重复数的均值投影。n=2 的小样本不能提供可靠的逐动作高置信保证；不以过宽理论下界把所有更新强行冻结。

同时导出有效样本数、Reader 方差、continuation 方差、共享协方差、目标移动幅度及效用估计区间。稳健投影只作为预登记消融：在有足够重复的诊断子集上，限制最坏情形改进下界，观察保守性与收益的代价。

若主方法目标大量近似 p，应判断是动作确实等价、panel mass 太小、效用差太小、成本权重主导，还是重复不足。按预登记规则补充 TRAIN 根或重复，继续形成可解释结果；不能临时改变奖励符号制造正例。

## 8. 必须保留的对照

### 8.1 对照矩阵

| ID | 方法 | 与 M 相比改变的因素 | 作用 |
| --- | --- | --- | --- |
| T | 冻结 PQ-A，greedy，同 hybrid | 现有强基线 | 判断整体是否值得采用 |
| S0 | 合格预热学生，categorical | 不做收益训练 | 隔离初始化修复的贡献 |
| D | R3-stratified 直接法 | 同初始化/反馈，直接优化收益估计 | 判断投影—蒸馏是否优于直接法 |
| F | 固定 π0 continuation 的投影法 | 后续仍用 π0 生成动作价值 | 隔离策略迭代的贡献 |
| M | 每轮更新 continuation 的投影法 | 主方法 | 验证完整设计 |
| QR | 训练充分的 Q-RAG 适配基线 | 已有 value-based 方法 | 提供外部算法参照 |

所有主臂使用同一合法信息合同、冻结 Reader 与评分器、同一自然根清单和同等级实际采集预算。不同 continuation 的价值不能强行共用；统计池仅在完整请求相同且采集轮一致时复用。

数据字段分开保存`reference_policy_id`和`continuation_policy_id`。M/D中二者为本轮同一策略；F的概率参考随拟合更新，但continuation固定为S0，不能用R3要求二者相同的检查误拒绝这个已登记对照，也不能声称F继承基于自身Q的局部改进性质。

### 8.2 同面板的直接法必须改用正确估计器

R4 将 anchor 与参考最高概率动作列为必选，已经不再是原 R3 的四次纯随机抽样。D 必须使用分层估计：

\[
\widehat J_D(\theta)=
\sum_{a\in F\setminus\{0\}}\pi_\theta(a)\hat A(a)
+\frac1K\sum_{j=1}^K\frac{\pi_\theta(a_j)}{\mu(a_j)}\hat A(a_j)
-\beta D_{KL}(\pi_\theta\|p),
\]

\[
\hat A(a)=\hat Q(a)-\hat Q(0),\qquad \beta=0.05.
\]

μ 仅定义于 A\F；必选项不再乘 1/K，不使用随机项的 inverse propensity。重复 draws 保留重数。D 使用完整菜单 softmax。这是 R3 直接目标的分层采样适配，报告时标为 `R3-stratified`，不冒充原代码原封不动复现。

第一轮所有臂从同一 π0 出发，可以在同一个 canonical pool 上直接比较拟合过程。后续 D、M 需要各自当前策略的真实 continuation 数据；F 固定 π0。对应旧数据只有在 policy/Host/预算/菜单合同确实相同时才可复用。

D 同样使用 β=0.05，并在相同状态上监测完整 KL；超过预登记的 0.02 信赖域时采用缩短更新或回溯，不能一次超限就结束整轮拟合。M 的 target 约束与实际学生输出并不完全相同，报告必须展示两臂实际 KL 的均值、分位数和越界率；可用相近实际 KL 的 checkpoint 做辅助比较。主结论限定为整套更新流程的比较，不把所有差异单独归因于监督蒸馏。

### 8.3 Reader pooling 的消融

在预登记重复面板子集上，为每个完整 bundle 取得 4 次真实独立回答，并在读取答案前固定 2+2 fold：

- independent：给两个预先指定的终局估计使用不重叠 fold；
- pooled：使用同一批 4 个回答的共享均值；
- 两者使用相同轨迹、相同物理样本总量、相同投影和拟合配置。

当一个 wire 出现在 k>2 个动作/轨迹实例中，不能循环分配这 4 条回答并称这些实例彼此独立。需要独立对照时，额外支付 k×r 个真实响应，或只对预先选定的两个比较项作检验。

先比较错误偏好率、动作差方差、同 wire 虚假效用差和目标变化，再比较完整部署结果。不能只凭训练 loss 降低证明 pooling 有用。

### 8.4 语义利用消融

对 S0 与 M 都实施同一干预：只遮蔽已读语义，保留角色、长度、动作历史结构、预算和交付顺序。报告策略分布变化，以及这种变化是否与实测有益/无益读取方向一致。

额外构造 TRAIN/诊断状态的事实内容交换，但始终保留实际 Host 与 Reader 原分支，不把交换后的特征当成合法部署状态。干预仅用于机制分析。关键结论应是“学到的语义依赖能否解释任务收益”，而非“attention 或 softmax 发生变化”。

### 8.5 Q-RAG 基线范围

保留官方任务/奖励参考与 MiLAi 适配结果两条记录。当前 `qrag_support_adapted.py` 的一次更新只是实现检查。

本轮安排两项：

1. **QR-support**：在有合法支持监督的 TRAIN 来源上，训练现有适配器至预登记学习曲线预算；默认至少报告 1k、5k、10k optimizer updates 与 transition 数、原生组数，最终按组隔离选择集选择。支持标签不完整的来源不伪造同类奖励。
2. **QR-native adapted**：在相同 Host 与真实 Reader terminal feedback 下训练 value-based 适配；可使用本轮 TRAIN 的离策略 transition，但必须正确标记 continuation、终局成本、配对评分和状态定义。数据可复用不代表与官方 Q-RAG 完全一致。

先读现有实现确认其是否支持完整 state/action、HANDOFF、两种粒度与配对任务；缺失的接口在运行前补齐。若 QR-native 不能在本轮做到可靠适配，则主报告明确缺少该基线，不使用“超过 Q-RAG”表述。

## 9. 数据制作与统计表结构

R4 在现有数据集旁创建派生实验目录，例如 `/cra/milai-experiments/v13-qrag/r4`。路径为服务器建议位置，执行时由配置解析，不要求新建或复制整个 V1 数据库。

### 9.1 必备数据表

| 表/文件 | 关键字段 | 用途 |
| --- | --- | --- |
| `inventory.json` | 原始版本、teacher、可用组、历史曝光、Reader/GPU身份 | 冻结实验身份 |
| `visibility.parquet` | state/action/span/role/version/retained positions | 可见信息等价审计 |
| `teacher_states.parquet` | 当前Host状态、原生组、teacher action、完整 p_T | 保真训练 |
| `policy_panels.parquet` | πk full logp、F、draws、μ、S、panel mass | 正确采样与投影 |
| `continuations.parquet` | root/action/seed/trace/wire bundle/policy hash | 分离续走随机性 |
| `reader_wires.parquet` | 完整请求身份、轮次、split、评分合同 | 精确统计池 |
| `reader_replicates.parquet` | wire、rep、provider ID、raw answer、native score、usage | 原始独立测量 |
| `projected_targets.parquet` | Qhat、q、outside mass、η、KL、采样关联 | 监督拟合 |
| `fit_history.jsonl` | epoch/update、target KL、outside drift、GPU/时间 | 证明训练实际发生 |
| `deployments.parquet` | task、policy、budget、trajectory、wire、score、latency | 自然任务评估 |
| `exposure.jsonl` | 原生组、用途、首次读取/评分/人工分析时间 | 确认集资格 |

不把 gold、reader score、teacher identity 或 future trace 拼进控制器文本。训练目标与输入分开序列化。每个 probability vector 与完整 action ID/参数列表绑定，菜单变化必须重新构造。

### 9.2 历史数据如何使用

- V1 官方任务、干净训练组和历史排除规则继续保留。
- R3 原始测量用于审计、噪声分析与已知状态重放，不自动成为新 πk 的 Q 标签。
- 历史支持路径只有在当前 Host 真正顺序重放成功后，才能作为合法后段起点。
- 相同 prefix 在新菜单上 action ID 对应变化时，不能仅替换 ID 沿用历史标签。
- 用过的 DEV48、DEV150 均为开发证据；重新命名、重切分或重新采样不会恢复确认资格。

### 9.3 确认数据不足的处理

先读取现有曝光清单和原生组库存。若没有足够未曝光组，继续完成训练与开发对照，同时将研究状态写为 `DEV_EVIDENCE_ONLY`。

随后只从版本明确、合法可用且未参与此前训练/选择的官方任务组补充确认池；必要时引入独立的记忆 benchmark 作为外部迁移评价，并承认任务分布变化。不能把旧题改写、答案重排或同 persona 新问法当独立原生组。

确认集创建前确定方法、预算点、主对比和统计方案；只运行一次正式比较。若尚无确认库存，本轮文档和报告仍能交付完整开发结果，但不能声称已完成独立泛化证明。

## 10. 可证明性质与实际限制

### 10.1 非参数局部目标的性质

固定状态 h、完整正概率参考 p、面板 S，若 Q 是冻结 continuation 的精确期望效用，p 本身属于投影的可行域。因此精确求解的 q 满足：

\[
\langle q-p,Q\rangle\ge0.
\]

对本方案固定 β 的线性效用减 KL、同时保留 KL 上限的形式，还可得：

\[
\langle q-p,Q\rangle\ge\beta D_{KL}(q\|p).
\]

这是已知 Q、单状态、非参数目标的局部性质。要用策略改进定理推出全局结果，还需要在相关状态上满足条件并控制函数逼近与状态分布；当前有限根采集并不满足这些完整条件。经验 Q 含噪声时，主方法不保证真实收益单调上升。

### 10.2 学生拟合误差

若完整动作 Q 的值域长度为 B，目标到学生的 KL 为 ε_fit，则：

\[
\langle\pi_\theta-p,Q\rangle
\ge \langle q-p,Q\rangle-B\sqrt{\epsilon_{fit}/2}.
\]

该式由有限动作期望差的 total-variation 界及 Pinsker 不等式得到。它解释了为什么投影目标虽有收益，拟合不足仍可能抵消收益。B 必须来自真实收益与成本边界；不能凭经验最大最小值冒充全局有界保证。

### 10.3 共享 Reader 估计的方差性质

固定全部 continuation、请求身份和测量数量。设同一 wire 下的响应独立同分布，均值 μ_w、方差 σ_w²，不同 wire 的 primitive responses 也独立。某个动作差估计对原始回答使用权重 c_j。把同一 wire 的回答替换为共享均值后，每个回答的权重变成该 wire 内的平均权重 c̄_w。

由于：

\[
N_w\bar c_w^2\le\sum_{j\in w}c_j^2,
\]

同一物理样本集合上的 Reader 方差满足：

\[
\sum_wN_w\bar c_w^2\sigma_w^2
\le\sum_jc_j^2\sigma_{w(j)}^2.
\]

条件期望保持不变。这是标准条件均值/方差缩减思想在精确 Reader 请求上的应用，不是首次提出 Rao–Blackwell 原理。

它不包含 continuation 分布的误差，也不保证改变调用分配后仍有同样大小的收益。若响应并不独立、服务版本漂移、样本数由本轮答案自适应决定或 scorer 不同，则需要重新分析。

### 10.4 区间与稳健消融

共享 μ 后，多个 action Q 具有协方差，不能把回填后的每条值当独立观测。理论诊断可把误差分为 continuation 误差 c_a 与 wire 均值误差 b_w：

\[
r_a=c_a+\sum_w f_{aw}b_w.
\]

有效同时置信区间下，可检查：

\[
\sum_a(q_a-p_a)\hat Q_a-\sum_a|q_a-p_a|r_a\ge0.
\]

这仅作为足够重复子集上的保守诊断或消融。小样本理论半径可能很大，报告无信息区间即可；不能把经验方差为零理解为真实噪声为零，也不能把近似校准半径称为严格保证。

## 11. 实验阶段、根分布与训练量

### 11.1 执行阶段

| 阶段 | 工作 | 主要产物 | 进入下一阶段的依据 |
| --- | --- | --- | --- |
| A0 | R3 raw 重算、曝光、信息合同与编码器身份审计 | audit/visibility/noise/inventory | 可复核；差异已有解释或修复 |
| A1 | 当前 hybrid 的单教师数据、编码迁移、两轮 DAgger | S0、teacher fidelity、迁移桥接 | 行为保真达标或明确剩余不确定性 |
| A2 | 面板、真实续走、wire pool、KL 投影、完整菜单拟合 | 数学验证、真实小批次、目标收敛 | 目标正确、梯度有效、非强制状态可学习 |
| B | 48 根/轮，三轮 M/D 启动验证 | 小规模完整闭环与一次固定 DEV | 检查信号、拟合和成本，不以小样本显著性决定方法生死 |
| C | 192 根/轮，三轮 M/D 充分训练 | 完整学习曲线、120 组 DEV 与成本曲线 | 对方法收益作主要开发判断 |
| D | F、QR、pooling、语义与多采集种子 | 有针对性的因果/外部对照 | 判断贡献和稳定性 |
| E | 方法冻结后的新原生组确认 | 预注册确认报告 | 库存真实存在且功效可接受 |

阶段 A0–A2 的纯离线部分不发新 Reader 请求。涉及实际目标反馈的 A2 检查纳入 B 的已注册首批面板，不额外创建不记账的“smoke calls”。

启动验证不要求 M 在 48 组上显著胜过 T 才允许进入充分训练。若合同正确、已发现可重复的非平凡效用差、目标可拟合，就按预登记进入 C。若这些条件缺失，完成 §16 对应诊断与修复后继续；不要直接把论文方法宣告失败。

### 11.2 课程与状态覆盖

每来源每轮的比例固定如下：

| 轮次 | 自然冷启动 | 自然访问中段 | 合法后段 prefix | 48 根档每来源数量 |
| --- | ---: | ---: | ---: | --- |
| 1 | 50% | 25% | 25% | 8 / 4 / 4 |
| 2 | 62.5% | 25% | 12.5% | 10 / 4 / 2 |
| 3 | 75% | 25% | 0% | 12 / 4 / 0 |

192 根档每来源 64 根，对应数量为上表四倍。已读状态必须来自真实 Host prefix；预算不重置，已获取与已交付材料不混淆。

主 M/D 对照使用相同的预登记 root/prefix 清单；自然访问中段由冻结 S0 的合法轨迹建立，后段由已验证 TRAIN 路径建立。这样首动作前的状态分布保持一致，随后各臂使用自己的 continuation。若另研究各臂 on-policy 根分布，作为单独版本，不能混入主比较后再把差异只归因于优化器。

每轮每原生组最多一个主根；跨轮重复的少量配对根预先标记，用于分析 continuation 变化，不当成新独立任务。找不到足够合法 suffix 时，按已冻结队列补自然根并记录实际比例，不复制成功案例。

### 11.3 目标是否可学习的最小证据

每轮输出五组曲线：

1. 实测效用差、Reader 方差、continuation 方差与 panel mass。
2. target q 相对 p 的 TV/KL、移动到各动作类型的概率。
3. 学生训练与选择组的完整菜单 target KL，以及面板外概率漂移。
4. 可训练参数实际改变量、梯度范数、optimizer steps、状态曝光量。
5. 已测状态上预测的效用变化，与独立测量子集上的实际方向一致率。

第一轮先选一个预先固定的可学习小批次做拟合能力检查；能过拟合该批次只证明实现与表达能力，不能作为总体成功。之后必须在组隔离目标上报告结果。

采用 3 个拟合随机种子复验共享数据上的拟合稳定性。它们共享同一采集池时，只能称拟合复验；完整采集种子必须重新执行数据采集、训练和下一轮采集，另行计费。

## 12. Reader 调用预算

### 12.1 统一计数

来源成员数 c_s：MuSiQue 为 2，QASPER 与 PersonaMem 为 1。根 u 的不同动作数 m_u≤5，动作 a 的 continuation 数为 L_ua，每个终局所需 Reader repeats 为 n_ual。

无复用上界：

\[
P_{max}=\sum_u c_{s(u)}\sum_{a\in S_u}\sum_{l=1}^{L_{ua}}n_{ual}.
\]

实际成功调用按当前窗口中唯一完整 bundle 的目标重复数计算；失败且已执行/扣费的 attempt 单独计入硬上限。共享统计引用不生成新的 provider ID，不增加独立样本数。所有预算均为待执行上界，不是已经消费的额度。

### 12.2 每轮的重复设计

| 组成 | 48 根档：每来源16 | 192 根档：每来源64 |
| --- | ---: | ---: |
| 全部面板，1 continuation × 2 Reader reps | 64×5×2 = 640 | 256×5×2 = 2560 |
| 预登记25%根，原 continuation 从2补到4 reps | 16×5×2 = 160 | 64×5×2 = 640 |
| 同一25%根，再加1个独立 continuation × 2 reps | 16×5×2 = 160 | 64×5×2 = 640 |
| **每份采集上界** | **960** | **3840** |

第一项提供基础标签，第二项支持 2+2 fold Reader 噪声消融，第三项识别 continuation 随机性。重复子集在读取质量前选定，并覆盖来源、冷启动/已读状态和 fit/select 角色。

重复根的Reader次数必须按continuation显式写为 **[4,2]**：原continuation四次、新continuation两次。不能解释成两个continuation各四次，否则会超出本表预算。

### 12.3 启动验证：硬上限 7,500 次

| 项目 | 无复用的成功调用上界 |
| --- | ---: |
| 迁移桥接：24组、四种教师/学生执行配置、2 Reader reps | 256 |
| M/D三轮：第1轮完全相同可共享，其余各自采集 | 5×960 = 4800 |
| 固定DEV48：T/S0/D/M，2 action seeds × 2 Reader reps | 1024 |
| T/M另两个材料预算点：1024、1536 | 1024 |
| **合计** | **7104** |
| **硬上限** | **7500** |

保留 396 次用于有记录的失败、必要恢复或预登记延迟实测。若用其中 192 次对24组的 T/M 做3轮真实端到端调用，剩余 204 次用于故障；不得再把同一预留重复分配。

### 12.4 充分训练：增量硬上限 25,000 次

| 项目 | 无复用的成功调用上界 |
| --- | ---: |
| M/D，192根/轮、三轮，首轮同合同共享 | 5×3840 = 19200 |
| 固定DEV120：每来源40组，T/S0/D/M，2 action seeds × 2 Reader reps | 2560 |
| T/M在同120组另测两个预登记预算点 | 2560 |
| **合计** | **24320** |
| **硬上限** | **25000** |

此预算覆盖恰好120原生组；增加组数必须按公式重新登记。余量680次覆盖预登记新鲜端到端时延样本、失败和恢复。主质量评价可共享同 wire 统计；端到端实测必须真的执行 Reader，不能把缓存命中当 Reader 加速。

120组需要库存证实每来源至少40个合法DEV原生组，并且不参与本轮收益拟合。若不足，继续充分TRAIN训练，按实际合法DEV容量登记开发评价；不能从TRAIN修改官方角色凑数，也不能把同组多个任务算作更多组。合法DEV是否够用与未曝光CONFIRM是否存在是两个独立问题。

B 与 C 的窗口、策略或 cohort 不完全相同时，不能把 B 的回答直接抵扣 C 的新反馈。两个阶段累计硬上限为 **32,500 次**。如果启动验证已经被严格预注册为 C 的同一采集阶段且合同完全相同，方可按真实收据复用；默认不做此假设。

**本方案明确从同一冻结S0重新启动full的M/D两臂，轮次重置，pool namespace包含tier。** 不续训各自startup末尾模型。否则full首轮不能共享，成功调用上界将变为28160，必须另登记预算。S0若因启动诊断而被修改，重新完成其身份与迁移验收，再冻结为full公共起点。

### 12.5 扩展预算单列

| 扩展 | 预算规则 |
| --- | --- |
| F固定续走 | 若在C开始前已登记且首轮完全同合同，共享首轮；后两轮最多2×3840=7680，加DEV120一次配置640，共8320；若不能共享首轮则为12160 |
| QR自然评价 | 适配训练尽量复用合法TRAIN transition；DEV120单配置、2×2 repeats最多640；新增采集另计，不伪装免费 |
| 完整采集种子 | 新种子按整条闭环重新预算；例如M单臂三轮最多11520，再加其自然评价；不能以三次拟合同一池替代 |
| 独立确认 | 例：每来源64新组、T/M两方法、2 action seeds×2 Reader reps，最多2048；建议硬上限2240 |

F 和 QR 是完成论文论证的重要对照。核心 C 结束但这些对照缺失时，状态只能是主要开发比较完成，不能写“所有基线已验证”。确认预算示例不保证足以发现1–2pp的小效应，实际样本量按 §13 计算。

实际去重节省只能流向事前登记的顺序：补重复面板、增加独立 TRAIN 原生组、增加完整采集种子；不转成无限次 DEV 筛选。

## 13. 评价与统计

### 13.1 层级与权重

数据层级为：来源 → 原生组 → task/root → continuation → Reader bundle repeat。另记拟合 seed 与完整采集 seed。主宏指标仍为三个来源等权，Mu pair 一起评分和重采样。

主区间对完整原生组做来源分层、配对 bootstrap，建议10,000次。一个组中保留全部方法、预算、action seeds、pair成员和共享 Reader 引用。多次读取同一组不增加独立组数量。

噪声诊断在固定组下分别重抽 continuation 与每个 wire pool 的独立回答：每个 pool 只抽一次，结果共享到所有引用。不能对回填行独立 bootstrap；也不把拟合 seed 的重复输出作为更多任务。

### 13.2 主要比较与多重分析

执行前登记：主对比为 M−T，算法对比为 M−D，初始化对比为 M−S0，机制对比为 M−F。确认时最多保留两个预先指定的主对比，并采用相应多重检验控制；其余按探索性结果报告。

同时报告全任务、每来源、候选中证据完整的诊断子集。子集不得替代全任务指标。成功读取率、注意力敏感性和动作一致率均为机制指标，不能替代最终质量。

### 13.3 成本曲线

预登记材料预算点为 1024、1536、2048。先在 TRAIN 成本校准队列上检查实际请求长度与预算映射，不使用 DEV 质量挑阈值。最终以 provider 真实输入和调用数为准。

若两方法实际平均输入相差不超过5%，报告该匹配点；若没有匹配点，报告全部实测质量—成本点和不确定度。不能对未测预算的质量作插值来制造同成本胜利，也不能假设质量随材料预算单调增加。

端到端报告包括冷缓存、首次合法编码、Host、Reader、原生评分。进程启动和索引构建单列。主质量估计使用共享 pool 的请求引用时，不能把复用路径的零调用耗时混入新鲜端到端时延分布。

### 13.4 样本量与最小可检测效应

设来源 s 的原生组配对差标准差为 σ_s，确认组数为 n_s，则宏差方差近似：

\[
SE^2\approx\frac19\sum_s\frac{\sigma_s^2}{n_s}.
\]

用开发数据估计方差，在确认集曝光前计算目标效应、置信度和功效对应的 n_s。成本限制下可按 σ_s/√c_s 分配组数，同时保留每来源最小数量和等权宏指标。

仅作单个主对比的量级示例：若每来源配对差标准差约0.25，80%功效、双侧5%水平下，识别5pp宏差约需每来源66组，2pp约409组，1pp约1634组。多重对比调整后需重新计算。此为近似规划，不是实际 MiLAi 方差。64组/来源的确认例子不等于足以证明1pp提升。

若确认区间宽，写明可排除/不可排除的效果范围；不能把不显著称为非劣，也不能把增加同任务重复误称增加泛化样本。

## 14. GPU 与运行效率

### 14.1 资源模式

用户已说明可用两张 A100 40GB；最近报告还描述了 Reader 0/1、控制器 2/3 的运行配置。执行前查询实际物理设备与当前进程，按真实情况选择：

- **有独立 Reader 设备**：控制器资源中的一张做冻结编码与 Host 准备，另一张做 head 拟合或预登记拟合复验；Reader 独立批处理。
- **总共只有两张卡**：先运行控制器与 Host 生成完整终局请求，释放控制器，再由现有 Reader 完成评分，之后释放 Reader 训练 head。当前流程只在终局调用 Reader，这种分阶段执行可行；若中间操作新增 Reader 依赖，必须重新设计。

约4M head默认单卡训练。采用两卡 DDP 并不自动更快；优先用另一张卡承担独立阶段或复验，不人为重复计算维持利用率。

### 14.2 编码与数据管线

1. 对合法 query/object/version 去重，按 token budget 批量编码；长度分桶，减少 padding。
2. 预热和纯 head 拟合复用版本化冻结特征；只因合法内容或编码合同变化才重新编码。
3. 使用真正张量 batch 与合法动作 padding mask，不在每个 optimizer step 中循环逐 root 调用大型 encoder。
4. CPU 负责 Host、tokenization 与轻量预取；GPU 负责编码和前后向。pinned memory、异步搬运及 compile 仅在当前安装版本上用代表性 batch 测得收益后启用。[P12]
5. 冻结前向优先用 `no_grad`；若使用 `inference_mode`，确保保存给可训练 head 的缓存张量能参与其反向计算，必要时在该模式外重建普通张量。必须用真实批次反向验证。[P13]

保持当前可工作的 PyTorch/CUDA 环境，记录版本，不为本轮无必要地升级整套软件栈。

### 14.3 性能记录

至少记录有效非padding tokens/s、pairs/s、首次编码数、cache hits、CPU等待、GPU峰值、控制器分步时延、Reader吞吐、端到端p50/p95。

GPU-hours区分分配时长、进程驻留时长与实际计算活动；Reader和控制器分别汇总。每5–10秒低频采样设备状态即可，不需要为了证明使用GPU而增加密集日志。预计完成时间依据前一批已预算调用的实测吞吐更新，不能拿单请求p50乘总请求数当运行承诺。

## 15. Codex 工作包与接口

### 15.1 文件映射

下列路径相对 `MiLAi-Lab`；新入口名称为本轮待实现设计。

| 工作包 | 复用位置 | 新增或改造 |
| --- | --- | --- |
| WP0 证据与库存 | `control_r3_evidence.py`、报告与收据 | `runners/control_r4_inventory.py` |
| WP1 可见信息合同 | `methods/control_state_text.py`、`memory_token_policy.py` | `methods/memory_visibility_contract.py` |
| WP2 编码器迁移 | `methods/pretrained_control.py`、`FrozenPairs` | `methods/frozen_memory_pairs.py`，含feature_width |
| WP3 单教师数据 | `control_r3_warm.py`、Host replay | `runners/control_r4_teacher.py`，当前环境DAgger |
| WP4 面板与续走 | `control_r3_host.py`、`control_r3_rollouts.py` | `runners/control_r4_panels.py` |
| WP5 Reader统计池 | 既有Receipts与measure逻辑 | `runners/control_r4_wire_pool.py` |
| WP6 KL改进 | `policy_iteration_objective.py` | `methods/measured_policy_projection.py` |
| WP7 完整菜单拟合 | `control_r3_fit.py` | `runners/control_r4_fit.py`，批量目标接口 |
| WP8 实验与统计 | `control_r3_study.py`、`control_r3_report.py` | `runners/control_r4_study.py`、`control_r4_report.py` |
| WP9 运行入口 | `tools/run_memory_control_v13_r3.py` | `tools/run_memory_control_v13_r4.py` |

复用已验证的 Host、评分与物理账本，避免复制一套新环境。R3 原文件与产物保留，变更集中在 R4 模块，后续再根据验证情况抽取公共组件。

### 15.2 核心接口合同

```python
VisibleState = build_visible_state(host_snapshot, contract="r2_union_v1")
features = encoder.encode_visible_batch(visible_states)  # feature_width explicit
teacher = label_current_menu(host_snapshot.reference_online, teacher_identity)

panel = choose_panel(full_logp, legal_actions, seed)
terminal_records = prepare_continuations(host_snapshot, panel, frozen_policy, seeds)
pool = measure_exact_bundles(terminal_records, reader_contract, replicate_plan)
action_values = aggregate_values(panel, terminal_records, pool)

target = project_measured_actions(
    reference_logp=full_logp,
    measured_actions=panel.unique_actions,
    measured_values=action_values,
    kl_beta=0.05,
    kl_cap=0.02,
)
fit_result = fit_policy_targets(parent_checkpoint, targets, preserve_states, fit_config)
```

这是接口示意，不是已可运行的实现。接口必须显式传入 policy/Host/Reader/visibility identity；避免依赖可被其他阶段悄悄替换的全局目录。

### 15.3 建议 CLI

```bash
python tools/run_memory_control_v13_r4.py inventory --config configs/control_r4.yaml
python tools/run_memory_control_v13_r4.py audit --config configs/control_r4.yaml
python tools/run_memory_control_v13_r4.py teacher-data --config configs/control_r4.yaml
python tools/run_memory_control_v13_r4.py warm-fit --config configs/control_r4.yaml
python tools/run_memory_control_v13_r4.py verify --config configs/control_r4.yaml
python tools/run_memory_control_v13_r4.py study --tier startup --config configs/control_r4.yaml
python tools/run_memory_control_v13_r4.py study --tier full --config configs/control_r4.yaml
python tools/run_memory_control_v13_r4.py report --config configs/control_r4.yaml
```

`study` 负责按冻结 manifest 完成 prepare→measure→project→fit→下一轮，最后一次性自然评价。恢复时读取已有状态和收据，不重新执行已成功的物理调用。`--tier full` 不因为启动 DEV 点估计略负而自动禁止；其条件来自技术合同、初始化与可学习性诊断。

一个主orchestrator管理整个run。复用统一物理账本，在provider dispatch前按真实attempt数量原子预占tier及累计预算，Mu bundle按两次调用预占。所有worker使用同一预算账户；成功、已执行失败与未知暴露均需对账，恢复不重置计数，未知是否执行先reconcile再决定重试。无需另建多层锁系统，但阶段各自计数不能替代全run硬上限。

### 15.4 最小必要测试

1. 同 joint token IDs 的迁移 adapter 与旧 `_encode` 一致，769/768 宽度合同明确。
2. 未读正文干预不改变合法观察或 logits；真实 READ 后变化可见；预算与历史正确恢复。
3. 候选存储顺序置换不改变对应动作概率，真实交付顺序改变则可被表达。
4. 面板概率、KL与解析解正确；同分返回p、极小gap不走满上限、未测动作target保持不变。
5. R3-stratified在小菜单枚举下的期望/梯度与全量目标相符，重复draw和mandatory项处理正确。
6. 不同消息顺序、Reader版本或pair成员不能错误合并；同完整bundle确实共享统计。
7. Mu先算每rep完整pair原生分数再平均，以非线性反例核验。
8. 2+2fold不制造独立样本；不同bundle不暗中共用companion；跨轮不复用旧Reader答案充新样本。
9. 真实GPU批次有head梯度、冻结encoder无梯度；批量mask与逐状态参考一致。
10. 并发与恢复共用原子预算账户，收据、实际usage和恢复账本一致；统计重抽保留原生组与wire共享关系。

不为每个配置字段添加镜像测试。单元测试之后必须有三来源真实合法状态的小批次核验；这些核验使用已登记面板预算。

### 15.5 报告与状态

输出一个完整报告，不只输出最终分数：配置/来源、迁移诊断、数据规模与原生组、每轮采样/目标/拟合、全对照结果、成本曲线、共享统计效应、时延、算力、预算、负结果和确认资格。

建议状态字段分别记录：`implementation_verified`、`transfer_status`、`target_fit_status`、`development_effect`、`baseline_coverage`、`confirmation_status`。不能用一个 `TRAINING_COMPLETE` 同时表示代码跑完、训练有效和泛化已确认。

## 16. 失败时的自动诊断与后续研究

| 观察 | 下一步 | 该结果支持的解释 |
| --- | --- | --- |
| 同joint adapter不一致 | 修复权重、pooling、classifier、维度/精度或mask | 迁移实现问题 |
| TRAIN也无法拟合teacher | 检查输入损失、目标ID、batch与模型表达；一次受控多槽对照 | 可表达性或优化问题，尚未到收益学习 |
| TRAIN保真而学生访问状态失败 | 完成预登记DAgger，检查新菜单/已读分布 | 分布迁移问题 |
| greedy好、categorical差 | 检查teacher-action概率与探索平滑，继续分布拟合 | 解码分布问题 |
| q明显改变但学生KL不降 | 在既有targets上充分优化、验证mask/梯度和归一 | 拟合不足，不能归因于没有收益 |
| q几乎等于p | 检查效用差、panel mass、同wire率、成本项和候选覆盖 | 当前测量缺乏可用改进信号 |
| Reader噪声高 | 用预登记4rep面板和共享估计；必要时补独立回答 | 终局测量噪声 |
| continuation噪声高 | 增加独立续走seed，保留真实轨迹 | 策略未来路径不稳定 |
| suffix有效但cold无收益 | 检查向前课程、冷根覆盖与F对照；按固定比例继续 | 局部价值没有转移到自然起点 |
| D与M都改善、差异很小 | 承认主要收益来自初始化/数据/充分拟合，保留更简单方案 | 尚无新增更新规则优势 |
| pooled与independent几乎相同 | 报告别名率与噪声本来很低，弱化pooling创新主张 | 该机制在当前环境贡献有限 |
| 质量涨但成本/尾延迟差 | 报告完整frontier，优化实际瓶颈后新版本复验 | 尚未取得整体工程优势 |
| QR充分训练后明显更强 | 将其作为更强基线；下一版本研究迁移其能力 | 当前baseline难度判断需要更新 |
| 确认库存为零 | 完成DEV研究并准备独立数据；保持未确认状态 | 数据资格限制，不是训练失败 |

允许的首轮技术修订范围：修实现错误；修权重/菜单/观察合同；一次最终warm扩展至40epoch；一次有证据触发的1→4对象内表示对照。更改Reader、数据任务、奖励系数、主模型家族或最终评估规则需要新实验版本；旧负结果保留。

所谓“实现训练有效性”，应落实为数据、目标、优化和任务收益逐层证据。若独立对照最终不支持M优于简单方法，就如实收敛到有效的简单方法，而非继续增加组件以维持创新叙事。

## 17. 开发节奏与交接指令

建议按依赖组织前7个工作日，具体运行时由真实吞吐决定：

| 时间段 | 主要工作 | 必须可检查的产物 |
| --- | --- | --- |
| 第1日 | 固定身份、R3重算、信息与编码器审计 | audit与已定位差异 |
| 第2日 | 编码迁移、当前Host教师数据、首轮拟合 | 可加载S0、教师保真曲线 |
| 第3日 | 两轮DAgger、面板与wire统计池、数学核验 | 真实batch与完整targets |
| 第4日 | 启动验证的固定三轮 | 逐轮采集/拟合报告 |
| 第5–6日 | 充分训练、F/QR适配准备、资源优化 | 足量学习曲线及对照身份 |
| 第7日 | 固定DEV与frontier、误差分析、确认库存与功效 | 完整结果报告和下一步判断 |

F、QR充分训练、多采集种子与独立确认可能超过这个组织窗口，不以赶日程替代实验完整性。

### 给 Codex 的任务说明

> 以提交91993f5和本规划为起点，先读取现有R3源码及服务器原始产物，完成A0–A2，再按注册配置执行启动验证与充分训练。优先复用Host、评分器和账本。核心改动是训练后PQ-A编码迁移、合法信息并集、当前hybrid单教师DAgger、同轮完整Reader请求统计池、部分动作概率投影以及完整菜单拟合。所有新入口先实现并用真实批次核验，不能只提交规划或toy loss。保持原生组隔离，标清未知曝光。不要用少数更新或小DEV的不显著结果直接终止整个研究；按诊断分支修复并继续已配置工作。若结果不支持创新，提交完整负结果和有效简单基线。最终交付代码、配置、派生数据manifest、checkpoint、实测报告和可重建命令；只报告真实完成的训练与统计结论。

## 附录 A. 关键配置示意

完整可编辑配置随执行包提供；本段保留主文独立可用所需的关键值。

```yaml
study: milai_memory_control_r4
status: planned
base_commit: 91993f5b725903a42ef9bf2281bd337275ae1901
project_root: /cra/milai-experiments/v13-qrag
experiment_root: /cra/milai-experiments/v13-qrag/r4
dataset_root: /cra/milai-datasets/memory_control_v1
sources: [musique_full, qasper, personamem_v2]
reader: frozen_existing_contract
retriever: frozen_r2_hybrid
teacher:
  checkpoint: weights/round-models/a11-f11-PQ-A-6000/checkpoint
  utility_lambda: 0.1
  target: epsilon_smoothed_greedy
  epsilon: 0.005
representation:
  encoder_from: teacher_checkpoint
  pooling: teacher_pooler_plus_relevance
  feature_width: from_adapter
  visibility: r2_union_v1
  extra_global_2048_truncation: false
  object_tokens: 1
  head_width: 384
  head_layers: 2
  head_attention_heads: 6
warm:
  state_caps: [9000, 13500, 18000]
  per_group_new_state_caps: [6, 3, 3]
  epochs_each_stage: {min: 5, max: 20}
  final_stage_extension_max_epochs: 40
  optimizer_reset_after_data_growth: true
  batch_size: 128
  learning_rate: 0.0001
panel:
  mandatory: [current_handoff, reference_argmax]
  random_draws: 5_minus_number_of_unique_mandatory_actions
  replacement: true
  proposal_uniform_weight: 0.5
  reader_repeats: 2
  repeat_root_fraction: 0.25
  repeat_root_reader_repeats_by_continuation: [4, 2]
projection:
  objective: mean_utility_minus_kl
  kl_beta: 0.05
  kl_cap: 0.02
  outside_panel_target: unchanged_reference_probability
  utility_cost_weight: 0.05
  utility_cost_normalizer: 2048
fit:
  batch_size: 64
  learning_rate: 0.000025
  epochs: {min: 10, max: 40}
  conditional_max_total_updates: 400
  preservation_fraction: 0.2
  fit_seed: 11
  additional_fit_seeds: [23, 47]
study_tiers:
  startup: {initial_checkpoint: S0, roots_per_round: 48, rounds: 3, dev_groups: 48, hard_call_cap: 7500}
  full: {initial_checkpoint: S0, reset_round_index: true, roots_per_round: 192, rounds: 3, dev_groups: 120, hard_call_cap: 25000}
pool_namespace_contains_tier: true
primary_arms: [T, S0, D, M]
training_arms: [D, M]
extended_arms: [F, QR]
evaluation:
  action_seeds: [101, 202]
  reader_repeats: 2
  material_budgets: [1024, 1536, 2048]
  extra_budget_arms: [T, M]
  native_group_bootstrap_draws: 10000
  actual_input_matching_tolerance: 0.05
  confirmation_requires_unexposed_native_groups: true
```

此配置描述研究合同，不表示所有字段已被现有CLI支持。Codex必须在实现时提供字段校验与可读的resolved registration；不把配置文件能解析当作训练已经完成。

## 附录 B. 引用与可追溯来源

检索/核对日期：2026-12-02。优先使用原论文、会议论文集、作者代码和固定GitHub提交。以下事实用于设计，论文中的结果不当作MiLAi的实测收益。

### GitHub 固定证据

- **[G1] R3完整实测报告**：[MILAI_MEMORY_CONTROL_V13_R3_RESULTS.md](https://github.com/minguselandy/MiLAi/blob/91993f5b725903a42ef9bf2281bd337275ae1901/MiLAi-Lab/docs/MILAI_MEMORY_CONTROL_V13_R3_RESULTS.md)。
- **[G2] 原控制器与pooling**：[pretrained_control.py](https://github.com/minguselandy/MiLAi/blob/91993f5b725903a42ef9bf2281bd337275ae1901/MiLAi-Lab/src/milai_lab/methods/pretrained_control.py)。
- **[G3] 旧文本配额**：[control_state_text.py](https://github.com/minguselandy/MiLAi/blob/91993f5b725903a42ef9bf2281bd337275ae1901/MiLAi-Lab/src/milai_lab/methods/control_state_text.py)。
- **[G4] R3记忆表示与二次截断**：[memory_token_policy.py](https://github.com/minguselandy/MiLAi/blob/91993f5b725903a42ef9bf2281bd337275ae1901/MiLAi-Lab/src/milai_lab/methods/memory_token_policy.py)。
- **[G5] 预热输入与教师**：[control_r3_warm.py](https://github.com/minguselandy/MiLAi/blob/91993f5b725903a42ef9bf2281bd337275ae1901/MiLAi-Lab/src/milai_lab/runners/control_r3_warm.py)。
- **[G6] 拟合与更新**：[control_r3_fit.py](https://github.com/minguselandy/MiLAi/blob/91993f5b725903a42ef9bf2281bd337275ae1901/MiLAi-Lab/src/milai_lab/runners/control_r3_fit.py)。
- **[G7] 实际续走与Actor**：[control_r3_rollouts.py](https://github.com/minguselandy/MiLAi/blob/91993f5b725903a42ef9bf2281bd337275ae1901/MiLAi-Lab/src/milai_lab/runners/control_r3_rollouts.py)。
- **[G8] 统计与机制门槛**：[control_r3_report.py](https://github.com/minguselandy/MiLAi/blob/91993f5b725903a42ef9bf2281bd337275ae1901/MiLAi-Lab/src/milai_lab/runners/control_r3_report.py)。
- **[G9] R3运行入口与encoder来源**：[run_memory_control_v13_r3.py](https://github.com/minguselandy/MiLAi/blob/91993f5b725903a42ef9bf2281bd337275ae1901/MiLAi-Lab/tools/run_memory_control_v13_r3.py)。
- **[G10] R3已有优化目标**：[policy_iteration_objective.py](https://github.com/minguselandy/MiLAi/blob/91993f5b725903a42ef9bf2281bd337275ae1901/MiLAi-Lab/src/milai_lab/methods/policy_iteration_objective.py)。

### 方法依据

- **[P1] Ross, Gordon, Bagnell.** A Reduction of Imitation Learning and Structured Prediction to No-Regret Online Learning. **AISTATS 2011**. [论文集](https://proceedings.mlr.press/v15/ross11a.html)。
- **[P2] Abdolmaleki et al.** Maximum a Posteriori Policy Optimisation. **ICLR 2018**. [原论文](https://arxiv.org/abs/1806.06920)；[会议页面](https://openreview.net/forum?id=S1ANxQW0b)。
- **[P3] Laroche, Trichelair, Tachet des Combes.** Safe Policy Improvement with Baseline Bootstrapping. **ICML 2019**. [论文集](https://proceedings.mlr.press/v97/laroche19a.html)。
- **[P4] Humeau et al.** Poly-encoders: Transformer Architectures and Pre-training Strategies for Fast and Accurate Multi-sentence Scoring. **ICLR 2020**. [原论文](https://arxiv.org/abs/1905.01969)。
- **[P5] Santhanam et al.** ColBERTv2: Effective and Efficient Retrieval via Lightweight Late Interaction. **NAACL 2022**. [ACL Anthology](https://aclanthology.org/2022.naacl-main.272/)。
- **[P6] Sorokin et al.** Q-RAG: Long Context Multi-Step Retrieval via Value-Based Embedder Training. **ICLR 2026**. [官方论文集](https://proceedings.iclr.cc/paper_files/paper/2026/hash/372dee09e0c3c17df69d990b4735adac-Abstract-Conference.html)；[作者代码](https://github.com/griver/Q-RAG)。
- **[P7] Yan et al.** Memory-R1: Enhancing Large Language Model Agents to Manage and Utilize Memories via Reinforcement Learning. **ACL 2026**. [ACL Anthology](https://aclanthology.org/2026.acl-long.583/)。
- **[P8] Wang et al.** Mem-α: Learning Memory Construction via Reinforcement Learning. **2025预印本，本文件未确认正式录用**. [arXiv](https://arxiv.org/abs/2509.25911)。
- **[P9] Zhang et al.** MemRL: Self-Evolving Agents via Runtime Reinforcement Learning on Episodic Memory. **2026预印本，本文件未确认正式录用**. [arXiv](https://arxiv.org/abs/2601.03192)。
- **[P10] Yang, Kautz, Hatamizadeh.** Gated Delta Networks: Improving Mamba2 with Delta Rule. **ICLR 2025**. [官方论文集](https://proceedings.iclr.cc/paper_files/paper/2025/hash/4904fad153f6434a7bcf04465d4be2cc-Abstract-Conference.html)。
- **[P11] Peters et al.** Relative Entropy Policy Search. **AAAI 2010**. [官方PDF](https://cdn.aaai.org/ojs/7727/7727-13-11257-1-2-20201228.pdf)。

### 工程依据

- **[P12] PyTorch官方性能调优与数据加载说明**：[Performance Tuning Guide](https://docs.pytorch.org/tutorials/recipes/recipes/tuning_guide)；[DataLoader](https://docs.pytorch.org/docs/stable/data.html)。执行时以本机已安装版本为准。
- **[P13] PyTorch官方inference_mode约束**：[inference_mode](https://docs.pytorch.org/docs/stable/generated/torch.autograd.grad_mode.inference_mode.html)。冻结特征用于可训练head时，需要验证autograd兼容性。

---

**文档完成状态**：方案、理论边界、开发工作包、数据合同、训练量、预算、对照、统计与失败分支已定义；R4实现、训练和收益尚待执行。R3的已知结果和未解决问题保留为起点，不能用本规划中的预期取代实测。



