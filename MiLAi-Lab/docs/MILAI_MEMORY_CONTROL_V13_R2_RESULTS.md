# MiLAi V13-R2 完整开发结果

本轮保留 8 份全参数拟合和 24 份完整 checkpoint。三种子 TUNE605 上，ADV-X 相对 ADV-S 的宏质量差为 **-0.12 点**，条件于现有权重的原生组 95% 区间为 [-1.14, +0.92]，种子与原生组联合敏感性区间为 [-1.57, +1.32]。本轮新结算 8,646 次 Reader 请求。相近输入的主矩阵中，冻结 PQ-A 的质量最高，实际检索迁移给它带来了最大的自然质量点增益。三个拟合种子共用同一套采集数据。就现有开发结果而言，没有证据支持用 ADV-X 取代最强的冻结基线。检索迁移是本轮唯一启用的可选扩展。

## 真实自然任务结果

表中的质量以百分点表示，完整题对参与 MuSiQue 原生门控。输入为三来源等权的实际 provider 每题均值，时延为真实端到端稳态毫秒。

| 部署 | λ | MuSiQue | QASPER | Persona | 宏质量 | 输入 | 相对 B1 | p50 | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B1 | — | 16.00 | 27.29 | 28.00 | 23.76 | 1211.9 | +0.00% | 1080 | 1601 |
| DQ-R1 | 0.2 | 20.18 | 34.21 | 22.00 | 25.47 | 1207.6 | -0.35% | 1308 | 1955 |
| PQ-A-R1 | 0.1 | 21.74 | 34.67 | 24.00 | 26.80 | 1271.2 | +4.89% | 1238 | 1826 |
| abs_s | 0.02 | 18.67 | 30.09 | 24.00 | 24.25 | 1309.8 | +8.08% | 1368 | 2291 |
| adv_s | 0.0 | 13.74 | 35.59 | 22.00 | 23.78 | 1240.3 | +2.34% | 1111 | 1925 |
| adv_x | 0.0 | 17.74 | 34.69 | 24.00 | 25.48 | 1254.9 | +3.54% | 1101 | 1765 |

ADV-X − ADV-S 为 +1.70 点，原生组配对 95% 区间 [−2.44,+6.20]。ADV-X − DQ 为 +0.01 [−4.60,+4.30]。ADV-X − PQ-A 为 −1.33 [−6.14,+3.80]。ADV-X 和 ADV-S 的 λ 同为 0，58/150 题的最终交付不同。原菜单上最强的质量点属于冻结 PQ-A。

ABS-S 的原始主点超出预算容差。预先登记的另一个 λ=0.05 在同一 DEV150 上实付 150 次，得到 22.01 点及每题 773.7 个输入 token，相对 B1 为 −36.16%。与 λ=0.02 的已测点一起形成实际预算夹逼，两点均保留。[六配置结果、读取分布与区间](/cra/milai-experiments/v13-qrag/r2/natural/primary/curve/results.json) [材料覆盖](/cra/milai-experiments/v13-qrag/r2/natural/primary/curve/material-coverage.json) [MuSiQue 题对收益与退化](/cra/milai-experiments/v13-qrag/r2/natural/primary/curve/musique-sufficiency.json) [预算夹逼](/cra/milai-experiments/v13-qrag/r2/natural/brackets-f11/curve/results.json) [质量与时延图](/cra/milai-experiments/v13-qrag/r2/figures/natural-quality-cost.pdf) [机制曲线](/cra/milai-experiments/v13-qrag/r2/figures/paired-development.pdf)

## 共同数据与核验

首轮检验三个问题。ABS-S 和 ADV-S 比较质量优势的参数化，ADV-S 和 ADV-X 比较同一候选在不同已读状态下的监督。三种学习方法还须与冻结的 DQ、PQ-A 和四读规则 B1 在实际 Reader 输入、质量和时延上比较。六配置 DEV150 和完整 TUNE605 已闭合。

