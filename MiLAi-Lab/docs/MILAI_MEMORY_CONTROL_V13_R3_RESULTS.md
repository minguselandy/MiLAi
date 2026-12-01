# MiLAi R3 记忆 Token 策略迭代实验

在 48 个冷启动 DEV 单元上，两轮 MTPI 相对同窗口冻结 PQ-A 的三来源等权质量差为 **-9.98 个百分点**，配对原生组 95% 区间为 [-21.84, +0.68]。实际平均 Reader 输入差为 **-9.37%**。相对同一结构的预热策略，质量差为 **-2.05 点**，区间为 [-6.25, +0.09]。

阶段 B 的扩展条件尚未全部满足，本次主实验在小规模闭环结束。
本轮只进行了一个拟合与采集种子的开发试验。确认性泛化需要冻结方法后另建未曝光原生组。

## 冷启动任务与成本

| 策略 | MuSiQue | QASPER | PersonaMem | 等权宏质量 | 每成员平均输入 |
| --- | ---: | ---: | ---: | ---: | ---: |
| B0 冻结 PQ-A | 12.50 | 29.89 | 31.25 | 24.55 | 1319.3 |
| B1 共享预热策略 | 6.25 | 31.12 | 12.50 | 16.62 | 1161.9 |
| M 两轮 MTPI | 6.25 | 31.21 | 6.25 | 14.57 | 1195.7 |

每个来源 16 个原生组。MuSiQue 的两成员共同决定门控 F1，QASPER 使用答案 F1，PersonaMem 使用准确率。质量以百分点计。成本取实际提示输入，MuSiQue 按每个配对成员折算。区间按预登记清单顺序分来源重采样完整原生组 5,000 次。

| M 相对 B0 | 质量差（百分点） | 配对 95% 区间 |
| --- | ---: | --- |
| MuSiQue | -6.25 | [-25.00, +12.50] |
| QASPER | +1.32 | [-15.44, +19.03] |
| PersonaMem | -25.00 | [-50.00, -6.25] |

2048 材料 token 的主配置超出 ±5% 输入容差，已在相同任务上按预登记补测 1024 材料 token。下表两列分别给出宏质量和每成员实际输入。

| 策略 | 1024 预算 | 2048 预算 |
| --- | ---: | ---: |
| B0 | 26.20 / 1130.6 | 24.55 / 1319.3 |
| B1 | 9.69 / 876.8 | 16.62 / 1161.9 |
| M | 9.69 / 935.1 | 14.57 / 1195.7 |

| 主预算部署 | 原生单元端到端 p50 / p95（秒） | 每请求控制器均时（毫秒） | GTE pair 首次编码 / 缓存命中 |
| --- | ---: | ---: | ---: |
| B0 | 1.81 / 3.42 | 282.8 | 原 PQ-A 编码路径 |
| B1 | 1.60 / 3.35 | 219.4 | 918 / 953 |
| M | 1.62 / 3.56 | 230.6 | 937 / 998 |

每个自然任务从空的策略 pair 缓存开始。端到端计时包含该单元的初次编码、Host 准备、Reader 及原生评分，MuSiQue 包含两个成员。模型进程启动与索引构建另行计量。

[质量成本图](/cra/milai-experiments/v13-qrag/r3/stage-b/quality-cost.png) · [分来源时延、输入输出、首次编码及完整配对统计](/cra/milai-experiments/v13-qrag/r3/stage-b/results.json)

## 课程、策略更新与机制

| 轮次 | 主根 | 原生组 | 后段根 | 独立重复根 | 抽样次数 | 不同首动作终局（含锚） | 接受更新 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 48 | 34 | 24 | 12 | 192 | 198 | 2 |
| 2 | 48 | 44 | 12 | 12 | 192 | 211 | 4 |

第一轮初始更新的开发 KL 为 0.03452，超过 0.02 上限后回退。按事先登记的唯一调整，学习率改为 0.000025。第二轮沿用该学习率。

| 预登记扩展条件 | 观察 |
| --- | --- |
| 已读内容改变下一步分布 | 满足 |
| 后段读取的正效用可复测 | 满足 |
| 相同早期首动作在改变续走后质量和效用均上升 | 满足 |
| M 的冷启动宏质量高于 B1 | 未达到 |

一次配对实例来自 MuSiQue 任务 476。相同首动作的完整轨迹从 `read_3 → read_0 → handoff` 变为 `read_3 → read_0 → read_2 → handoff`，原生质量由 0.00 变为 1.00。配对成员的动作轨迹一致。这是一次实测路径差异，Reader 独立回答的波动仍会影响其分数。

最终策略在 313 个实际已读状态上接受语义遮蔽检查。保留槽位、长度、角色、历史和预算后，下一步分布的平均总变差为 0.1077，其中 53 个状态改变最高概率动作。这是对策略输入的干预。

后段独立复测覆盖 25 个被抽中的 READ 比较，其中 8 个在两次测量中均优于同根交接。早期状态共有 38 个相同首动作获得两轮真实重测。9 个出现后续轨迹变化，2 个同时出现轨迹变化、质量和效用上升。

