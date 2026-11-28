# MiLAi V13-R1 实验结果

## 2026-11-28 接手与费用

北京时间 22:24 接手 V13。原生 REF 训练已正常退出，优化器记录至 10,000。旧调度器、12k 轮次驱动和 QR 训练、读出进程仍在等待。主均匀臂当时没有正式新增包，QR 正式收据为零。R1 从 V13 工作树建立独立分支，使用原有实验目录、S1、warm、角色表、模型和 Reader 服务。训练资源为 GPU2/3 的两张 A100 40 GB，既有 Reader 常驻 GPU0/1。实验按串行窗口执行。下载和新增模型、收据均位于 /cra。使用既有数据别名，实验内容校验关闭 SHA。

校验 PID、命令行、所属目录和收据后退出旧的无限期调度和超出第一阶段预算的队列。旧均匀子进程随驱动退出，在零新增收据处从相同协议接续。22:33 在完整包及 Reader lease 释放处交接。77 个包、269 次新增，累计项目账本 5,373 次，观察到 5,373 个不同 provider 响应 ID，未知费用和在途标记均为零。据此接手起点为 5,104。项目账本包含采集及其他研发读出。第一阶段训练新增上限 14,000，DEV150 新增上限 1,200。[首窗口账本](/cra/milai-experiments/v13-qrag/r1/first-window-project-cost.json)

正式 QR 的旧进程从首份 phase-wait 记录至交接经过 62.11 小时，当时处于模型分配之前。两次 warm 模型落盘后，持久 /cra 分区普通账户可用空间为 0，本作业实际写入账户可用物理空间约 48 GiB。QR 的原有续训写入器预留 4 GiB 物理余量。暂存和持久权重按各自挂载点计量。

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

02:18，原结构化 PQ-A 的 6k 数据关闭。两个臂共用 TRAIN 机制池和固定 π₀。PQ-A 使用原有的冻结 paired warm 采样器，PQ-U 按均匀规则选包。新增 4,000 次臂内曝光仅需 2,684 次新物理请求。新增 1,084 个根来自 972 个原生组，累计 warm 为 1,634 个根、1,416 组。两臂新增包共用 359 个根。最后 1 次额度在相容的完整包上结算，记录的未归包曝光与未知费用均为零。[主动臂收据](/cra/milai-experiments/v13-qrag/collection/a11-PQ-A-6000/progress.json)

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

02:28，PQ-A 已完成 102 次更新、3,252 个新增根曝光和发布重载，训练循环 637.45 秒。PQ-U 与 PQ-A 保持相同反馈曝光和相同遍数，包大小差异带来根状态数和优化器更新数差异。五个 GTE 6k 模型均已发布。按阶段去重的模型训练、GPU 驻留、选样定价及实际 TRAIN 组数见[训练成本表](/cra/milai-experiments/v13-qrag/r1/training-stage-costs.json)。

01:15，四份均匀 6k 权重完成相同 CPU 读出。四个模型在这 72 个状态的实测 READ/HANDOFF 比较中全部选 READ，过读均为 61/61，误停均为 0/11，平均有限池 regret 均为 0.08715。两种新目标改变了分数，在这个已曝光开发队列上没有改善停止选择。四个模型各自的四个头均在 61 个过读状态上共同判断错误。这些错误的单位定价分歧分数全部为零，覆盖的有限池 regret 也为零。实际 PQ-A 仍使用冻结的 2k 采样器选取 TRAIN 包。

| 6k 模型 | 共同 72 个状态 eU / eQ / eC | 过读 61 个状态 eU / eQ / eC |
| --- | --- | --- |
| DQ | +0.11759 / +0.08652 / +0.03107 | +0.24455 / +0.21440 / +0.03015 |
| PQ-U | +0.14607 / +0.11662 / +0.02945 | +0.27163 / +0.24302 / +0.02861 |
| TIE-U | +0.11435 / +0.08308 / +0.03128 | +0.24130 / +0.21094 / +0.03036 |
| NET-U | +0.11227 / +0.08089 / +0.03139 | +0.23946 / +0.20899 / +0.03047 |

来源差异仍然可见。DQ 在 MuSiQue、QASPER、Persona 上的平均质量增益误差分别为 −0.076、+0.068、+0.268。各来源均有 24 个状态。方法选择等待自然任务质量、真实成本与原生组区间。[匹配读出与来源分解](/cra/milai-experiments/v13-qrag/r1/dev72-gte-learning.json)

正式 QR 于 02:28 从独立的零反馈起点开始，执行边界为 6,000，实际合同保留 24,000 次反馈与 466 次计划更新。首个 32 条主轨迹的完整 batch 在第 51 次反馈处更新，TD 损失 0.0205321，学习率 1.875×10⁻⁷，训练用时 7.60 秒。S0 的 48 次历史请求仍在原试验账目。[正式合同](/cra/milai-experiments/v13-qrag/qr-11/run.json) [正式 QR 更新记录](/cra/milai-experiments/v13-qrag/qr-11/updates)

## 执行入口和当前结论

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

截至 2026-11-29 02:28，两个 6k 机制数据包和五个 GTE 模型均已关闭。正式 QR 已进入独占训练窗口。原生 QA、实际总成本、跨来源迁移及新鲜组确认结论等待相应数据。
