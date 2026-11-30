# MiLAi V13-R1 实验结果

截至北京时间 2026-11-30 11:44，6k 八臂同期比较与入选两臂的 12k 读出均已完成。12k 的 DQ、PQ-A 在完整 TUNE605 上分别为 27.76、27.98 分。PQ-A 的 Reader 输入按三来源等权少 12.76%，按 605 题总量少 12.80%，宏质量差的原生组 95% 区间为 [−2.56, +3.09] 个百分点。DQ 的 24k 权重已完成拟合并通过重载校验，PQ-A 已收齐本轮 12,000 次新增反馈，正在以自己的 12k 权重继续拟合。最终方法和独立确认仍待开发选择。

## 2026-11-28 接手与费用

北京时间 22:24 接手 V13。原生 REF 训练已正常退出，优化器记录至 10,000。旧调度器、12k 轮次驱动和 QR 训练、读出进程仍在等待。主均匀臂当时没有正式新增包，QR 正式收据为零。R1 从 V13 工作树建立独立分支，使用原有实验目录、S1、warm、角色表、模型和 Reader 服务。训练资源为 GPU2/3 的两张 A100 40 GB，既有 Reader 常驻 GPU0/1。实验按串行窗口执行。下载和新增模型、收据均位于 /cra。使用既有数据别名，实验内容校验关闭 SHA。

校验 PID、命令行、所属目录和收据后退出旧的无限期调度和超出第一阶段预算的队列。旧均匀子进程随驱动退出，在零新增收据处从相同协议接续。22:33 在完整包及 Reader lease 释放处交接。77 个包、269 次新增，累计项目账本 5,373 次，观察到 5,373 个不同 provider 响应 ID，未知费用和在途标记均为零。据此接手起点为 5,104。项目账本包含采集及其他研发读出。第一阶段训练新增上限 14,000，DEV150 新增上限 1,200。[首窗口账本](/cra/milai-experiments/v13-qrag/r1/first-window-project-cost.json)

正式 QR 的旧进程从首份 phase-wait 记录至交接经过 62.11 小时，当时处于模型分配之前。两次 warm 模型落盘后，持久 /cra 分区普通账户可用空间为 0，本作业实际写入账户可用物理空间约 48 GiB。QR 的原有续训写入器预留 4 GiB 物理余量。暂存和持久权重按各自挂载点计量。

TRAIN 角色按实际数据库统计，MuSiQue 39,848 题、19,924 对，QASPER 2,593 题、888 篇，Persona 1,460 题、65 人。fresh 角色分别为 502/251、569/160、4,994/199 题/组，共 6,065 题、610 组。确认库此前仅检查角色计数。[角色读出](/cra/milai-experiments/v13-qrag/r1/source-role-counts.json)

## 原版 REF 完整曲线

原调度依赖的终评脚本递归寻找 config.yaml，误入 retrieval/initial。R1 将训练配置定位限制到上游运行根目录，并沿用已注册初始化的 E5 路径。复用已完成的初始化读出，实际执行 best 和 final 两次原生检索评价。22:37 汇总了完整 101 个验证点和三个权重在相同 300 题上的逐题结果。[原生 REF 结果](/cra/milai-experiments/v13-qrag/ref/official-musique-tune300-seed42-replay-20261126/Nov26_01-06-20_QRAG_musique/reference-result.json)

| 优化器更新 | 支持集 F1 | 完整覆盖 | 相对初始化的 F1 差与逐题配对 95% 区间 |
| ---: | ---: | ---: | ---: |
| 0 | 0.51594 | 86/300 | 基准 |
| 3,700 | 0.77934 | 200/300 | +0.26340 [0.22452, 0.30378] |
| 10,000 | 0.74044 | 176/300 | +0.22450 [0.18548, 0.26345] |

固定 MuSiQue-Ans TUNE300 上，最终支持 F1 比开发集最佳点低 0.03890，95% 区间为 [−0.06514, −0.01325]。最佳点在同一队列上选择。原生 REF 训练共 960,000 个 critic transitions，单 GPU 作业 48.5043 小时，三权重检索读出合计 0.0992 GPU 作业小时（包含早期初始化尝试）。本轮新执行 best 111.13 秒和 final 108.62 秒，新增 Reader 请求为零。

## 停止判断的开发诊断

开发队列为已曝光 36 个原生组的 72 个状态，在原始合法观察上比较一个实测 READ 和 HANDOFF。61 个状态读取的实测净收益为负，另有 11 个为正。2k DQ 过读 52/61，PQ 过读 55/61，两者误停均为 0/11。有限动作对平均 regret 分别为 0.08208 和 0.08312。每个来源均有 24 个状态。

已有 PQ CUDA 读出中，55 个实际过读状态的平均有符号净收益误差为 +0.16819，分解为质量增益高估 +0.13096 和相对成本低估 +0.03723。MuSiQue、QASPER、Persona 的过读数量分别是 16、16、23。分歧采样正分只覆盖 5 次过读与 3.166% 的有限池 regret，其余 50 次错误中四头同向。跨模型误差对比使用共同 72 个状态的补充读出。[实测采样信号](/cra/milai-experiments/v13-qrag/evidence-diagnostic/warm-11-sampler-signal-cuda.json)

同一自然 DEV150 上，已标注完整证据在候选 8/16/32 内的可达数分别为 MuSiQue 10/15/25（25 题）、QASPER 27/34/37（39 题）、Persona 8/10/20（48 题）。统计先于操作与 token 预算约束。主实验保持评分 8 个对象。[离线可达实测](/cra/milai-experiments/v13-qrag/natural-dev150-reachability.json)

原有同 seed 独立请求给出了 Reader 波动的实测参照。在相同 150 个完整请求上，B1 有 59 条回复文本变化、21 条单题质量变化，冻结 GTE 分别为 37 条、6 条。两次部署的三源宏质量差分别为 −2.594 和 +0.068 个百分点。每个方法都有 300 个不同 provider 响应 ID，原生组仍为同一批 54 组。此处复用既有记录，新增请求为零。[同请求重复实测](/cra/milai-experiments/v13-qrag/same-seed-overlapping-dev-readouts.json)

## TIE-U 与 NET-U

种子 11，二者从同一 S1 出发，各遍历同一批 warm 根状态三次，再各自只遍历均匀新增包三次。训练器沿用来源和原生组权重，按实际每个 optimizer batch 的根权重累计整阶段标量系数。质量、未来成本的绝对目标独立使用各自观测掩码。两个新目标的差值监督需要质量和总成本均可观测。NET 使用 Host 即时成本、归一化未来成本、λ = 0.05 和 S = 1912。

Warm 的 550 个根状态中有 515 个存在有效比较，质量有效和共同有效比较均为 1,155 对。三遍的加权原系数质量为 5.575662，共同比较的单位系数质量为 50.630108，故 κ = 0.110125425。首个 TIE 实际更新覆盖 32 个根，裁剪前梯度范数 1.11613，骨干和价值头的实测参数均发生更新。[骨干更新](/cra/milai-experiments/v13-qrag/fits/a11-f11-warm-tie_uniform/encoder_update.json) [价值头更新](/cra/milai-experiments/v13-qrag/fits/a11-f11-warm-tie_uniform/head_update.json)

22:48 两个 warm 拟合均已完成，各执行 54 次优化、1,650 个根曝光、3,465 次合格配对监督，保存后重载评分一致。训练循环实测 TIE 309.29 秒、NET 312.68 秒。相同 seed、根顺序、原生组权重和标签下，两者使用相同 κ。新增训练标签为零。[TIE 拟合收据](/cra/milai-experiments/v13-qrag/fits/a11-f11-warm-tie_uniform/run.json) [NET 拟合收据](/cra/milai-experiments/v13-qrag/fits/a11-f11-warm-net_uniform/run.json)

DQ 的 CPU 读出覆盖共同 72 个状态。过读子集的平均 eU/eQ/eC 为 +0.16791/+0.12971/+0.03820。共同状态上为 +0.02056/−0.01809/+0.03864。52 次过读中 48 次为质量平局且读取更贵。共同状态质量误差的原生组分层 95% 区间为 [−0.13279, +0.09107]，成本低估贡献为 [+0.03535, +0.04182]。最大单例来自 MuSiQue，实测质量差 −1.0。两次实际错误条件不同，后续配对不确定性分析使用共享原生组抽样。[DQ 分解与来源明细](/cra/milai-experiments/v13-qrag/r1/dev72-dq-2k.json)

相同 CPU 前向下，四份 warm 模型在共同分母上的读出如下。eU 为净收益误差，eQ 为质量差误差，eC 为折合净效用单位的相对成本低估。每行均满足 eU = eQ + eC。[共同分母与配对原生组区间](/cra/milai-experiments/v13-qrag/r1/dev72-all-2k.json)

| 2k 方法 | 共同 72 个状态 eU / eQ / eC | 过读子集 eU / eQ / eC | 过读中的质量平局且读取更贵 |
| --- | --- | --- | ---: |
| DQ | +0.02056 / −0.01809 / +0.03864 | +0.16791 / +0.12971 / +0.03820 | 48/52 |
| PQ | +0.02913 / −0.00944 / +0.03857 | +0.16754 / +0.13030 / +0.03724 | 51/55 |
| TIE-U | +0.02165 / −0.01699 / +0.03864 | +0.16900 / +0.13080 / +0.03820 | 48/52 |
| NET-U | +0.02096 / −0.01768 / +0.03865 | +0.16829 / +0.13009 / +0.03820 | 48/52 |

