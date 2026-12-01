"""Measure a frozen controller's inference batch size on a contemporaneous DEV cohort."""

from __future__ import annotations

import argparse
from pathlib import Path

from confirm_memory_control_v13 import cost_data, measured_savings
from milai_lab.datasets.memory_control_report import write_json
from milai_lab.scorers.memory_control_episode_metrics import input_result
from report_memory_control_v13_deployment import paired_dev_contrast, summarize_run
from report_memory_control_v13_project_cost import aggregate
from run_memory_control_v13_rounds import dispatch_development, json_file


def compare_wires(original_path, variant_path):
    _, original = input_result(original_path)
    _, variant = input_result(variant_path)
    if set(original) != set(variant):
        raise ValueError("The batch comparison requires identical tasks")
    comparable = [
        tid
        for tid in original
        if isinstance(original[tid].get("reader_wire"), dict)
        and isinstance(variant[tid].get("reader_wire"), dict)
    ]
    return {
        "registered_tasks": len(original),
        "observed_wires": len(comparable),
        "identical_wires": sum(
            original[i]["reader_wire"] == variant[i]["reader_wire"] for i in comparable
        ),
        "identical_action_prefixes": sum(
            original[i]["actual_cold_prefix"] == variant[i]["actual_cold_prefix"] for i in original
        ),
    }


def run(root, design_path, device):
    design = json_file(design_path)
    roster = json_file(Path(design["population"]))
    stage = design_path.parent
    arms = design["arms"]
    if (
        roster.get("v13_role") != "curve"
        or roster["role"] != "dev"
        or roster["material_budget"] != design["material_budget"]
        or len(arms) * len(roster["tasks"]) != design["max_reader_calls"]
    ):
        raise ValueError("Use the separately registered, capped development study")
    original, variant = arms["PQ-A-original"], arms["PQ-A-batched"]
    changed = {k for k in original.keys() | variant.keys() if original.get(k) != variant.get(k)}
    if changed != {"name", "encoder_batch_tokens"}:
        raise ValueError("Batching deployments differ outside the named inference option")
    paths = dispatch_development(
        stage / "natural", roster, arms, design["dispatch_seed"], device=device
    )
    runs = {k: summarize_run(Path(v)) for k, v in paths.items()}
    contrasts = {}
    for candidate, baseline in (
        ("PQ-A-batched", "PQ-A-original"),
        ("PQ-A-batched", "B1"),
        ("PQ-A-original", "B1"),
    ):
        item = paired_dev_contrast(runs[candidate], runs[baseline], roster["bootstrap_repeats"])
        pair = [Path(paths[candidate]), Path(paths[baseline])]
        complete = cost_data(pair, design["cost_field"])
        item["measured_common_cost_savings"] = (
            measured_savings(
                roster, [complete[0][1]], [complete[1][1]], roster["bootstrap_repeats"], 20261125
            )
            if complete is not None
            else None
        )
        contrasts[f"{candidate} versus {baseline}"] = item
    result = {
        "design": str(design_path),
        "deployments": runs,
        "comparisons": contrasts,
        "batch_agreement": compare_wires(Path(paths["PQ-A-original"]), Path(paths["PQ-A-batched"])),
        "dispatch": json_file(stage / "natural/dev/dispatch-summary.json"),
    }
    write_json(stage / "results.json", result)
    accounting = aggregate(root)
    write_json(stage / "project-reader-costs.json", accounting)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--design", type=Path, required=True)
    p.add_argument("--device", default="cuda")
    args = p.parse_args()
    run(args.root, args.design, args.device)