| 已完成项目 | 观测结果 |
| --- | --- |
| R1 共同 TRAIN 池 | 1,678 个状态，5,138 个已测终局，3,460 个可监督的 READ−HANDOFF 质量差 |
| 终局来源 | 5,138 个结果已从原始 focal 和必要的 companion 收据重算 |
| 旧反转题的输入覆盖 | 5 题、10 个状态的目标候选序列都保留了完整的已交付材料和候选文本 |
| P1 条件采集 | 各来源 32 个 TRAIN 和 16 个 DEV 单元，144 个单元均有完整四分支 |
| P1 独立复测 | 各来源 4 个单元，合计 12 个四分支复测 |
| P1 物理请求 | 684 个不同账本槽和 684 个 provider 响应 ID，148 个复用回复已对回原 wire |
| P1 状态差异 | TRAIN 有 17/96 个非零质量优势差，DEV 有 10/48 个。P1 的 144 对状态中没有步数和剩余预算均完全匹配者 |

早期 16 批测量使用了旧包保存的历史字段。随后发现 63 个旧包省略该字段，按 R1 规则从真实路径恢复后，63 个状态的实际编码发生变化，其中 23 个曾进入这次吞吐测量。正式输入使用修订缓存，早期测量另保留在 `fits/profile-f11`。

P2 保持三来源和提案配额。互补提案在全部可供读取的兄弟路径中先比较剩余预算，再比较候选与已读材料的词项重合差。MuSiQue 的 51 个互补提案中有 5 对预算完全相同，其余 46 对和另一状态的预算差不超过 32 个 token。不同步数或不同预算的测量只能解释为完整状态下的条件差异。

P2 的追加 384 个 TRAIN 单元与 24 个完整独立复测已完成，实付 1,776 次请求。两阶段共得到 480 个完整 TRAIN 单元、960 个上下文和 1,920 个主终局，采集共实付 2,460 次。三个来源各有 160 个单元，得到非零质量优势差的单元数分别为 MuSiQue 13、QASPER 79、Persona 13。三个来源的原生组数分别为 160、160、65。Persona 中 35 组各有两个单元，30 组各有三个。16/480 个 TRAIN 单元和 0/48 个 DEV 单元精确匹配了步数与剩余预算。[条件数据](/cra/milai-experiments/v13-qrag/r2/conditional-data.json)

修订输入的 16 批复测处理约 48,840 个有效 token/s，峰值已分配张量显存 6.92 GiB，CUDA 分配器峰值预留 20.72 GiB。三例逐根与批量前向的实选动作一致。正式共同池为 2,638 根、7,058 个实测终局和 4,420 个有标签的 READ−HANDOFF 比较。7,058 个终局已逐一与付费收据对账。另按来源和采集轮次抽取真实轨迹，重放了 513 条主任务终局和 96 条不同的配对成员请求，核对完整 Reader 输入。[终局对账](/cra/milai-experiments/v13-qrag/r2/train-pool/terminal-reconciliation.json) [真实轨迹重放](/cra/milai-experiments/v13-qrag/r2/continuation-replay-audit.json)

3,665 个可跨状态匹配的候选机会中有 480 个具备四个已测终局。固定 TRAIN 批次的优势系数为 0.83882，跨状态系数为 0.44592。11 个非零支持批次上，两项初始 logit 梯度范数之比的中位数为 0.25。[吞吐记录](/cra/milai-experiments/v13-qrag/r2/fits/profile-replayed-f11/updates) [系数及批次出处](/cra/milai-experiments/v13-qrag/r2/gradient-calibration.json)

第 2 轮 checkpoint 已在 ABS-S 和 ADV-S 上实际保存并重载。48 个未拟合单元上的来源宏平均质量优势 MAE 分别为 0.1386 和 0.1474，冻结 DQ 为 0.1923。相同 λ=0.05 的已测动作对上，regret 分别为 0.0962 和 0.0955，冻结 DQ 为 0.0485。在这一批状态把模型质量差替换成已测质量差，两种新臂的有限动作 regret 均为零。仅替换成本差后，分别为 0.1011 和 0.0955。该替换用到了终局观测，仅用于解释开发误差。[配对分解](/cra/milai-experiments/v13-qrag/r2/early-epoch-2-two-fits.json)

所有增益以同一冻结 pi0-fixedcontext-4 的完整终局为目标。如果该策略遗漏后续必需读取，当前监督不能识别其他后续策略的潜在收益。控制器的 2,048-token 序列上限和 Reader 的 2,048-token 材料预算分别执行。实际训练来源权重为 MuSiQue 0.60、QASPER 0.30、Persona 0.10，采用原生组归一和四头 bootstrap。

## 六轮拟合与已付终局