逐状态核对显示，DQ、TIE-U、NET-U 对同一对动作的 72 个选择均一致，过读均为 52/61，误停均为 0/11，平均有限池 regret 均为 0.08208。NET 相对 TIE 的平均净收益误差变化为 −0.00069。数值变化尚未转化为这一队列上的动作收益。

在第一个实际 warm 批次的 32 个 TRAIN 根、64 个合格比较上，固定相同 S1 的 CPU 分数后，按训练来源、组、头权重对配对项单独求导。下表为输出层坐标的 L2 范数。记录区分质量差与未来成本差的梯度。[固定分数的配对导数](/cra/milai-experiments/v13-qrag/r1/warm-pair-gradient.json)

| 目标 | 质量输出梯度 | 归一化未来成本输出梯度 |
| --- | ---: | ---: |
| paired | 0.00375416 | 0.00000000 |
| tie_uniform | 0.00157025 | 0.00000000 |
| net_uniform | 0.00157514 | 0.00007876 |

均匀新增 4k 的首个 32 根批次也作了同分数比较，此处固定 TIE warm 父模型。PQ、TIE、NET 的配对项质量输出梯度范数分别为 0.00362420、0.00042101、0.00042768，NET 的未来成本输出梯度范数为 0.00002138。这个批次的 TIE 质量梯度约为原 PQ 的 11.6%，尽管整阶段匹配了标量系数总量。[新增阶段配对导数](/cra/milai-experiments/v13-qrag/r1/uniform-4k-pair-gradient.json)

## QR 中间恢复的验证

R1 在 6k 及原有 12k 的原生批次边界保存在线模型、目标模型、Adam、随机状态、实际学习率规划、轨迹与名单位置。第一轮实测用既有 S0 的两个完整 TRAIN minibatch 检验恢复，测试恢复点为 12 次历史反馈，后续批次至 26。两个批次已支付的历史费用照旧，测试新增 Reader 请求为零。首次默认 CUDA 内核试验通过了恢复时的部署分数校验，下一步更新后 15 个分数的最大绝对差为 0.00049323。保留此次默认内核结果，并以确定性内核实测恢复的数值一致性。[真实诊断日志](/cra/milai-experiments/v13-qrag/r1/qr-stage.log)

23:07，在 GPU3 的独占窗口用两个相同的已付费批次完成确定性内核回放。测试采用 S = 1912 和正式 24,000 次反馈、466 次计划更新的学习率规划。恢复时核对 CPU/GPU 随机状态、名单游标，以及在线网络、目标网络、Adam 的 15 个参数或状态切片。下一批两路 TD 损失均为 0.0826619169，15 个动作分数最大差为 0。实测 46.20 秒，临时恢复文件 7,336,624,297 字节，新增 Reader 请求为零。正式 QR 使用原内核配置。[完整恢复验证](/cra/milai-experiments/v13-qrag/r1/native-qr-resume-check.json)

## 6k 固定池

北京时间 2026-11-29 00:00，均匀臂完成新增 4,000 次训练反馈，加共同 warm 为 6,000。新增包内 1,128 个根状态来自 1,001 个原生组，与 warm 的根状态交集为零。两阶段合计 1,678 个不同根状态、1,450 个不同原生组，其中 76 组在两阶段均有记录。MuSiQue、QASPER、Persona 的新增反馈分别为 2,658、923、419。全部新增反馈都已计费且归入完整包，未归包和费用未知记录均为零。

新增包每遍共有 2,305 对质量可测比较，且全部有可观测总成本。298 对观测质量不同。新增阶段 κ = 0.110497432，1,037 个根有共同有效配对。逐对独立累加的旧 PQ 标量系数，与新目标按 κ 缩放的总系数，在 warm 均为 1.1151324213，在新增阶段均为 2.2024026171。930 个净负 READ/HANDOFF 比较中，885 个质量平局，占 95.16%。这是冻结 TRAIN 包内监督支持的描述。

该臂实际消耗 Reader 输入 4,947,493 tokens、输出 272,379 tokens，26 次已付格式失败计入总量。另有 111 条兼容结果复用。均匀采集各次调用记录的墙钟合计 4,511.25 秒，含设置及 pack 计算，约 0.887 次新请求/秒。该臂使用固定规则，控制器 GPU 前向计时为零，Reader 使用现有两卡服务。整项目的结算请求数为 9,104，观察到同数的不同 provider 响应 ID。其中 2,900 个历史请求以窗口结算记录归属。四模型同数据比较的新增物理训练费用均归于这份均匀包。[采集收据](/cra/milai-experiments/v13-qrag/collection/a11-PQ-U-6000/progress.json) [项目费用](/cra/milai-experiments/v13-qrag/r1/uniform-6000-project-cost.json)

首个 6k 控制器 DQ 在此新增包上完成三遍、3,384 个根曝光和 108 次更新，训练循环 625.04 秒，发布后重载评分一致。自然 DEV150 同期读出等待全部比较权重。[DQ 6k 权重](/cra/milai-experiments/v13-qrag/weights/round-models/a11-f11-DQ-6000/checkpoint) [拟合收据](/cra/milai-experiments/v13-qrag/fits/a11-f11-DQ-6000/run.json)

00:27，DQ 的 CPU 同状态诊断显示 6k 时 72 次均选择 READ，过读 61/61（2k 为 52/61），误停 0/11。共同状态 eU/eQ/eC 为 +0.11759/+0.08652/+0.03107，过读子集为 +0.24455/+0.21440/+0.03015。成本低估比 2k 减轻，质量增益高估扩大。平均有限池 regret 从 0.08208 升到 0.08715，配对增加 0.00506，原生组分层 95% 区间 [+0.00177, +0.00874]。这是固定动作对和冻结 continuation 的开发读出。[两阶段实测比较](/cra/milai-experiments/v13-qrag/r1/dev72-gte-learning.json)

PQ-U 在相同新增包上完成了 108 次更新、3,384 个根曝光，训练循环 682.65 秒。6k 的 PQ-U 同样在这 72 个状态上全部选择 READ，过读 61/61、误停 0/11。其共同状态 eU/eQ/eC 为 +0.14607/+0.11662/+0.02945。

00:45，四个同数据 6k 模型均已发布。每个模型在新增包各训练三遍，均为 108 次更新、3,384 个根曝光。下表时长只包含各自的新增阶段训练循环。

| 模型 | 监督目标 | 训练秒数 | 训练后重新加载 |
| --- | --- | ---: | --- |
| DQ | 绝对质量和未来成本 | 625.04 | 评分一致 |
| PQ-U | 原质量差配对 | 682.65 | 评分一致 |
| TIE-U | 匹配系数的质量差 | 648.88 | 评分一致 |
| NET-U | 匹配系数的净效用差 | 666.46 | 评分一致 |

[四份正式模型](/cra/milai-experiments/v13-qrag/weights/round-models) [拟合合同和逐步梯度](/cra/milai-experiments/v13-qrag/fits)

02:18，原结构化 PQ-A 的 6k 数据关闭。两个臂共用 TRAIN 机制池和固定 π₀。PQ-A 使用原有的冻结 paired warm 采样器，PQ-U 按均匀规则选包。新增 4,000 次臂内曝光对应本项目的 2,684 次新物理请求。该数字以已付的均匀包作为兼容复用来源，单独运行主动方法的物理费用另计。新增 1,084 个根来自 972 个原生组，累计 warm 为 1,634 个根、1,416 组。两臂新增包共用 359 个根。最后 1 次额度在相容的完整包上结算，记录的未归包曝光与未知费用均为零。[主动臂收据](/cra/milai-experiments/v13-qrag/collection/a11-PQ-A-6000/progress.json)

| 新增 4k 机制阶段 | PQ-U | PQ-A |
| --- | ---: | ---: |
| 新物理 Reader 请求 | 4,000 | 2,684 |
| 输入 / 输出 tokens | 4,947,493 / 272,379 | 3,580,975 / 170,474 |
| 已付格式失败 | 26 | 5 |
| 正优先级 / 预留均匀 / 零分回退曝光 | 0 / 4,000 / 0 | 1,879 / 1,005 / 1,116 |
| 选样控制器前向 GPU 秒 | 0 | 354.17 |
| 控制器驻留 GPU 小时 | 0 | 1.544 |
| 采集调用已记录墙钟秒 | 4,511.25 | 5,560.09 |

PQ-A 完整包内的定价阶段累计模拟 1,447 个候选包、5,555 条终端 rollout，本地墙钟约 774.01 秒。全调用的控制器编码输入为 49,780,547 tokens，覆盖未选候选。两臂采集在各自时段执行。至此项目累计 11,788 次已结算新请求，未知费用为零。[两个机制臂关闭时的项目账本](/cra/milai-experiments/v13-qrag/r1/mechanism-6000-project-cost.json)

在同为新增 4k 曝光的两个 TRAIN 包里，原配对项每遍有非零权重的比较为 PQ-U 298/2,305、PQ-A 323/2,382。增加部分集中在 QASPER（181→217），MuSiQue 从 100 变为 89，Persona 均为 17。三遍实际 root 和原生组加权后的标量系数总量分别为 2.20240 和 2.12940。净负且质量平局的 READ/HANDOFF 对仍分别有 885 和 881 个。这个单采集种子的差异描述了监督分布，独立采集稳定性需要额外的真实复核。[PQ-A 实测系数分布](/cra/milai-experiments/v13-qrag/r1/active-4k-pair-mass.json) [PQ-U 实测系数分布](/cra/milai-experiments/v13-qrag/r1/uniform-4k-pair-mass.json)