M 和 B1 有 38/48 个 DEV 单元向 Reader 发送了完全相同的请求，其中 2 个在独立回答中获得不同分数。另有 10 个单元改变了请求，其中 0 个的质量发生变化。各组的有益读取误停机会、无益读取概率、同对象粒度差、共同锚相关性及菜单覆盖诊断见原始结果。单次拟合和有限抽样制约了机制归因。

[复测、首动作、概率与区间](/cra/milai-experiments/v13-qrag/r3/stage-b/results.json) · [证据进入菜单的子集](/cra/milai-experiments/v13-qrag/r3/stage-b/recall-diagnostic.json) · [可见文本与重载概率](/cra/milai-experiments/v13-qrag/r3/stage-b/checkpoint-replay.json)

## 模型、合法观察与执行

小策略使用两层集合注意力、384 宽度、6 个头、1536 维前馈层。冻结 GTE 的参数量为 305,959,681，可训练参数为 4,017,025。每个对象一个槽位，预览与合法读取正文按冻结 R2 文本额度编码。获取状态和实际交付顺序作为独立特征参与决策。

共享预热使用 5,673 个 TRAIN 状态和 356 次更新。MuSiQue、QASPER 各 2,000 个，PersonaMem 1,673 个。每来源为 PQ-A 行为和支持路径各预留最多 1,000 个名额，PersonaMem 的支持路径按规则入选 673 个。各状态在拟合中使用来源和原生组归一权重。

效用为原生质量减去 0.05 × 实际输入 / 2048。主任务每个根测空参 HANDOFF 和四次有放回的非锚抽样。重复抽到同一动作保留抽样次数。训练和部署使用相同的分类采样。Reader 的独立重复以同一 wire 新取回答。

阶段 A 在三个来源重放旧轨迹，并在真实 Host 上执行不同交付参数。六种枚举条件的最大期望误差为 2.8e-17，最大梯度误差为 5.6e-17。阶段 A 新增 Reader 请求为零。

[阶段 A 原始测量](/cra/milai-experiments/v13-qrag/r3/stage-a.json.gz) · [预热输入逐条重放](/cra/milai-experiments/v13-qrag/r3/warm-feature-replay.json) · [最终小策略权重](/cra/milai-experiments/v13-qrag/r3/pi2/policy.pt) · [冻结身份、角色、种子与预算](/cra/milai-experiments/v13-qrag/r3/stage-b/registration.json)

## 支出与对照范围

阶段 B 实际结算 1,108 次物理请求，取得 1,108 个不同的提供方响应 ID。未结状态数为 0。硬上限为 1,200 次。完整恢复前后的项目账本均为 527,938，1,108 份收据保持原样。材料 token 只计入一次 Reader 输入。

| 阶段 | 实际请求 | 输入 token | 输出 token |
| --- | ---: | ---: | ---: |
| dev | 192 | 221,240 | 9,703 |
| dev1024 | 192 | 182,054 | 10,434 |
| mining | 46 | 60,784 | 2,269 |
| r1 | 263 | 287,376 | 11,518 |
| r1-repeat | 66 | 66,883 | 2,948 |
| r2 | 277 | 272,295 | 13,653 |
| r2-repeat | 72 | 67,753 | 3,288 |

Q-RAG 的本地官方 MuSiQue 参考运行有 10,000 次优化更新与 960,000 个 transition，使用支持事实完成反馈。历史 MiLAi QR 的 6,000 次反馈点有 118 次更新与 16,957 个有质量标签的 transition，优化原生 Reader 终局和未来成本。R3 在同一可见文本与 Host 动作合同下实现了 Q-RAG-support adapted，并完成 1 次优化、15 个真实 transition 的实现核验。该核验没有自然任务比较结果。 [适配核验与两套运行证据](/cra/milai-experiments/v13-qrag/r3/qr-support-verification/result.json) · [Q-RAG 原论文](https://proceedings.iclr.cc/paper_files/paper/2026/file/372dee09e0c3c17df69d990b4735adac-Paper-Conference.pdf)

协议固定于 R2 基点 `cf723bb7`。新增实验数据、清单、账本及小模型位于 `/cra/milai-experiments/v13-qrag/r3`。训练沿用本地三来源发行库和 GTE 权重，SHA 校验已禁用。GPU 0/1 承载冻结 Reader，GPU 2/3 用于控制器。阶段 A 的冷暖时延是三个重放样本的测量，历史预热与分批采集的全程 GPU 驻留缺少连续采样。

[各物理请求与 wire](/cra/milai-experiments/v13-qrag/r3/stage-b/receipts) · [按调用记录的资源](/cra/milai-experiments/v13-qrag/r3/runtime-events) · [当前确认组库存](/cra/milai-experiments/v13-qrag/r2/confirmation-capacity-check.json)

## 复现

从本分支的 MiLAi-Lab 目录运行。现有产物使用同一根目录恢复，训练与重放的阶段命令如下。

```bash
export PYTHONPATH=src:tools HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=3 MKL_NUM_THREADS=3 CUDA_VISIBLE_DEVICES=2
runner=/data/milai-experiments/20261116-small-memory-control/verification-env-v1/bin/python
for stage in audit warm-labels warm-fit course qr-support pilot verify-resume replay report; do
    "$runner" tools/run_memory_control_v13_r3.py "$stage" || exit 1
done
```