ABS-S、ADV-S、ADV-X 各进行了 498 次更新、15,828 次状态曝光。逐批身份对比证实三臂的 2,638 个根在每轮都恰好出现一次，顺序一致。每臂 306,375,945 个参数全部可训练。三份模型各保留第 2、4、6 轮权重。完整真实 32 根批次上的逐根、批量加权损失分别为 0.079402 和 0.079392，首动作与 π0 终局请求均有 0/32 个变化。[权重和模型语义](/cra/milai-experiments/v13-qrag/r2/model-inventory.json) [完整批次核对](/cra/milai-experiments/v13-qrag/r2/full-batch-parity.json)

| 第 6 轮，48 个开发单元 | 局部优势 MAE | 跨状态差 MAE | 有限动作 regret | 净负时仍读取 | 净正时交接 |
| --- | ---: | ---: | ---: | ---: | ---: |
| ABS-S | 0.1451 | 0.1023 | 0.0737 | 16/79 | 12/17 |
| ADV-S | 0.1629 | 0.1038 | 0.0894 | 5/79 | 15/17 |
| ADV-X | 0.1649 | 0.1066 | 0.0895 | 6/79 | 15/17 |

前三个数值均为来源宏平均，决策比较固定 λ=0.05。ADV-X 相对 ADV-S 的跨状态 MAE 差为 +0.00275，配对原生组 95% 区间为 [+0.00044,+0.00533]。两者完整合法菜单动作在 2/96 个状态上不同。48 个 DEV 单元中有 5 个观测净收益反转。独立复测未覆盖其中的反转单元。[机制配对表](/cra/milai-experiments/v13-qrag/r2/mechanism-epoch-6.json) [复测与方向机会](/cra/milai-experiments/v13-qrag/r2/noise-and-opportunities.json) [多跳与可答性分层](/cra/milai-experiments/v13-qrag/r2/multihop-support.json)

预先登记的 99 个 CALIBRATION 任务上，B1 的来源宏平均完整请求输入为 1,124.8 tokens。ABS-S、ADV-S、ADV-X、DQ-R1、PQ-A-R1 分别选择 λ=0.02、0、0、0.20、0.10。相对 B1 的输入偏差依次为 +10.73%、+5.14%、+4.71%、−0.96%、+3.37%。前两项超出预定容差，登记保留相邻预算点。实际 DEV150 比较使用冻结的单一读出。[成本选择](/cra/milai-experiments/v13-qrag/r2/calibration/primary/selected.json)

三个拟合种子在相同的 48 个 DEV 原生组上，ADV-X − ADV-S 的跨状态 MAE 差为 +0.00149，种子与原生组联合 95% 区间 [-0.00028, +0.00372]。regret 差为 -0.00010，联合区间 [-0.00087, +0.00022]。这些测量共同约束跨状态机制的泛化主张。[三种子机制复核](/cra/milai-experiments/v13-qrag/r2/mechanism-three-seed.json)

## 候选召回诊断

在固定的 DEV150 上，短片段 BM25 的完整标注证据 top8 覆盖为 MuSiQue 10/25、QASPER 27/39、Persona 8/48。仅加入相邻词组与复合数值后分别为 10/25、29/39、7/48。加入冻结 GTE 的 CLS 余弦排序、等权倒数排名融合及原文位置去重后，分别为 14/25、33/39、11/48。相对原始短索引，两个备选方法的来源宏平均覆盖差分别为 +1.01 和 +12.54 个百分点。分母仅包含有可用完整标注的任务，覆盖测量位于操作和材料上限之前。

这次计算处理了 14,835 个任务内页面，缓存了 4,969 段不同的公开索引文本，使用 4 个 CPU 线程，墙钟约 637 秒，未新增 Reader 请求。真实任务迁移保留主矩阵中对应模型的权重和部署 λ，比较了同一 150 题上的材料交付、质量、输入与时延。[召回实测](/cra/milai-experiments/v13-qrag/r2/retrieval-focus/screen.json) [迁移登记](/cra/milai-experiments/v13-qrag/r2/retrieval-focus/transfer-rule.json)

### 固定模型的真实检索迁移

三个部署均使用主矩阵的原权重及 λ。表中区间按同题原生组配对，两个评价时窗相继执行。