02:28，PQ-A 已完成 102 次更新、3,252 个新增根曝光和发布重载，训练循环 637.45 秒。PQ-U 与 PQ-A 保持相同反馈曝光和相同遍数，包大小差异带来根状态数和优化器更新数差异。五个 GTE 6k 模型均已发布。按阶段去重的模型训练、GPU 驻留、选样定价及实际 TRAIN 组数见[训练成本表](/cra/milai-experiments/v13-qrag/r1/training-stage-costs.json)。

01:15，四份均匀 6k 权重完成相同 CPU 读出。四个模型在这 72 个状态的实测 READ/HANDOFF 比较中全部选 READ，过读均为 61/61，误停均为 0/11，平均有限池 regret 均为 0.08715。两种新目标改变了分数，在这个已曝光开发队列上没有改善停止选择。四个模型各自的四个头均在 61 个过读状态上共同判断错误。这些错误的单位定价分歧分数全部为零，覆盖的有限池 regret 也为零。实际 PQ-A 仍使用冻结的 2k 采样器选取 TRAIN 包。

| 6k 模型 | 共同 72 个状态 eU / eQ / eC | 过读 61 个状态 eU / eQ / eC |
| --- | --- | --- |
| DQ | +0.11759 / +0.08652 / +0.03107 | +0.24455 / +0.21440 / +0.03015 |
| PQ-U | +0.14607 / +0.11662 / +0.02945 | +0.27163 / +0.24302 / +0.02861 |
| TIE-U | +0.11435 / +0.08308 / +0.03128 | +0.24130 / +0.21094 / +0.03036 |
| NET-U | +0.11227 / +0.08089 / +0.03139 | +0.23946 / +0.20899 / +0.03047 |

来源差异仍然可见。DQ 在 MuSiQue、QASPER、Persona 上的平均质量增益误差分别为 −0.076、+0.068、+0.268。各来源均有 24 个状态。方法选择等待自然任务质量、真实成本与原生组区间。[匹配读出与来源分解](/cra/milai-experiments/v13-qrag/r1/dev72-gte-learning.json)

02:45，原 PQ-A 在相同诊断上的过读为 52/61、误停为 0/11。PQ-U 为 61/61 和 0/11。PQ-A 的共同状态 eU/eQ/eC 为 +0.05902/+0.02607/+0.03295，平均有限池 regret 为 0.08310。相对 PQ-U 的配对差为 −0.00405，原生组分层 95% 区间 [−0.00721, −0.00150]。额外 4k 包的选择规则影响了此开发队列的停止行为，自然任务收益及独立采集稳定性仍待检验。五种 GTE 部署及 2k 父模型的逐来源结果见[固定续跑诊断](/cra/milai-experiments/v13-qrag/r1/dev72-gte-learning.json)。

正式 QR 于 02:28 从独立的零反馈起点开始，执行边界为 6,000，实际合同保留 24,000 次反馈与 466 次计划更新。首个 32 条主轨迹的完整 batch 在第 51 次反馈处更新，TD 损失 0.0205321，学习率 1.875×10⁻⁷，训练用时 7.60 秒。S0 的 48 次历史请求仍在原试验账目。[正式合同](/cra/milai-experiments/v13-qrag/qr-11/run.json) [正式 QR 更新记录](/cra/milai-experiments/v13-qrag/qr-11/updates)

05:17，正式 QR 达到 6,000 次新请求、3,750 条主轨迹、3,203 个实际拟合原生组、118 次优化器更新。全量恢复文件为 9,782,308,721 字节，包含在线模型、280 个目标网络张量、带有 280 个参数项的 Adam 状态和随机状态。名单游标为 3,749，计划 horizon 仍为 24,000 次反馈、466 次更新。部署分数与训练结束时的保存分数一致。原三条采集路线实际新增主反馈合计 12,684 次。[QR 正式验证](/cra/milai-experiments/v13-qrag/qr-11/verified-6000.json) [恢复包](/cra/milai-experiments/v13-qrag/qr-11/resume-6000.pt)

05:18，六个学习方法与 B1、冻结 GTE 共八个部署在原 DEV150 同期窗口中轮换，开发评价按方法各限 150 次，合计 1,200 次。完整队列共 54 个原生组。[注册](/cra/milai-experiments/v13-qrag/r1/dev150-registration/registration.json) [实际执行窗口](/cra/milai-experiments/v13-qrag/r1/dev150/dispatch-windows.jsonl)

## 6k 同期自然 DEV150 主表

2026-11-29 05:49，80 个轮换窗口全部关闭。150 题来自 25 个 MuSiQue pairs、12 篇 QASPER papers、17 个 Persona。八种方法各独立计费 150 次，三来源原生评分均完整。表中质量按百分制表示，输入与读取按每题均摊，时延包含当期模型加载的均摊时间。

| 方法 | Mu 原生质量 | QASPER F1 | Persona 准确率 | 三源宏质量 | 读取数/题 | 输入 tokens/题 | p50 / p95 毫秒 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| QR | 10.54 | 31.11 | 20.00 | 20.55 | 4.69 | 1,289 | 1,589 / 1,996 |
| DQ | 20.41 | 36.07 | 22.00 | 26.16 | 4.43 | 1,639 | 1,573 / 2,262 |
| PQ-U | 14.67 | 35.04 | 26.00 | 25.24 | 4.45 | 1,655 | 1,538 / 2,216 |
| PQ-A | 12.00 | 34.39 | 26.00 | 24.13 | 3.65 | 1,399 | 1,455 / 2,196 |
| TIE-U | 14.67 | 33.30 | 24.00 | 23.99 | 4.43 | 1,642 | 1,560 / 2,256 |
| NET-U | 18.67 | 34.91 | 24.00 | 25.86 | 4.41 | 1,633 | 1,573 / 2,251 |
| B1 | 16.00 | 26.94 | 26.00 | 22.98 | 4.00 | 1,212 | 1,117 / 1,612 |
| Frozen-GTE | 12.00 | 26.80 | 16.00 | 18.27 | 2.00 | 815 | 946 / 1,497 |

[同期质量与资源 CSV](MILAI_MEMORY_CONTROL_V13_R1_DEV150_6000.csv) [原生组配对区间与逐来源结果](/cra/milai-experiments/v13-qrag/r1/dev150-results.json)

DQ 在本队列的宏质量最高。相对冻结 GTE 为 +7.89 点，原生组 95% 区间 [+2.52, +13.82]，Reader 输入约为其 2.01 倍。该比较同时包含拟合与部署停止规则的差异。相对 B1 为 +3.18 点，原生组配对 95% 区间 [−1.75, +8.01]，每题 Reader 输入多 35.22%。DQ 的 Mu、QASPER 原生质量高于 B1，Persona 从 26 降至 22。NET-U 相对 DQ 为 −0.30 点，区间 [−2.85, +2.16]，输入节省仅 0.35%。NET-U 相对 TIE-U 为 +1.87 点，区间 [−1.00, +5.62]。NET-U 与 DQ 有 120/150 题生成了逐字段相同的 Reader 请求，其中 7 题的单题训练质量仍变化。已有同请求共享回复敏感性口径给出的 NET-U−DQ 质量差是 +1.24 点，区间 [−0.22, +3.00]。两个新目标的自然任务优势仍未分辨。[与 DQ 的直接配对读出](/cra/milai-experiments/v13-qrag/r1/dev150-shortlist-contrasts.json)

PQ-A 相对 PQ-U 的输入 tokens 节省 15.46%，区间 [12.6%, 18.3%]，质量差 −1.11 点，区间 [−4.14, +1.59]。它在停止诊断和读取成本上的改善伴随 MuSiQue 质量下降。同 seed 的共同池单次采集支持这个条件性比较。采样效率的跨采集种子稳定性尚待专门重复。当前读出覆盖 Reader 流量、控制器时间与端到端时延。检索、预处理、Reader 和控制器的共同总成本仍缺测，六种学习方法相对 B1 的联合工程目标尚未证实。

自然失败实例包括 Persona 555 的 6 题，DQ 的组内准确率为 1/6，B1 为 3/6。MuSiQue 原生组 `4hop1__608132_508773_85832_745702` 的 PQ-A 得分为 0，B1 为 1。另有方向相反的组，完整来源分母和最大观测退化可从主表 JSON 回查。这些案例用于开发解释。

同期 B1 和冻结 GTE 各有 150 个与此前同方案相同的请求和独立的 provider 响应。B1 宏质量相对旧读出的差为 −0.11 点，区间 [−4.62, +4.56]。冻结 GTE 差为 +0.34 点，区间 [−0.15, +1.18]。这两项噪声读出复用已付记录。[B1 重复](/cra/milai-experiments/v13-qrag/r1/dev150-noise-B1.json) [冻结 GTE 重复](/cra/milai-experiments/v13-qrag/r1/dev150-noise-Frozen-GTE.json)

时延主表保留全部窗口。最初两个任务块中的 5 个臂窗口与额外 CPU 离线诊断有时间重叠，后台诊断约用 384.1 CPU 秒后退出。事后在所有方法共同排除这两个完整块，剩余 118 题上，含加载 p50 为 B1 1,117、DQ 1,594、NET-U 1,604、PQ-A 1,482 毫秒。各方法使用相同任务切片。[时段重叠](/cra/milai-experiments/v13-qrag/r1/qr-dev72-cpu-window.json) [时延敏感性](/cra/milai-experiments/v13-qrag/r1/dev150-timing-sensitivity.json)

