"""Render the R3 research report from reconciled measurements and frozen deployment artifacts."""

# Chinese Markdown paragraphs retain their punctuation and source lines.
# ruff: noqa: E501, RUF001
from __future__ import annotations

import argparse
from pathlib import Path

from milai_lab.runners.control_policy_iteration import read_gzip
from milai_lab.runners.control_r2_pool import read
from milai_lab.runners.control_r3_warm import SOURCES

NAMES = {"musique_full": "MuSiQue", "qasper": "QASPER", "personamem_v2": "PersonaMem"}
LABEL = {"B0": "B0 冻结 PQ-A", "B1": "B1 共享预热策略", "M": "M 两轮 MTPI"}


def interval(v):
    return f"[{v[0]:+.2f}, {v[1]:+.2f}]"


def render(root):
    base = root / "r3"
    out = base / "stage-b"
    r = read(out / "results.json")
    a = read_gzip(base / "stage-a.json.gz")
    init = read(base / "pi0/contract.json")
    qr = read(base / "qr-support-verification/result.json")
    c = r["comparisons"]
    m = c["M-B0"]
    increment = c["M-B1"]
    funding = r["accounting"]
    resume = read(out / "resume-check.json")

    def link(title, path):
        return f"[{title}]({path})"

    proceed = all(r["gates"].values())
    text = [
        "# MiLAi R3 记忆 Token 策略迭代实验",
        "",
        f"在 48 个冷启动 DEV 单元上，两轮 MTPI 相对同窗口冻结 PQ-A 的三来源等权质量差为 **{m['quality_difference_pp']:+.2f} 个百分点**，配对原生组 95% 区间为 {interval(m['interval_pp'])}。实际平均 Reader 输入差为 **{100 * (m['input_ratio'] - 1):+.2f}%**。相对同一结构的预热策略，质量差为 **{increment['quality_difference_pp']:+.2f} 点**，区间为 {interval(increment['interval_pp'])}。",
        "",
        (
            "阶段 B 的扩展条件已经满足。"
            if proceed
            else "阶段 B 的扩展条件尚未全部满足，本次主实验在小规模闭环结束。"
        ),
        "本轮只进行了一个拟合与采集种子的开发试验。确认性泛化需要冻结方法后另建未曝光原生组。",
        "",
        "## 冷启动任务与成本",
        "",
        "| 策略 | MuSiQue | QASPER | PersonaMem | 等权宏质量 | 每成员平均输入 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, v in r["table"].items():
        cells = " | ".join(f"{v['sources'][s]['quality_pp']:.2f}" for s in SOURCES)
        text.append(f"| {LABEL[name]} | {cells} | {v['quality_pp']:.2f} | {v['input']:.1f} |")
    text += [
        "",
        "每个来源 16 个原生组。MuSiQue 的两成员共同决定门控 F1，QASPER 使用答案 F1，PersonaMem 使用准确率。质量以百分点计。成本取实际提示输入，MuSiQue 按每个配对成员折算。区间按预登记清单顺序分来源重采样完整原生组 5,000 次。",
        "",
        "| M 相对 B0 | 质量差（百分点） | 配对 95% 区间 |",
        "| --- | ---: | --- |",
    ]
    for s, v in m["per_source"].items():
        text.append(
            f"| {NAMES[s]} | {v['quality_difference_pp']:+.2f} | {interval(v['interval_pp'])} |"
        )
    if r["cost_curve_1024"]:
        text += [
            "",
            "2048 材料 token 的主配置超出 ±5% 输入容差，已在相同任务上按预登记补测 1024 材料 token。下表两列分别给出宏质量和每成员实际输入。",
            "",
            "| 策略 | 1024 预算 | 2048 预算 |",
            "| --- | ---: | ---: |",
        ]
        for k, v in r["cost_curve_1024"]["table"].items():
            w = r["table"][k]
            text.append(
                f"| {k} | {v['quality_pp']:.2f} / {v['input']:.1f} | {w['quality_pp']:.2f} / {w['input']:.1f} |"
            )
    text += [
        "",
        "| 主预算部署 | 原生单元端到端 p50 / p95（秒） | 每请求控制器均时（毫秒） | GTE pair 首次编码 / 缓存命中 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for method, v in r["table"].items():
        first, tail = v["group_wall_p50_p95_s"]
        cached = (
            "原 PQ-A 编码路径"
            if method == "B0"
            else f"{v['first_pair_encodes']} / {v['pair_hits']}"
        )
        text.append(
            f"| {method} | {first:.2f} / {tail:.2f} | {v['mean_controller_ms']:.1f} | {cached} |"
        )
    text += [
        "",
        "每个自然任务从空的策略 pair 缓存开始。端到端计时包含该单元的初次编码、Host 准备、Reader 及原生评分，MuSiQue 包含两个成员。模型进程启动与索引构建另行计量。",
    ]
    text += [
        "",
        link("质量成本图", out / "quality-cost.png")
        + " · "
        + link("分来源时延、输入输出、首次编码及完整配对统计", out / "results.json"),
        "",
        "## 课程、策略更新与机制",
        "",
        "| 轮次 | 主根 | 原生组 | 后段根 | 独立重复根 | 抽样次数 | 不同首动作终局（含锚） | 接受更新 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for rd in r["rounds"]:
        text.append(
            f"| {rd['round']} | {rd['roots']} | {rd['groups']} | {rd['suffix']} | {rd['repeat_roots']} | {rd['draws']} | {rd['outcomes']} | {sum(u['accepted'] for u in rd['updates'])} |"
        )
    first_fit = read(base / "pi1/contract.json")
    if first_fit.get("initial_attempt"):
        rejected = first_fit["initial_attempt"][-1]["development_kl"]
        text += [
            "",
            f"第一轮初始更新的开发 KL 为 {rejected:.5f}，超过 0.02 上限后回退。按事先登记的唯一调整，学习率改为 {first_fit['lr']:.6f}。第二轮沿用该学习率。",
        ]
    labels = {
        "learned_semantic_sensitivity": "已读内容改变下一步分布",
        "suffix_replicated_positive": "后段读取的正效用可复测",
        "early_changed_improved": "相同早期首动作在改变续走后质量和效用均上升",
        "cold_M_B1_positive": "M 的冷启动宏质量高于 B1",
    }
    text += ["", "| 预登记扩展条件 | 观察 |", "| --- | --- |"]
    text.extend(
        f"| {label} | {'满足' if r['gates'][key] else '未达到'} |" for key, label in labels.items()
    )
    sem = r["checkpoint_replay"]["acquired_semantics"]["pi2"]
    suffix = r["mechanisms"]["repeated_suffix"]
    early = r["mechanisms"]["paired_early"]
    witness = next(
        (
            x
            for x in early
            if x["before"]["trace"][0] != x["after"]["trace"][0]
            and x["before"]["trace"][1:] == x["after"]["trace"][1:]
            and x["delta_quality"] > 0
            and x["delta_utility"] > 0
        ),
        None,
    )
    if witness:
        before, after = witness["before"], witness["after"]
        first = " → ".join(before["trace"][0])
        second = " → ".join(after["trace"][0])
        text += [
            "",
            f"一次配对实例来自 {NAMES[witness['source']]} 任务 {witness['task']}。相同首动作的完整轨迹从 `{first}` 变为 `{second}`，原生质量由 {before['quality']:.2f} 变为 {after['quality']:.2f}。配对成员的动作轨迹一致。这是一次实测路径差异，Reader 独立回答的波动仍会影响其分数。",
        ]
    same_stratum = r["wire_strata"]["M-B1"].get("same_wire", {})
    changed_stratum = r["wire_strata"]["M-B1"].get("changed_wire", {})
    same = same_stratum.get("units", 0)
    same_differences = same_stratum.get("different_scores", 0)
    changed_differences = changed_stratum.get("different_scores", 0)
    text += [
        "",
        f"最终策略在 {sem['states']} 个实际已读状态上接受语义遮蔽检查。保留槽位、长度、角色、历史和预算后，下一步分布的平均总变差为 {sem['mean_total_variation']:.4f}，其中 {sem['top_action_changed']} 个状态改变最高概率动作。这是对策略输入的干预。",
        "",
        f"后段独立复测覆盖 {len(suffix)} 个被抽中的 READ 比较，其中 {sum(x['advantage'] > 0 and x['repeated_advantage'] > 0 for x in suffix)} 个在两次测量中均优于同根交接。早期状态共有 {len(early)} 个相同首动作获得两轮真实重测。{sum(x['changed_continuation'] for x in early)} 个出现后续轨迹变化，{sum(x['changed_continuation'] and x['delta_utility'] > 0 and x['delta_quality'] > 0 for x in early)} 个同时出现轨迹变化、质量和效用上升。",
        "",
        f"M 和 B1 有 {same}/48 个 DEV 单元向 Reader 发送了完全相同的请求，其中 {same_differences} 个在独立回答中获得不同分数。另有 {48 - same} 个单元改变了请求，其中 {changed_differences} 个的质量发生变化。各组的有益读取误停机会、无益读取概率、同对象粒度差、共同锚相关性及菜单覆盖诊断见原始结果。单次拟合和有限抽样制约了机制归因。",
        "",
        link("复测、首动作、概率与区间", out / "results.json")
        + " · "
        + link("证据进入菜单的子集", out / "recall-diagnostic.json")
        + " · "
        + link("可见文本与重载概率", out / "checkpoint-replay.json"),
        "",
        "## 模型、合法观察与执行",
        "",
        f"小策略使用两层集合注意力、384 宽度、6 个头、1536 维前馈层。冻结 GTE 的参数量为 {a['frozen_parameters']:,}，可训练参数为 {a['trainable_parameters']:,}。每个对象一个槽位，预览与合法读取正文按冻结 R2 文本额度编码。获取状态和实际交付顺序作为独立特征参与决策。",
        "",
        f"共享预热使用 {init['roots']:,} 个 TRAIN 状态和 {init['updates']} 次更新。MuSiQue、QASPER 各 2,000 个，PersonaMem 1,673 个。每来源为 PQ-A 行为和支持路径各预留最多 1,000 个名额，PersonaMem 的支持路径按规则入选 673 个。各状态在拟合中使用来源和原生组归一权重。",
        "",
        "效用为原生质量减去 0.05 × 实际输入 / 2048。主任务每个根测空参 HANDOFF 和四次有放回的非锚抽样。重复抽到同一动作保留抽样次数。训练和部署使用相同的分类采样。Reader 的独立重复以同一 wire 新取回答。",
        "",
        f"阶段 A 在三个来源重放旧轨迹，并在真实 Host 上执行不同交付参数。六种枚举条件的最大期望误差为 {max(x['loss_error'] for x in a['objective']):.2g}，最大梯度误差为 {max(x['gradient_error'] for x in a['objective']):.2g}。阶段 A 新增 Reader 请求为零。",
        "",
        link("阶段 A 原始测量", base / "stage-a.json.gz")
        + " · "
        + link("预热输入逐条重放", base / "warm-feature-replay.json")
        + " · "
        + link("最终小策略权重", base / "pi2/policy.pt")
        + " · "
        + link("冻结身份、角色、种子与预算", out / "registration.json"),
        "",
        "## 支出与对照范围",
        "",
        f"阶段 B 实际结算 {funding['physical']:,} 次物理请求，取得 {funding['distinct_provider_ids']:,} 个不同的提供方响应 ID。未结状态数为 {len(funding['unresolved'])}。硬上限为 1,200 次。完整恢复前后的项目账本均为 {resume['project_generation_after']:,}，{resume['physical_receipts_after']:,} 份收据保持原样。材料 token 只计入一次 Reader 输入。",
        "",
        "| 阶段 | 实际请求 | 输入 token | 输出 token |",
        "| --- | ---: | ---: | ---: |",
    ]
    for k, v in sorted(funding["by_scope"].items()):
        text.append(f"| {k} | {v['physical']} | {v['input_tokens']:,} | {v['output_tokens']:,} |")
    text += [
        "",
        f"Q-RAG 的本地官方 MuSiQue 参考运行有 {qr['upstream']['updates']:,} 次优化更新与 {qr['upstream']['transitions']:,} 个 transition，使用支持事实完成反馈。历史 MiLAi QR 的 6,000 次反馈点有 {qr['previous_milai']['updates']} 次更新与 {qr['previous_milai']['transitions']:,} 个有质量标签的 transition，优化原生 Reader 终局和未来成本。R3 在同一可见文本与 Host 动作合同下实现了 Q-RAG-support adapted，并完成 {qr['updates']} 次优化、{qr['transitions']} 个真实 transition 的实现核验。该核验没有自然任务比较结果。 "
        + link("适配核验与两套运行证据", base / "qr-support-verification/result.json")
        + " · [Q-RAG 原论文](https://proceedings.iclr.cc/paper_files/paper/2026/file/372dee09e0c3c17df69d990b4735adac-Paper-Conference.pdf)",
        "",
        f"协议固定于 R2 基点 `cf723bb7`。新增实验数据、清单、账本及小模型位于 `{base}`。训练沿用本地三来源发行库和 GTE 权重，SHA 校验已禁用。GPU 0/1 承载冻结 Reader，GPU 2/3 用于控制器。阶段 A 的冷暖时延是三个重放样本的测量，历史预热与分批采集的全程 GPU 驻留缺少连续采样。",
        "",
        link("各物理请求与 wire", out / "receipts")
        + " · "
        + link("按调用记录的资源", base / "runtime-events")
        + " · "
        + link("当前确认组库存", root / "r2/confirmation-capacity-check.json"),
        "",
        "## 复现",
        "",
        "从本分支的 MiLAi-Lab 目录运行。现有产物使用同一根目录恢复，训练与重放的阶段命令如下。",
        "",
        "```bash",
        "export PYTHONPATH=src:tools HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false",
        "export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=3 MKL_NUM_THREADS=3 CUDA_VISIBLE_DEVICES=2",
        "runner=/data/milai-experiments/20261116-small-memory-control/verification-env-v1/bin/python",
        "for stage in audit warm-labels warm-fit course qr-support pilot verify-resume replay report; do",
        '    "$runner" tools/run_memory_control_v13_r3.py "$stage" || exit 1',
        "done",
        "```",
        "",
    ]
    return "\n".join(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/cra/milai-experiments/v13-qrag"))
    parser.add_argument(
        "--output", type=Path, default=Path("docs/MILAI_MEMORY_CONTROL_V13_R3_RESULTS.md")
    )
    args = parser.parse_args()
    args.output.write_text(render(args.root), encoding="utf-8")


if __name__ == "__main__":
    main()