| 部署 | 原宏质量 | 迁移宏质量 | 配对差及 95% 区间 | 原／新输入 | 原／新稳态 p50 毫秒 |
| --- | ---: | ---: | --- | --- | --- |
| B1 | 23.76 | 25.55 | +1.78 [-3.65,+6.59] | 1211.9 / 1128.5 | 1080 / 1023 |
| adv_x | 25.48 | 26.71 | +1.23 [-3.54,+5.47] | 1254.9 / 1267.6 | 1101 / 1167 |
| PQ-A-R1 | 26.80 | 31.49 | +4.69 [-0.39,+10.09] | 1271.2 / 1275.0 | 1238 / 1277 |

完整 450 次迁移请求均已结算。MuSiQue 上 B1、ADV-X、PQ-A 的质量分别下降 2.26、4.00、4.00 点，尽管三个部署交付完整标注证据集的数量均增加。PQ-A 在 QASPER 和 Persona 上分别增加 8.07、10.00 点。这种来源差异限制了平均收益的解释。[分来源及题对门控](/cra/milai-experiments/v13-qrag/r2/natural/retrieval-f11/curve/source-effects.json) [检索迁移图](/cra/milai-experiments/v13-qrag/r2/figures/retrieval-transfer.pdf)

8,823 段不同公开文本的索引占 29,508,243 字节，构建及验证约 1,064 秒墙钟、4,059 秒 CPU。150/150 个开发排序按公开文本重建一致，实际三臂共 450 条菜单与交付已重放核对。[迁移原生质量、实际成本与材料](/cra/milai-experiments/v13-qrag/r2/natural/retrieval-f11/curve/retrieval-transfer.json)

## 完整 TUNE 与三个拟合种子

DEV150 初筛时，ADV-X 和 ADV-S 的实际输入都落在 B1 的 ±5% 内。两者的训练差别是跨状态损失，质量差的区间包含正、负两个方向。据此在读取检索迁移结果前登记了三种子的完整开发比较，冻结 PQ-A 作为初筛最强的参考。[当时的入选与预算依据](/cra/milai-experiments/v13-qrag/r2/development-selection.json)

候选 ADV-X 和同容量对照 ADV-S 使用相同一次采集数据，每个种子读取相应 DQ6k 父模型，按同一成本选择程序冻结 λ。表中区间来自原生组配对。与 DEV150 互斥的 455 题包括 168 个完整开发组，它们仍属开发角色。

| 种子 | ADV-X / ADV-S λ | ADV-X / ADV-S 宏质量 | ADV-X / ADV-S 实测平均输入 | ADV-X − ADV-S 及 95% 区间 | 455 题切片质量差 |
| ---: | ---: | ---: | ---: | --- | ---: |
| 11 | 0.0 / 0.0 | 26.64 / 26.15 | 1270.6 / 1236.8 | +0.48 [-1.37, +2.15] | -0.07 |
| 29 | 0.02 / 0.02 | 26.79 / 27.01 | 1083.9 / 1082.7 | -0.22 [-1.84, +1.46] | -0.18 |
| 47 | 0.02 / 0.02 | 27.23 / 27.84 | 1114.7 / 1066.5 | -0.61 [-2.49, +1.37] | -0.17 |

三种子合并后，455 题切片差为 -0.14 点 [-1.46, +1.10]，种子与组联合区间为 [-1.87, +1.45]。三个拟合衡量拟合随机性，共享采集数据。完整 TUNE605 上，ADV-X 相对 ADV-S 平均多用 2.45% 的 Reader 输入，种子与组联合 95% 区间为 [+0.07%, +4.71%]。已付历史记录还支持一个完全相同的 DQ 6k seed11、λ=0.20 TUNE605 锚，其宏质量为 26.84。未找到与本轮 PQ-A λ=0.10 完全相同的历史 TUNE605 部署。[开发冻结](/cra/milai-experiments/v13-qrag/r2/development-freeze.json) [种子与组区间图](/cra/milai-experiments/v13-qrag/r2/figures/development-seed-contrasts.pdf) [历史锚](/cra/milai-experiments/v13-qrag/r2/historical-tune-anchors.json)