阶段一实际新增费用为 12,684 次训练请求、1,200 次评价请求，合计 13,884。加接手前的 5,104 次，全项目累计 18,988 次新请求，provider ID 数相同，未知费用为零。训练吞吐、加载以及每任务分布均见相应报告。QR 实际使用 6,741,588 输入和 430,513 输出 tokens，控制器驻留 2.803 GPU 小时，TD 拟合累计 0.540 GPU 小时。[项目账本](/cra/milai-experiments/v13-qrag/r1/dev150-project-reader-costs.json) [QR 成本](/cra/milai-experiments/v13-qrag/r1/qr-6000-training-cost.json)

QR 的同一暴露诊断给出 55/61 过读、4/11 误停和 0.13292 的平均有限池 regret。标签是固定 π₀ 的续跑，QR 是在线 PQN。这个数衡量在固定比较上的部署选择，不支持同策略价值校准的解释。[六方法诊断](/cra/milai-experiments/v13-qrag/r1/dev72-6k-summary.json)

## 入选完整 TUNE605 的方法

DQ 用作本次最高分的直接监督对照。NET-U 的 6k 质量最接近 DQ，需更大开发队列分辨同数据损失差异。PQ-A 是减少实际读取的候选，按来源检验成本收益能否保住质量。TIE-U、QR 和 PQ-U 保留本次成绩，B1、冻结 GTE 已有完整 TUNE605 实测。05:52 已登记并开始 DQ、NET-U、PQ-A 三臂完整 TUNE605，同一队列 222 个原生组，新增评价上限为 1,815 次，新增训练标签为零。TUNE605 包含这 150 个已曝光开发题。12k 名单依据完整读出另行冻结。[筛选依据](/cra/milai-experiments/v13-qrag/r1/tune605-shortlist.json) [完整 TUNE 窗口](/cra/milai-experiments/v13-qrag/r1/tune605-registration/registration.json)

16 候选部署迁移已单独登记，并排在完整 TUNE605 之后。与原 8 候选比较共用八个 6k 部署、同一 DEV150 与 2,048-token 预算，保持检索前 32 个对象，只将可评分前缀从 8 增至 16。新增训练请求为 0，额外评价上限为 1,200。三来源实际冷启动菜单曾在预算下逐项检查，较短原始候选库自然返回可用前缀。[迁移决定](/cra/milai-experiments/v13-qrag/r1/candidate-transfer-16/decision.json) [菜单检查](/cra/milai-experiments/v13-qrag/r1/candidate-menu-check.json)

## 完整 TUNE605 与 12k 决策

06:41，114 个同期窗口完成，三个方法各结算 605 次新请求，原生评分完整。该阶段项目累计 20,803 次，额外评价 1,815 次。

| 方法 | Mu 原生质量 | QASPER F1 | Persona 准确率 | 三源宏质量 | 读取数/题 | 输入 tokens/题 | 含加载 p50 / p95 毫秒 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| DQ | 20.88 | 35.02 | 26.73 | 27.54 | 4.33 | 1,604 | 1,610 / 2,228 |
| NET-U | 19.17 | 35.85 | 28.71 | 27.91 | 4.34 | 1,603 | 1,592 / 2,235 |
| PQ-A | 21.11 | 38.75 | 28.22 | 29.36 | 3.55 | 1,384 | 1,416 / 2,145 |

PQ-A 相对 DQ 为 +1.82 点，原生组 95% 区间 [−0.39, +4.06]，三来源等权的输入节省为 13.72%，按 605 题输入总量计算为 13.71%。NET-U 相对 DQ 为 +0.37 点，区间 [−1.25, +1.86]，三来源等权的输入节省为 0.05%。补充查看 DEV150 原生组之外的 455 题、168 个完整开发组，PQ-A−DQ 为 +2.50 点，区间 [−0.10, +5.10]。完整 TUNE 上，PQ-A 相对历史 B1 为 +3.79 点，区间 [+0.95, +6.69]。同一 TUNE605 上 PQ-A 比历史 B1 多用 18.98% 的 Reader 输入。B1 来自不同服务窗口。这里的筛选仍只使用开发组。[TUNE 完整结果](/cra/milai-experiments/v13-qrag/r1/tune605-results.json) [来源分组敏感性](/cra/milai-experiments/v13-qrag/r1/tune605-group-sensitivity.json) [TUNE 费用](/cra/milai-experiments/v13-qrag/r1/tune605-project-reader-costs.json)

另按完整工作量检查 Reader 计价的敏感性。若所有方法采用共同的非负输入、输出 token 单价，且账单只含这两项，则总节省率必在输入节省率与输出节省率之间。DEV150 上 PQ-A 对 B1 的范围为 −15.46% 至 +6.60%，DQ 为 −35.22% 至 −4.47%。完整 TUNE605 上，PQ-A 的范围为 −19.16% 至 −2.12%，DQ 为 −38.09% 至 −11.52%。这些范围直接使用原始 token 总量，区别于来源等权的配对统计。即使暂时只核算此类 Reader 费用，两个入选方法在 6k 时也没有达到相对 B1 节省 15% 的目标。缓存差异、实际硬件及完整部署成本仍按各自观测报告。[Reader 二项计价敏感性](/cra/milai-experiments/v13-qrag/r1/reader-token-tariff-sensitivity.json)

**入选 12k 的是 PQ-A 和 DQ。** PQ-A 在较大开发队列上同时表现出更低读取成本与更高质量点估计。DQ 提供最简单的直接结果监督对照。NET-U 与 DQ 的质量、成本仍接近，新增配对目标的任务主张尚未成立。两条路线从各自 6k 权重访问 TRAIN 状态、完成真实续跑，各追加最多 6,000 反馈曝光。12k 用同一 DEV150 轮换两个模型和 B1，另计最多 450 次评价。QR 保留其完整 6k 参照。24k 按实际 12k 学习曲线决定。16 候选部署另有独立队列和预算。[12k 冻结选择](/cra/milai-experiments/v13-qrag/r1/selection-a11-12000.json)

## 实测质量与成本误差对动作的影响

在相同 72 个已曝光 before 上，固定模型输出，只把其中一个差值替换成同一完整续跑的已付观测。平局保持实际合法菜单顺序。结果给出 61 个净负 READ 机会中的过读数和 11 个净正 READ 机会中的误停数。所有替换均在离线读出中完成，新增 Reader 请求为零。

| 模型 | 原部署过读 / 误停 | 使用实测质量差，保留预测成本 | 使用实测相对成本，保留预测质量 |
| --- | ---: | ---: | ---: |
| 2k DQ | 52 / 0 | 0 / 0 | 35 / 3 |
| 2k PQ | 55 / 0 | 0 / 0 | 38 / 1 |
| 6k DQ | 61 / 0 | 0 / 0 | 58 / 0 |
| 6k PQ-U | 61 / 0 | 0 / 0 | 60 / 0 |
| 6k PQ-A | 52 / 0 | 0 / 0 | 39 / 0 |
| 6k TIE-U、NET-U | 各 61 / 0 | 各 0 / 0 | 各 58 / 0 |

6k DQ 在 72 个状态上均低估相对成本，低估量的第 10、50、90 百分位分别为 301、1,021、2,562 个 token 代理单位。换入实测成本后，该模型的平均有限池 regret 由 0.08715 变为 0.08438，PQ-A 则由 0.08310 变为 0.06136。在这些固定状态上，预测质量差仍足以让一批净负读取排在 HANDOFF 之前。实测差包含 Reader 噪声，在线控制器只获得决策前输入。[按来源和方法的离线替换](/cra/milai-experiments/v13-qrag/r1/dev72-observed-axis-replacement.json)

在相同 72 个合法输入上另作 S1 初始化前向。S1 弱证据头给 READ 更高分的是 38/72，DQ warm 的终局质量头为 64/72，DQ 6k 为 72/72。在 57 个实测质量平局且读取更贵的状态上，上述计数依次为 31、49 和 57。该读出只比较同一对动作的分数方向，S1 与终局模型学习的标签不同。

| 来源，每个来源 24 状态 | S1 弱证据头平均 READ 优势 | DQ 6k 质量头平均 READ 优势 | 同状态 Pearson 相关 |
| --- | ---: | ---: | ---: |
| MuSiQue | +0.318 | +0.077 | +0.588 |
| QASPER | −0.835 | +0.217 | +0.251 |
| Persona | +0.060 | +0.184 | +0.647 |
| 合并 | −0.153 | +0.159 | −0.501 |

组内排序保留与来源均值移动可以同时出现。特别是 QASPER 从明显偏向交接移至偏向读取。当前证据支持在 12k 继续检查终局质量差的学习，暂缓单独的值头重置拟合。S1 中各值头参数的因果贡献仍待受控消融。CPU 前向未追加训练或评价 Reader 请求。[初始化与终局头的来源分层对照](/cra/milai-experiments/v13-qrag/r1/s1-quality-gap-alignment.json)

## 16 候选部署迁移

07:29，八臂各完成同一 150 题，合计追加 1,200 次评价，新增训练标签为零。实际首菜单检查验证八个方法获得相同的扩展权限。与 8 候选相比，六个已训练模型在 16 候选上的质量点估计均下降，各自原生组区间均跨零。冻结 GTE 是质量点估计上升最多的方法。

