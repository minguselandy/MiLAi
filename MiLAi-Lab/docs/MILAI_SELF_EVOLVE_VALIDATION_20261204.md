# MiLAi 自进化任务交付验证

日期：2026-12-04。基点：`91993f5b725903a42ef9bf2281bd337275ae1901`。

## 已实际执行

从补丁文件集合运行：

```bash
python -m unittest discover -s MiLAi-Lab/tests -p 'test_*.py' -v
```

结果 **70 项通过，0 失败**：

| 组件 | 通过数 | 关键覆盖 |
| --- | ---: | --- |
| KL 投影与 NumPy 真实梯度 | 13 | 完整 KL、未测概率保持、微小差距、等价终局比率、有限差分、实际 Adam 权重更新 |
| Codex 任务监督器 | 19 | 单实例锁、进程身份恢复、真实超时、保留独立进程、重复故障换假设、六方法后继续full、拒绝自报完成、残留attempt不重发 |
| 原子请求预算 | 9 | 并发预占、Mu整对预算、恢复不清零、unknown/失败计数、内存修改不能升额、路径固定、连接关闭 |
| 自然实验产物验收 | 29 | startup不能冒充full、原生组、真实更新记录、相同S0起点、成本/seed配对、预算、Mu双成员、缺失证据拒绝 |

这些测试使用明确的临时 fixture 验证软件行为。fixture 不是训练样本、不是实际 Reader 收据，不能作为自然实验完成证据。

所有新增 Python 文件已做语法解析，`control_projected_fit.py` 与其 torch 测试已做编译检查；启动 shell 通过 `bash -n`。JSON 配置和数值实验 JSON 可完整解析。

## 已完成的受控数值训练

`verify_terminal_policy_projection.py` 已真实运行五个固定 seeds 的 NumPy Adam 训练，详见同目录微实验报告及 evidence JSON。共20,480个合成Bernoulli反馈，真实Reader调用为0。共享投影优于未共享投影，但本实验直接法更强；保留所有负面比较。

## 当前真实环境预检

实际执行 `run_memory_control_self_evolve.py --mode preflight`，返回退出码2，状态 `BLOCKED_ENVIRONMENT`，cycles=0。当前会话无 `/cra` 挂载、GPU、torch/transformers、已登录 Codex 或完整 Git checkout。因此没有启动服务器训练，也没有自然任务收益记录。用户已选择在现有服务器运行这项任务。

## 尚未运行且必须在服务器执行

**6 项 PyTorch 测试尚未运行**。在完整 GitHub checkout 与既有训练 Python 环境中执行：

```bash
cd MiLAi-Lab
PYTHONPATH=src:tools python -m pytest tests/unit/test_control_projected_fit.py -q
```

随后执行真实 GTE/769维 adapter batch、原生 Host rollout、固定 Reader 与原生 scorer 接入验证。完整 R4 数据/teacher/visibility/pooling/study 尚需按任务文件实现接入，不能由70项CPU测试推断已经完成。

## 改动范围与回退

新增内容均位于 MiLAi-Lab：方法、runner、tools、configs、tests、docs及精简数值证据。未变更 Product 的公开 API、Schema、权限或 Canonical 行为；未重写历史R3实验。没有执行整仓CI、GPU/Reader测试或产品发布。

通过独立分支交付，父提交为上述R3基点。需要退出本次任务时停止其已登记owner并切回原工作树；保留运行账本、checkpoint和失败结果。不要删除同机其他实验或覆盖历史结果。

## 解释限制

监督器和验收器提供恢复与证据一致性，不是抵抗任意恶意代码的安全边界。Reader预算模块必须接到实际唯一provider dispatcher才能限制调用。完成的负实验与正实验同样保留；没有新独立确认时统一标为 `DEVELOPMENT_ONLY`，不称创新已证实。