seed11 中有一次外层终止信号。原任务块已有 8 次请求结算，恢复后完成余下 8 次。B1 有一条已付 MuSiQue 首次请求缺少答案与 usage，原宏质量范围 25.28–25.61。以独立同 wire 新答案与既有题对成员计分，B1 敏感性宏质量为 25.48。三种子 ADV-X 相对这一补测参考为 +1.41 点 [-0.96, +3.89]，种子与组联合区间 [-1.16, +4.03]。原始缺测、跨时窗加载缺测和新增费用分别保留。以补测补齐的 B1 输入为参考，seed11 的 ADV-X／ADV-S 偏差为 +9.37%／+6.46%，seed29 为 −6.70%／−6.80%，seed47 为 −4.05%／−8.20%。实际 TUNE 输入未在每个种子上都落入 ±5% 容差。[结算恢复](/cra/milai-experiments/v13-qrag/r2/tune-seed11-window-recovery.json) [补测及用量](/cra/milai-experiments/v13-qrag/r2/supplements/tune-f11/result.json)

### 已读集合与粒度对照

初筛 ADV-X 有 69 次在同对象更高粒度可用时选了较低粒度，涉及 47 题。NoSet 去除已读材料语义，并保留序列 token 数、预算、操作历史标识、合法菜单、数值特征及真实监督，重新完成相同曝光。最高粒度对照在每个实际状态沿用控制器的停止或对象选择，并将所选对象的读取调整至最高合法粒度。三者均在同一 DEV150 上实际部署，使用各自的 CALIBRATION 成本读出。

| 配置 | λ | 宏质量 | 相对 ADV-X 的差及 95% 区间 | 实际平均输入 | 稳态 p50 毫秒 |
| --- | ---: | ---: | --- | ---: | ---: |
| adv_x | 0.0 | 27.20 | reference | 1254.9 | 1108 |
| adv_x-NoSet | 0.0 | 22.17 | -5.03 [-10.64, +0.21] | 1288.1 | 1182 |
| adv_x-highest | 0.0 | 25.46 | -1.74 [-5.72, +1.22] | 1267.1 | 1061 |

NoSet 与最高可用粒度相对同窗口 ADV-X 分别改变了 125/150 与 27/150 个最终材料包。候选和原始 DEV150 的终局请求有 150/150 个完全相同，独立重复回答的宏质量差为 1.72 点。

去掉已读语义的部署使用了约 2.65% 更多输入，质量点估计低 5.03 点，相应区间跨零。候选优于最高粒度的点估计也未得到区间确认。候选本身的同 wire 重复变化与初筛 ADV-X 对 ADV-S 的 1.70 点差值量级相近。

[输入消融核验](/cra/milai-experiments/v13-qrag/r2/noset-input-audit.json) [真实三配置](/cra/milai-experiments/v13-qrag/r2/natural/controls-f11/curve/results.json) [候选重复测量](/cra/milai-experiments/v13-qrag/r2/natural/controls-f11/curve/candidate-repeat.json) [实际合法粒度](/cra/milai-experiments/v13-qrag/r2/natural/controls-f11/curve/actual-granularity.json) [额外拟合与评价命令](/cra/milai-experiments/v13-qrag/r2/run-development.sh)

## 费用与计算

P1 为 684/960，P2 为 2,676/3,204，P3 为 4,836/5,000，默认研发周期共 8,196/9,164。混合检索迁移另计 450/450。继承 R1 的 110,072 次项目结算后，累计 118,718 次，可核对 118,717 个不同 provider 响应 ID。本轮可核对 8,645 个不同响应 ID，未知收费预留为 0。R2 观测到 10,374,365 个输入、429,772 个输出 token，分别覆盖 8,645、8,645 条 provider 用量记录。

正式拟合累计记录 6.04 小时 CUDA 更新，设备驻留窗口 6.86 小时。控制器使用物理 A100 2、3，既有 TP2 Reader 使用 0、1。原始成本校准进程驻留 923.7 秒。独立资源复测在 852.0 秒内完成 2,574 次完整请求组装，实发 Reader 请求 0 次。逐项比较原轨迹、材料 token 数和完整输入量，共有 0 个配置内任务记录发生变化，控制器前向实测 190.9 秒。Reader token、控制器计算、服务等待、索引构建与端到端时延分别报告，未将 token 直接折算为货币或整机 GPU 成本。[最终账本](/cra/milai-experiments/v13-qrag/r2/final-accounting.json) [分来源、工作量与时延 CSV](/cra/milai-experiments/v13-qrag/r2/natural-deployments.csv) [校准驻留](/cra/milai-experiments/v13-qrag/r2/calibration/primary/worker-resources.json) [校准计算复测](/cra/milai-experiments/v13-qrag/r2/calibration/primary-resource-replay/workload.json)

## 权重位置

全部权重的原生逻辑大小为 29.41 GB，持久化负载为 14.42 GB，其中 23 份采用可逆格式。