| 冻结部署 | 16 候选宏质量 | 相对 8 候选差与原生组 95% 区间 | 含加载 p50 毫秒 |
| --- | ---: | --- | ---: |
| QR | 15.22 | -5.33 [-11.17, +0.29] | 2,100 |
| DQ | 22.68 | -3.48 [-7.47, +0.48] | 2,461 |
| PQ-U | 24.42 | -0.82 [-5.90, +4.33] | 2,453 |
| PQ-A | 22.33 | -1.80 [-6.51, +2.66] | 2,282 |
| TIE-U | 22.12 | -1.87 [-5.98, +2.11] | 2,498 |
| NET-U | 22.55 | -3.30 [-7.88, +0.71] | 2,457 |
| B1 | 24.30 | +1.32 [-3.57, +6.11] | 1,597 |
| Frozen-GTE | 22.09 | +3.83 [-0.23, +8.32] | 1,256 |

DQ 每题实际评分读对象数从 29.3 增至 64.9，控制器前向从 264.9 增至 548.1 GPU-ms。PQ-A 相应为 27.4→61.5 个对象，240.0→511.5 GPU-ms。B1 的 150 个终端请求逐字段相同，16 题的单题训练质量在独立请求间变化，故不能将其 +1.32 点归因于多看候选。两种协议的时延来自各自窗口。观察到的可达性改善尚未转化为已训练控制器的自然任务收益。本轮保留 8 候选的主学习曲线，暂不启动 16 候选重训或 32 候选部署扩测。[迁移逐方法配对结果](/cra/milai-experiments/v13-qrag/r1/candidate-transfer-16/curve-versus-original-candidates.json) [真实请求一致性](/cra/milai-experiments/v13-qrag/r1/candidate-transfer-16/same-wire.json)

该窗口关闭时，项目账本累计 22,003 次已结算新请求，未知费用为零。相对 6k 主表新增的 3,015 次分别来自三臂 TUNE605 和八臂 16 候选迁移。[阶段费用](/cra/milai-experiments/v13-qrag/r1/candidate-transfer-16/project-reader-costs.json)

## 12k 自身策略采集

2026-11-29 09:33，DQ 自己的 6k→12k 新增包关闭。生成标签的冻结 continuation 是 DQ 6k，8 个可评分对象、2,048-token 预算与完整 episode 合同均与登记一致。训练集 1,596 个根来自 1,388 个原生组，MuSiQue、QASPER、Persona 的新增反馈分别是 3,786、1,637、577。6,000 次新物理请求全数可结算，24 次已付格式失败包含在内。Reader 实际输入 6,702,679、输出 380,307 tokens。该调用额外复用 105 条相容结果，未知费用与未归包曝光均为零。

该阶段共记录 3,552 个质量和成本共同有效的动作对。1,586 个 READ/HANDOFF 比较中，1,406 个实测读取净负，其中有 1,280 个质量平局。该分母来自新的自身策略状态及终局测量。采集墙钟 7,361.93 秒，控制器驻留 2.0445 GPU 小时，实际前向 778.67 GPU 秒。收齐后 DQ 从自己的 6k 权重开始在新包上做 150 次优化更新。此时项目累计 28,003 次新请求，均有不同的 provider 响应 ID。[DQ 12k 训练包](/cra/milai-experiments/v13-qrag/r1/collection/a11-DQ-12000/progress.json) [本时点费用](/cra/milai-experiments/v13-qrag/r1/dq-12000-collection-project-costs.json)

09:49，DQ 12k 完成 150 次更新和 4,788 次根曝光，训练循环实测 964.92 秒。保存后重载评分一致，完整权重为 1,225,567,111 字节。随后 PQ-A 接入同一串行窗口，采样与完整续跑均绑定其自己的 PQ-A 6k actor。两个 12k 结果回答完整训练流程效果，6k 的共同池实验保留作采样机制比较。[DQ 12k 训练收据](/cra/milai-experiments/v13-qrag/fits/r1-a11-f11-DQ-12000/run.json) [PQ-A 12k 采集合同](/cra/milai-experiments/v13-qrag/r1/collection/a11-PQ-A-12000/round.json)

20:01 恢复时，原 12k owner、矩阵和采集进程均已退出，阶段与采集锁空闲，PQ-A 已结算 5,999 次，待发包和在途标记均为空。从原始窗口游标和收据接续后，20:17 完成第 6,000 次新增反馈。收尾保持原采样器与完整包规则，共有 432 个超出剩余额度的窗口跳过，最后的 QASPER 包是零优先级回退，恰有一个独立终端请求。两个臂均达到累计 12,000 的反馈曝光。

| 各自 6k→12k 新增采集 | DQ | PQ-A |
| --- | ---: | ---: |
| 实际新请求 / 未知费用 / 未归包曝光 | 6,000 / 0 / 0 | 6,000 / 0 / 0 |
| 完整根 / 原生组 | 1,596 / 1,388 | 1,596 / 1,374 |
| Reader 输入 / 输出 tokens | 6,702,679 / 380,307 | 6,506,395 / 384,237 |
| 已付格式失败 | 24 | 29 |
| 正优先级 / 预留随机 / 零分回退曝光 | 0 / 6,000 / 0 | 3,110 / 1,502 / 1,388 |
| 已记录控制器前向秒数 | 778.67 | 2,813.0 |

每臂 6,000 次新物理请求均记录了 Reader 访问等待和客户端计时。DQ 的 Reader lease 等待合计 74.1 秒，客户端调用合计 4,501.3 秒。PQ-A 分别为 71.9 秒和 4,511.7 秒。两者的 Reader 客户端总时长只差约 10 秒，控制器前向和选包成本见上表。两臂新增请求合计消耗 13,209,074 个输入和 764,544 个输出 tokens。[逐臂计时、覆盖与计费汇总](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-12000/acquisition-costs/increments.json)

PQ-A 两次实际采集调用分别记录 11,571.6 和 913.8 秒墙钟。第一次为中断调用，其最后计量之后的尾部资源时长未知。两次合计记录约 3.47 GPU 驻留小时。PQ-A 的真实 TRAIN 包中有 3,627 个质量与成本共同可测的动作对，1,591 个 READ/HANDOFF 比较中有 1,390 个读取净负，其中 1,264 个质量平局。两臂的 12k 采集终点对应全项目 34,003 次已结算新请求，未知费用为零。[PQ-A 采集关闭收据](/cra/milai-experiments/v13-qrag/r1/collection/a11-PQ-A-12000/progress.json) [12k 采集终点账本](/cra/milai-experiments/v13-qrag/r1/policy-12000-collection-project-costs.json)

20:33，PQ-A 12k 完成 150 次更新和 4,788 个根曝光，训练循环 977.13 秒，发布后重载评分一致。采集与拟合都保留 PQ-A 6k 冻结 continuation 的身份。[PQ-A 12k 模型](/cra/milai-experiments/v13-qrag/weights/round-models/r1-a11-f11-PQ-A-12000/checkpoint) [训练收据](/cra/milai-experiments/v13-qrag/fits/r1-a11-f11-PQ-A-12000/run.json)

在 12k DEV150 出分前，登记两个方法的完整开发集扩展。DEV150 的 54 个完整原生组复用本轮实际测量，另购 455 题、168 个完整组，各方法新增最多 455 次请求。汇总保留两个窗口的时间和费用归属。在已有的 6k TUNE605 上实际拆分 150 与 455 再重组，精确复现 PQ-A 对 DQ 的质量差、来源分层和原生组区间。[扩展登记](/cra/milai-experiments/v13-qrag/r1/12k-tune-extension-decision.json)

### 主动选包实际取得的质量差

按每个 TRAIN 包发出终端请求前记录的选择方式，重算其中观测质量不同的预定义动作对。下表的分母是方法实际获得的反馈曝光，括号内为每 100 次曝光得到的非零质量差对数。一个根可提供多个比较，表中比较共享该根的终端测量。

| 冻结 continuation 与采集阶段 | 正优先级 | 预留随机 | 零优先级回退 |
| --- | ---: | ---: | ---: |
| 共同 π₀，2k→6k | 194 / 1,879（10.32） | 76 / 1,005（7.56） | 53 / 1,116（4.75） |
| PQ-A 自身 6k 策略，6k→12k | 357 / 3,110（11.48） | 170 / 1,502（11.32） | 113 / 1,388（8.14） |
| PQ-A 自身 12k 策略，12k→24k | 806 / 6,615（12.18） | 334 / 3,001（11.13） | 209 / 2,384（8.77） |

6k 固定池内，QASPER 每 100 次正优先级曝光得到 22.91 个非零质量差对，预留随机为 17.37 个。MuSiQue 分别为 2.53 和 4.23 个。到自身策略 12k 的新增包，QASPER 分别为 25.91 和 27.95 个，MuSiQue 为 3.69 和 5.07 个。12k 正优先级包中有 832 个质量与成本均可测的 READ/HANDOFF 比较，其中 656 个为质量平局且读取更贵。该读出描述已选包的监督构成。各模式的来源构成、可比较动作数量和两个阶段的后续策略都影响这些比率。[按来源、选择方式与物理请求分解的实测](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-12000/acquisition-costs/selection-outcomes.json)

## 12k 自然任务与停止决策

11 月 29 日 20:44，DQ、PQ-A 和 BM25 固定读取四次的 B1 完成同一批 150 题。30 个轮换窗口实际结算 450 次 Reader 请求。21:13，两种学习方法各完成另 455 题，合并后每个方法覆盖相同的 605 题、222 个原生组。下表各质量列均为百分点。TUNE605 三个来源分别有 100 个 MuSiQue 题对、52 篇 QASPER 论文、70 个 Persona。[DEV150 逐臂读出](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-12000/results.json) [完整 TUNE605 配对读出](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-12000/tune-extension/results.json)

