"""Audit a frozen capacity grid using DEV outcomes and registered fresh group sizes only."""

from __future__ import annotations

import argparse
from pathlib import Path
from statistics import fmean

from milai_lab.datasets.memory_control_report import read_json, write_json
from milai_lab.runners.memory_control_confirmation import plan_confirmation_power


def audit(registration):
    frozen = read_json(registration / "registration.json")
    final = frozen["final"]
    runs = {k: [Path(p) for p in v["dev_runs"]] for k, v in frozen["families"].items()}
    output = []
    for entry in frozen["capacity_power_grid"]:
        capacity = entry["capacity"]
        projections = {}
        for comparison, peer in frozen["peers"].items():
            use_cost = comparison == "practical" and frozen["dev_total_cost_available"]
            original = entry["projections"][comparison]
            alternatives = {}
            for strategy in ("nearest_size", "within_source"):
                p = plan_confirmation_power(
                    capacity,
                    runs[final],
                    runs[peer],
                    draws=frozen["simulated_draws"],
                    repeats=frozen["power_repeats"],
                    analysis_seed=frozen["analysis_seed"],
                    primary_comparisons=2,
                    holm_plan=True,
                    cost_field=frozen["cost_field"] if use_cost else "reader_input_tokens",
                    minimum_quality_effect=frozen["quality_mde_points"],
                    mask_unknown_quality=True,
                    savings_null=frozen["required_total_savings"] if use_cost else 0.0,
                    total_workload_cost=use_cost,
                    tune_subset=Path(frozen["tune_subset"]) if frozen.get("tune_subset") else None,
                    donor_strategy=strategy,
                )
                support = p["donor_transport"]
                conditional = p["quality_power_at_minimum_effect"]
                alternatives[strategy] = dict(
                    conditional_power_at_quality_mde=conditional,
                    between_group_supported_power_at_quality_mde=conditional
                    if not support["single_donor_sources"]
                    else None,
                    conditional_joint_engineering_power=p["scenarios"][0]["joint_pass_probability"]
                    if use_cost
                    else None,
                    support=support,
                    expected_macro_residual_before_target_centering=fmean(
                        v["expected_residual_using_raw_dev_center_points"]
                        for v in support["by_source"].values()
                    ),
                    expected_macro_residual_after_target_centering=fmean(
                        v["expected_centered_quality_residual_points"]
                        for v in support["by_source"].values()
                    ),
                )
            projections[comparison] = dict(frozen_projection=original, sensitivity=alternatives)
        output.append(
            dict(
                tasks=capacity["actual_tasks"],
                groups={s: len(g) for s, g in capacity["selected_groups"].items()},
                projections=projections,
            )
        )
    return dict(
        original_registration=str(registration.resolve()),
        quality_mde_points=frozen["quality_mde_points"],
        draws=frozen["simulated_draws"],
        bootstrap_repeats=frozen["power_repeats"],
        seed=frozen["analysis_seed"],
        frozen_reader_cap=frozen["max_reader_calls"],
        frozen_first_calls=frozen["reserved_first_calls"],
        dev_total_cost_available=frozen["dev_total_cost_available"],
        grid=output,
        data_roles="Only the frozen development runs and the planned group sizes enter this audit.",
        interpretation="Nearest-size donors represent the nearest observed group size. "
        "Within-source sampling assumes that group mean residuals transport across group sizes. "
        "An out-of-range target size relies on extrapolation in both scenarios.",
        fresh_labels_read=0,
        new_reader_requests=0,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registration", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    write_json(args.output, audit(args.registration))