为在 `/cra` 容纳完整后续种子，已结束的 8 份 seed11 权重按同一父模型的字节差分无损归档，总逻辑大小 9.80 GB、实际归档负载 4.58 GB。每份先完整还原，逐字节与原文件对比。ADV-X 的 seed11 第 6 轮保留原生 `control.pt`。其他归档 checkpoint 仍可用 `PretrainedControl.load` 直接加载，也可调用恢复脚本生成原格式文件。同一部署窗口只需解包一次。[实际归档清单](/cra/milai-experiments/v13-qrag/r2/primary-intermediate-storage.json) [恢复脚本](/cra/milai-experiments/v13-qrag/r2/restore-snapshot.sh)

## 数据和复现

共同池及配对数据见 [D0 目标](/cra/milai-experiments/v13-qrag/r2/d0/target.json)、[终局核对](/cra/milai-experiments/v13-qrag/r2/d0/terminal-reconciliation.json)、[历史还原](/cra/milai-experiments/v13-qrag/r2/visibility/replayed/history-restoration.json)、[P1 实付汇总](/cra/milai-experiments/v13-qrag/r2/collect-pilot/accounting.json) 和 [P2 完整结算](/cra/milai-experiments/v13-qrag/r2/collect-main/accounting.json)。

参数、设备、工作目录与阶段命令见 [实验协议](/cra/milai-experiments/v13-qrag/r2/protocol.json)、[执行记录](/cra/milai-experiments/v13-qrag/r2/commands) 和 [复现脚本](/cra/milai-experiments/v13-qrag/r2/reproduce.sh)。新增实验数据和模型的根目录是 `/cra/milai-experiments/v13-qrag/r2`。父权重和已付反馈通过其原有位置读取。既有原生数据库使用 `/cra/milai-datasets/memory_control_v1_2` 入口，实际只读来源位于原有 `/data` 卷。实验以数据库角色、真实轨迹、逐项合同、账本和张量读出进行核对，SHA 校验关闭。

将当前登记库存与 R1 七个已完成部署的任务清单逐组核对后，610 个可登记原生组均已在 R1 确认中曝光。另有 349 个 RESERVED 组，全属已有预留归属的 MuSiQue。三来源合格新组数均为零，本轮独立确认使用 0 次 Reader 请求。上文所有区间反映开发阶段证据。现有库存无法估计新确认集上的效应或功效。[组级库存](/cra/milai-experiments/v13-qrag/r2/confirmation-inventory.json) [实际部署清单交叉核验](/cra/milai-experiments/v13-qrag/r2/confirmation-capacity-check.json)


主矩阵、成本夹逼、检索迁移和三种子开发的实际命令按执行阶段保存。检索迁移沿用原权重，未将改变后菜单上的旧标签用于训练。数据扩量、采样效率和另起架构的可选预算均未启用。[初筛与采集](/cra/milai-experiments/v13-qrag/r2/reproduce.sh) [额外预算点](/cra/milai-experiments/v13-qrag/r2/brackets/run.sh) [检索候选筛查](/cra/milai-experiments/v13-qrag/r2/retrieval-focus/run.sh) [公开索引重建](/cra/milai-experiments/v13-qrag/r2/retrieval-focus/build-index.sh) [检索迁移](/cra/milai-experiments/v13-qrag/r2/retrieval-focus/transfer.sh) [三种子与消融](/cra/milai-experiments/v13-qrag/r2/run-development.sh)

[全部保留权重](/cra/milai-experiments/v13-qrag/r2/retained-models.json) [执行与费用闭合](/cra/milai-experiments/v13-qrag/r2/finalize-cycle.sh) [回归测试](/cra/milai-experiments/v13-qrag/r2/final-regressions.log) [依赖边界](/cra/milai-experiments/v13-qrag/r2/branch-boundaries-final.log)

实现位于本地 Lab 分支 `feat/memory-control-v13-r2-20261201`，固定 R1 提交 `3c1318a2` 为回滚基点。已在独立变更中补齐两个 memory 模块的来源登记，并将冻结选项读取下沉至数据层供构建器与运行时共用。验证范围为相关真实运行、离线回归、静态检查及 Lab 依赖边界。Product 的接口、权限及 Canonical 行为保持原合同。

[计划逐项核验](/cra/milai-experiments/v13-qrag/r2/plan-evidence-audit.json)