| 队列 | 方法 | MuSiQue | QASPER | Persona | 三源宏质量 | Reader 输入 tokens | 读取次数 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| DEV150 | DQ | 16.41 | 32.75 | 24.00 | 24.39 | 220,300 | 620 |
| DEV150 | PQ-A | 14.67 | 31.27 | 20.00 | 21.98 | 193,018 | 533 |
| DEV150 | B1 | 14.67 | 25.88 | 24.00 | 21.51 | 181,788 | 600 |
| TUNE605 | DQ | 19.92 | 36.64 | 26.73 | 27.76 | 871,786 | 2,392 |
| TUNE605 | PQ-A | 19.69 | 36.04 | 28.22 | 27.98 | 760,159 | 2,068 |

DEV150 上，PQ-A 相对 DQ 的质量差为 −2.41 点，95% 区间 [−8.27, +3.27]。另外 455 题上为 +1.08 点，区间 [−2.27, +4.21]。完整 TUNE605 上为 +0.22 点，区间 [−2.56, +3.09]，三个来源先各自计算每题平均输入，再等权比较两臂，Reader 输入节省 12.76%，原生组区间 [10.73%, 14.85%]。按 605 题实际总量，760,159 对 871,786 tokens，节省 12.80%。这一节省主要来自 Persona（每题 1,935→1,558 tokens）与 QASPER（1,435→1,206）。MuSiQue 每题输入反而从 948 增至 1,004。两种方法有 51 题发出相同的终端请求，其中 14 题的独立回复原生评分不同。共享相同请求的实测回复后，质量差为 +0.84 点，区间 [−1.68, +3.44]。

完整 TUNE 的配对曲线以同一批原生组比较各训练预算。图中区间对应三来源等权的估计值，CSV 另列每个方法的输入总量、按实际工作量计算的节省率，以及训练链已付请求数。6k 的 PQ-A 有 1,316 次反馈与均匀臂相容复用。[完整 TUNE 配对学习曲线](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-12000/learning-curves/tune-paired.pdf) [对应数表](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-12000/learning-curves/tune-paired.csv)

固定读取四次的 B1 在 6k、12k 两个同期 DEV150 窗口发出了 150 对完全相同的终端请求，包括解码种子在内的参数均相同。300 次调用均有不同的 provider 响应 ID。两次输入都为 181,788 tokens，输出分别为 7,695 与 7,533 tokens。第二次宏质量比第一次低 1.47 点，原生组 95% 区间 [−5.86, +2.68]。54 个组中有 12 个组的主要质量单位发生变化，其中 MuSiQue 为 3/25、QASPER 为 8/12、Persona 为 1/17。同期 DQ、PQ-A 在 DEV150 上各降低 1.77、2.15 点。固定基线的波动与这两个差值同量级。此项核对新增 Reader 请求为零。[相同请求的 B1 跨阶段复测](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-12000/fixed-B1-reader-repeat.json)

12k 的 200 道 MuSiQue 题上，两臂实际读取都使用 R2，DQ 读取 698 次，PQ-A 读取 747 次。PQ-A 多用的 11,091 个 Reader 输入 tokens 集中在这个来源。QASPER 上，DQ、PQ-A 分别进行了 535/267 与 463/197 次 R2/R3 读取，PQ-A 少用 46,605 个输入 tokens。Persona 上分别为 151/741 与 126/535 次，PQ-A 少用 76,113 个输入 tokens。三个来源的有符号差正好合为 111,627 个节省的输入 tokens。逐题轨迹完整覆盖 605 题，额外 Reader 请求为零。[逐来源读取粒度与材料用量](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-12000/tune-extension/source-read-usage.json)

MuSiQue 原生评分要求同一题对的可答与不可答上下文都判断正确，然后才计入可答成员的答案 F1。12k 的 100 个题对中，DQ 分别判对 47 个可答成员和 83 个不可答成员，34 对完整通过。PQ-A 分别判对 49 个和 79 个，31 对完整通过。PQ-A 增加的 49 次读取中，可答成员占 28 次，不可答成员占 21 次。两个方法共同通过 24 对，这部分给 PQ-A 相对 DQ 的来源质量差贡献 +0.33 点。仅 PQ-A 通过的 7 对贡献 +3.45 点，仅 DQ 通过的 10 对贡献 −4.02 点，其余 59 对均计零。用未舍入原生分数合计为 −0.23 点，因此两者接近的来源均分包含方向相反的逐组变化。[按原生充分性条件分解的 6k 与 12k 实测](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-12000/tune-extension/musique-pair-gates.json)

在完整 605 题上，从 6k 到 12k，DQ 的质量差为 +0.22 点 [−2.36, +2.76]，三来源等权输入减少 10.15%，总输入减少 10.18%。PQ-A 的质量差为 −1.38 点 [−4.07, +1.30]，三来源等权输入减少 9.16%，总输入减少 9.24%。PQ-A 的净节省来自 QASPER 少用 101,862 tokens，MuSiQue 和 Persona 则多用 19,677 和 4,794。同期 DEV150 上，计入加载的 p50/p95 时延为 DQ 1,478/2,115 毫秒、PQ-A 1,315/2,192 毫秒、B1 1,032/1,576 毫秒。PQ-A 的中位时延较低，尾部 p95 较高。主学习曲线保持同一原生任务、8 个可评分对象和 2,048-token 预算。[分项成本 CSV](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-12000/learning-curves/checkpoint-costs.csv) [训练曝光曲线](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-12000/learning-curves/exposure.pdf) [推理资源图](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-12000/learning-curves/deployment-resources.png)

在 36 个已曝光开发组的 72 个状态上，分别用各自实际生成训练标签的 6k 策略测量继续读取后的结果。DQ 在 63 个应停状态中全部过读，9 个应读状态全部继续。PQ-A 在 59 个应停状态中过读 53 次，在 13 个应读状态中误停 1 次。有限动作对平均 regret 分别为 0.08988 和 0.06455。DQ 平均高估净收益 0.11974，其中质量差高估贡献 0.10144。PQ-A 相应为 0.02653 和 0.00327，其余 0.02326 来自成本低估。两臂冻结的后续策略不同，分母也随之变化。该结果用于解释完整方法的决策，单独损失的归因沿用 6k 同数据实验。[停止误差与逐臂费用](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-12000/aligned-stopping-results.json)

相同候选的价值会随已读材料改变。在 36 组诊断中，两种方法各自的实测净收益都在相同的 5 题上改变正负号，覆盖三个来源。两个模型都未能在这 5 题中的任何一题同时判对两个状态。以 QASPER 论文 1906.10225 的第 48202 题为例，先读对象 4 后再读对象 0，PQ-A 的实测答案 F1 从 0 升至 0.333，扣除成本后的收益为 +0.243，它却选择停止。先读对象 5 时，同样再读对象 0，F1 从 0.545 降至 0，净收益为 −0.635，停止才是正确动作。DQ 在这两个状态均选择继续。此例说明平均读取减少可以同时伴随有价值读取被跳过，支持继续检验对已读内容的条件判断。[原生组逐例与实测分解](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-12000/observed-context-reversals.json)

12k 两臂训练合计新增 12,000 次实际请求。此后的 DEV150、停止诊断与 TUNE 补充评价分别新增 450、162、910 次，全项目至该阶段共结算 35,525 次，未知费用为零。工程目标还需要共同单位的实际总成本和质量非劣证据。[阶段总账](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-12000/tune-extension/project-reader-costs.json)

### 值头初始化的受控比较

12k 的 DQ 对齐读出中，质量增益高估仍占净收益误差的主要部分（+0.10144 / +0.11974）。据此接续第 5.3 节暂缓的初始化比较。两个 DQ 都继承已完成的 S1 编码器，在同一份 2k warm 反馈上按 seed 11、同一数据顺序、直接监督目标和 54 次更新训练。对照使用原 S1 的四个控制值头，另一臂使用同种子构造器生成的四个新值头。两臂各自从同一 S1 起点训练一次，原对照复用已发布的 warm 权重。

在真实 S1 权重上进行了 CPU 初始状态核对。140 个值头之外的张量逐值相同，16 个值头张量均与同种子新建模型逐值一致，且全部有别于原 S1 张量。两条加载路径结束后的训练随机数状态相同，核对耗时 8.63 秒、Reader 请求为零。GPU 实验已登记在三种子开发选择冻结后，使用同一资源窗口。它比较已有 72 个状态的停止误差，并在自然 DEV150 轮换两种 warm 模型，计划最多新增 300 次评价请求、零次训练请求。初始化对自然质量、输入用量与误停的影响仍待这两臂实测。[初始化比较登记](/cra/milai-experiments/v13-qrag/r1/head-initialization/design.json) [真实初值核对](/cra/milai-experiments/v13-qrag/r1/head-initialization/cpu-start.json) [运行状态](/cra/milai-experiments/v13-qrag/r1/head-initialization/status.json)

## 24k 入选与采集

计划第 9.2 节的条件探索选择独立拟合分歧。原 2k PQ 采样器在 72 个已曝光状态中标记 6 个，命中原部署 55 个错误中的 5 个，仅覆盖实测有限动作 regret 的 3.17%。在相同权重的四种三头组合中，两种仍命中 5 个错误，另两种命中 0 个。把探测预算固定为 6 个状态、在截止分数并列时均分机会，四种三头组合的期望 regret 覆盖为 3.17% 至 7.04%。在同一组 72 个状态中等概率抽取 6 个，期望覆盖为 8.33%。这些统计覆盖已曝光状态上的单个候选动作对，每对按单位价格计。[共享头与相同预算对照](/cra/milai-experiments/v13-qrag/r1/independent-warm-disagreement/shared-head-controls.json)

独立拟合比较已登记在 24k 开发读出之后的串行窗口。使用已完成的 S1 种子 11、29、47，各自以相同 2k warm 反馈拟合原 paired 目标，复用已发布的 seed 11，另两份拟合也沿用最终复验的正常权重路径。每个独立模型先平均自己的四个头，再对三个模型应用原结构化分歧分数。主读出固定 seed 11 原部署的错误集合与探测预算，按来源和完整原生组报告配对区间，同时计量拟合时间、模型加载、三次前向开销。该实验新增训练与评价 Reader 请求均为零。独立拟合的覆盖结果待实际模型读出。[诊断登记](/cra/milai-experiments/v13-qrag/r1/independent-warm-disagreement/design.json) [运行状态](/cra/milai-experiments/v13-qrag/r1/independent-warm-disagreement/status.json)

11 月 30 日 01:16，依据完整 TUNE605 和上述停止诊断，将 DQ 和 PQ-A 同时登记到 24k。两者在相同部署预算下均减少了读取，质量区间仍包含有实际意义的收益与损失。此次继续检验更长训练的质量与成本变化，保留 DQ 作均匀采集的直接监督对照。每种方法用自己的 12k 权重采集，各自最多新增 12,000 次训练反馈。三臂同期 DEV150 上限另计 450 次。跨采集种子的采样效率尚无重复证据。[训练登记](/cra/milai-experiments/v13-qrag/r1/selection-a11-24000.json) [DQ 实时收据](/cra/milai-experiments/v13-qrag/r1/collection/a11-DQ-24000/progress.json)

11 月 30 日 03:15 核对了 DQ 采集中首次跨过 6,000 次新增请求的完整包前缀（编号 000000 至 001593）。这 1,594 个 TRAIN 根状态来自 1,379 个原生组，共有 6,003 次反馈曝光与 6,003 个不同的实际账本槽，未知费用为零。MuSiQue、QASPER、Persona 分别占 3,776、1,662、565 次。全部请求合计输入 6,342,978、输出 378,490 个 Reader tokens。5,189 个终端动作均有实测质量和成本。1,588 个可比较 READ/HANDOFF 动作对中，199 对读取净收益为正，1,389 对停止收益更高，其中 1,274 对为观测质量持平且读取更贵。这是冻结 DQ 12k 续跑策略生成的训练数据。24k 权重的自然任务质量须在拟合后测量。[训练包与动作标签](/cra/milai-experiments/v13-qrag/r1/collection/a11-DQ-24000/packs) [原始费用收据](/cra/milai-experiments/v13-qrag/r1/collection/a11-DQ-24000/receipts)

11 月 30 日 05:11，DQ 从 12k 到 24k 的采集关闭。3,199 个训练根来自 2,547 个不同原生组，共计 12,000 次新增曝光和 12,000 次实际请求。MuSiQue、QASPER、Persona 的请求数依次为 7,528、3,330、1,142。37 次已付格式失败计入费用，另有 338 条零新增请求收据，未知费用与未归包曝光均为零。新增 Reader 输入 12,693,165、输出 761,583 tokens。追溯同一 DQ 路线的共同 warm、6k 固定池和两轮自身策略采集，累计得到 24,000 次反馈曝光、24,000 次物理请求。此时全项目已结算 47,525 次请求，对应 47,525 个不同的 provider 响应 ID。[DQ 完整采集收据](/cra/milai-experiments/v13-qrag/r1/collection/a11-DQ-24000/progress.json) [逐阶段计量](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-24000/acquisition-costs/DQ.json) [采集关闭时的项目总账](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-24000/acquisition-costs/project-at-DQ-close.json)

按已登记的用途拆开这 47,525 次物理请求，价值模型训练反馈使用 32,684 次，QR 在线轨迹使用 6,048 次（含早期 S0 的 48 次），已曝光停止诊断使用 318 次。自然 DEV 曲线、完整或补充 TUNE、校准读出分别使用 3,450、3,935、1,089 次。另有 1 次来自 S0 的 TRAIN episode 读出。各项相加与物理总账一致，兼容复用仍归于最初产生费用的运行。[按用途逐项对账](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-24000/acquisition-costs/project-roles-at-DQ-close.json)

该轮 DQ 采集墙钟 14,031.12 秒，控制器驻留 3.9000 GPU 小时，实测前向 1,507.82 GPU 秒。12,000 条新增请求全部记录客户端时长，合计 8,739.58 秒，Reader lease 等待另计 136.05 秒。7,218 个预定义动作对的质量和成本均可测。在 3,189 个读取与停止的比较中，394 个读取净收益为正，2,795 个停止收益更高，后者中有 2,565 个是质量平局且读取更贵。训练器随后从 DQ 12k 权重加载这批新包，按原直接监督目标、seed 11、批量 32 拟合三遍。[动作对的完整观测支持](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-24000/acquisition-costs/DQ-action-support.json) [拟合收据](/cra/milai-experiments/v13-qrag/fits/r1-a11-f11-DQ-24000/run.json)

05:43:50，DQ 24k 权重已保存，并在重新加载后复现训练结束时的动作评分。训练循环实测 1,951.82 秒，300 次优化更新共使用 9,597 个根曝光，其中 MuSiQue、QASPER、Persona 分别为 5,763、2,877、957 个。权重文件为 1,225,567,111 字节，逐步记录与发布收据一致。05:44:21，PQ-A 的首个完整包已有 4 次实际请求，采样和完整后续策略都绑定到 PQ-A 自己的 12k 权重。两臂的 24k 自然任务质量将在同期窗口测量。[DQ 24k 权重](/cra/milai-experiments/v13-qrag/weights/round-models/r1-a11-f11-DQ-24000/checkpoint) [DQ 逐步更新记录](/cra/milai-experiments/v13-qrag/fits/r1-a11-f11-DQ-24000/curve.jsonl) [PQ-A 新轮采集合同](/cra/milai-experiments/v13-qrag/r1/collection/a11-PQ-A-24000/round.json)

07:14 核对了 PQ-A 首次跨过 3,000 次新增请求的完整包前缀（编号 000000 至 000793）。794 包覆盖 730 个原生组，3,001 次新增反馈对应 3,001 个不同账本槽。正优先级、预留随机与零优先级回退各占 1,755、755、491 次。9 次已付格式失败包含在内，另有 80 条零新增请求收据。2,604 个终端动作均有质量与后续成本观测。该前缀中已选包的定价记录涵盖 1,147 个候选包、4,462 次本地终端续跑，记录的定价控制器前向合计 306.58 GPU 秒。[首次 3k 的逐类计量](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-24000/acquisition-costs/PQ-A-first-3000.json)

08:44，PQ-A 首次跨过半程的完整前缀含 1,593 个包、1,379 个原生组，6,002 次曝光全部对应独立账本槽。正优先级选择贡献 3,407 次，预留随机 1,501 次，零优先级回退 1,094 次。Reader 输入 6,301,582、输出 377,055 tokens，19 次已付格式失败已计入。该前缀给 2,242 个候选包定价，执行 8,732 次本地终端续跑，记录定价控制器前向 600.81 GPU 秒。DQ 跨过同一门槛时为 6,003 次实际请求，给 1,594 个候选包定价，执行 6,146 次本地终端续跑，定价控制器前向 495.28 GPU 秒。这两段数据各覆盖 1,379 个原生组，其中 415 组重合。[半程按选择方式、来源、定价与唯一账本槽核对](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-24000/acquisition-costs/PQ-A-first-6000.json)

09:43 的资源读数按实际作业目录去重。三份 S1 与十二份结果模型拟合合计 20.693 个已计量 GPU 作业小时，其中三份 S1 占 18.303 小时。七个训练反馈采集目录合计记录控制器驻留 14.949 GPU 小时。PQ-A 本轮仍在运行，上一轮有一次中断尾段时长缺测，因此这个采集数是当时的已观测量。正式 QR 6k 边界的控制器驻留为 2.803 GPU 小时。上游 REF 的完整重跑训练为 48.504 GPU 作业小时，计入此前尝试后的已知 REF 作业开销为 70.428 GPU 小时。表中保留各自的时间范围、等待时间与前向计量。[控制器与参考模型资源明细](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-24000/acquisition-costs/training-resource-snapshot.json)

已在 24k 开发结果产生前登记完整 TUNE605 与停止诊断，队列等待本次训练和同期 DEV150 关闭。每个方法另购 455 个未覆盖的开发题，两者合计上限 910 次。诊断使用各自冻结的 12k continuation，两者上限另计 312 次。完整 TUNE 将分别报告相对 6k、相对前一 12k 阶段的原生组配对变化。已用真实 12k 观测重复构造相邻阶段作离线验证，重现既有 6k→12k 各项数值，相同观测的相邻差及区间均为零。[开发读出登记](/cra/milai-experiments/v13-qrag/r1/24k-development-decision.json) [离线核对](/cra/milai-experiments/v13-qrag/r1/verified-policy-tune-stage-comparison.json)

### PQ-A 的 24k 训练数据

11:42:25，PQ-A 采集关闭。3,205 个根来自 2,507 个原生组，新增 12,000 次曝光对应 12,000 次真实请求，未知费用和未归包曝光均为零。MuSiQue、QASPER、Persona 各使用 7,504、3,341、1,155 次。正优先级、预留随机、零优先级回退依次使用 6,615、3,001、2,384 次。36 次已付格式失败计入费用，另有 434 条零新增请求收据。该轮完整包的定价记录覆盖 4,336 个候选包、16,897 次本地终端续跑。7,306 个预定义动作对的质量和成本均可测。在 3,204 个 READ/HANDOFF 比较中，407 个读取有正净收益，2,797 个停止收益更高，其中 2,561 个为质量平局且读取更贵。[采集关闭收据](/cra/milai-experiments/v13-qrag/r1/collection/a11-PQ-A-24000/progress.json) [动作对和选择方式](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-24000/acquisition-costs/PQ-A-action-support.json)

| 各自从 12k 到 24k，实际新增 12,000 次请求 | DQ | PQ-A |
| --- | ---: | ---: |
| Reader 输入 / 输出 tokens | 12,693,165 / 761,583 | 12,608,538 / 758,595 |
| Reader 客户端累计秒数 / 使用权等待秒数 | 8,739.58 / 136.05 | 8,850.49 / 149.09 |
| 采集墙钟秒数 | 14,031.12 | 21,490.15 |
| 控制器驻留 GPU 小时 | 3.900 | 5.972 |
| 控制器前向 GPU 秒 | 1,507.82 | 4,312.10 |

本阶段 PQ-A 的采集 Reader 输入比 DQ 少 0.67%，控制器前向 GPU 时间为 DQ 的 2.86 倍。两条路线各自累计得到 24,000 次训练反馈曝光。按本项目已经支付的请求追溯整条训练链，DQ 为 24,000 次，PQ-A 为 22,684 次，相差的 1,316 次来自早期共同机制池的兼容复用。两臂采集关闭时，项目累计结算 59,525 次 Reader 请求，对应 59,525 个不同的 provider 响应 ID。PQ-A 的拟合从自己的 12k 权重开始，配对目标、种子 11、批量 32、三遍数据，对应 303 次计划更新。[逐轮计量](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-24000/acquisition-costs/PQ-A.json) [全项目账本](/cra/milai-experiments/v13-qrag/r1/policy-a11-f11-24000/acquisition-costs/project-at-PQ-A-close.json)

## 执行入口和当前结论

24k 出分前已冻结共同训练预算的选择规则。对 6k、12k、24k 的入选方法回读相同 TUNE605 的原生任务，在宏质量下界距离最优不超过 1 个百分点的部署中，以实测 Reader 输入总数选训练点。若入围部署有任何一个缺完整输入计量，则按质量选择。平局先取质量较高者，再取较早训练点。两种方法随后在这一共同训练点上，各自获得相同的五个 λ 校准机会。这里的 1 点是开发筛选容差，正式非劣性仍由独立确认检验。在已关闭的 6k 与 12k 上回放，该规则取 PQ-A 的 6k 点。正式决定还需 24k。最终开发队列通过内核进程句柄等待 24k 全套读出，随后顺序执行选择、校准、诊断、预算与粒度迁移、冻结数据上的复验。复验最多新增 2,420 次 TUNE 部署请求，新增训练 Reader 请求为零。[预算选择登记](/cra/milai-experiments/v13-qrag/r1/training-point-through-24000/rule.json) [两阶段真实回放](/cra/milai-experiments/v13-qrag/r1/verified-precalibration-stage-selection.json) [最终开发队列状态](/cra/milai-experiments/v13-qrag/r1/final-development-status.json)

独立确认已接到冻结三种子评价的下游。注册器按最终入选方法去重，用完整原生组和已测开发方差在 25%、50%、100% 容量格点上规划功效，并保存真实请求上限。登记完成后才轮换派发、做两项 Holm 主检验与项目费用汇总。Reader 输入同时报告三来源等权的配对变化和按注册题量汇总的工作量变化。后者先统计每个部署的完整输入总量，再在同一方法的拟合种子间取均值。11 月 30 日 01:41 时，训练已新增 1,275 次 DQ 反馈，独立确认仍为零次请求。[确认登记状态](/cra/milai-experiments/v13-qrag/r1/final-registration-status.json) [独立确认执行状态](/cra/milai-experiments/v13-qrag/r1/registered-confirmation-status.json)

以下路径相对本 R1 的 MiLAi-Lab 工作树。实验解释器为既有 verification-env-v1/bin/python。资源 owner 交接后，第一阶段入口按已登记的相同路径恢复，执行固定池、同数据拟合、QR 6k、同期 DEV150 与开发诊断。Reader 成本使用现有账本，训练、派发及评价的原始产物留在持久实验目录。两个结果目标的拟合不会增加训练 Reader 调用。

```bash
R=/cra/milai-experiments/v13-qrag
PY=/data/milai-experiments/20261116-small-memory-control/verification-env-v1/bin/python
REF="$R/ref/official-musique-tune300-seed42-replay-20261126/Nov26_01-06-20_QRAG_musique"
export PYTHONPATH="$PWD/src" HF_HOME="$R/staging/gte/hf-cache"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
export CUDA_VISIBLE_DEVICES="${MILAI_CTRL_GPU:?use assigned controller GPU}"
"$PY" tools/run_memory_control_v13_r1.py --root "$R" --ref-result "$REF/reference-result.json"
```

四臂同数据拟合的实际入口如下。它使用各方法自己的 warm parent，所有阶段的原始命令由第一阶段入口重建。在已有完整拟合目录上，该调用核对原有收据与权重。

```bash
"$PY" tools/schedule_memory_control_v13_initial.py --root "$R" --window fit \
  --ref-result "$REF/reference-result.json" -- "$PY" tools/run_memory_control_v13_rounds.py \
  --root "$R" --weights "$R/weights/round-models" --s1 "$R/staging/gte/s1/checkpoint" \
  --curve "$R/rosters/curve-2048.json" --until 6000 --acquisition-seed 11 --fit-seed 11 \
  --frozen-data --refit-only --refit-method DQ --refit-method PQ-U \
  --refit-method TIE-U --refit-method NET-U
```

S1 与终局质量头的同状态 CPU 读出可从已付捕获重建。此命令仅重新计算 S1 前向和已保存分数的统计量。

```bash
CUDA_VISIBLE_DEVICES='' OMP_NUM_THREADS=4 "$PY" tools/report_memory_control_v13_r1_errors.py \
  --capture "$R/evidence-diagnostic" --initializer "$R/staging/gte/s1/checkpoint" \
  --score DQ-2k "$R/r1/warm-direct-error-split.json" --score DQ-6k "$R/r1/dev72-DQ-6000.json" \
  --score PQ-A-6k "$R/r1/dev72-PQ-A-6000.json" --score NET-U-6k "$R/r1/dev72-NET-U-6000.json" \
  --out "$R/r1/s1-quality-gap-alignment.json"
```

两条自身策略的 12k 阶段使用如下实际入口。每条路线在独立的 acquisition 目录中保存冻结 continuation 身份、完整 pack 和物理费用。两个新权重都关闭后，再轮换 DQ、PQ-A 与 B1 的 DEV150 窗口。

```bash
"$PY" tools/schedule_memory_control_v13_initial.py --root "$R" --window policy --wait-owner \
  --ref-result "$REF/reference-result.json" -- "$PY" tools/run_memory_control_v13_rounds.py \
  --root "$R" --weights "$R/weights/round-models" --s1 "$R/staging/gte/s1/checkpoint" \
  --curve "$R/rosters/curve-2048.json" --until 12000 --acquisition-seed 11 --fit-seed 11 \
  --policy-selection "$R/r1/selection-a11-12000.json"
```

在 6k、12k、24k 的真实开发读出中选定共同训练点后，`tools/finalize_memory_control_v13_r1.py` 接入同一套注册、拟合与评价器。其 `select` 对已选方法的五个相同 λ 机会轮换 CALIBRATION，冻结读出后做完整 TUNE605。`repeat` 从现有 29/47 的 S1 权重重放所选方法的冻结数据链，沿用 seed 11 选定的 λ，并输出原有独立确认程序读取的 selection 文件。`transfer` 在 512、1,024 两档预算内分别轮换最终模型和实际基线，在 2,048 预算内轮换严格 R2、严格 R3、最低可用与最高可用粒度。原 2,048 学习策略的质量比较使用已付完整 TUNE 投影。该设计共计最多 1,200 次新增评价，直接对照报告各来源相同对象首步级别不同且终端 wire 相同的数量。`aligned-point` 在已曝光的 36 个开发组上，按各自训练标签实际使用的 continuation 重建有限动作对。12k 两个方法的这项开发评价合计最多 312 次新请求，已有终端回复仅在原生协议和完整 wire 相容时复用。[12k 对齐诊断登记](/cra/milai-experiments/v13-qrag/r1/12k-aligned-decision.json)

24k 复用上述训练入口，将终点和 selection 文件同步改为 `24000` 与 `selection-a11-24000.json`。12k 完整 TUNE605 补充读出的入口为 `tools/evaluate_memory_control_v13_r1.py --root "$R" --extend-policy-point 12000`，用相同校准前部署复核 24k 时可将终点改为 24000。

用带 Matplotlib 的解释器可从已关闭的逐臂结果重建完整 TUNE 曲线，同时导出两种输入节省率。

```bash
/usr/bin/python3 tools/report_memory_control_v13_curves.py paired-tune \
  --root "$R" --through 12000 --policy PQ-A --baseline DQ \
  --output "$R/r1/policy-a11-f11-12000/learning-curves"
```
