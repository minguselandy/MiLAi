"""Render measured final metrics into the study's registered UTF-8 Markdown template."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from string import Template


def read(path):
    return json.loads(path.read_text())


def value(number, digits=2):
    return "NA" if number is None else f"{number:.{digits}f}"


def interval(bounds, digits=2):
    if bounds is None or None in bounds:
        return "NA"
    return f"[{bounds[0]:+.{digits}f}, {bounds[1]:+.{digits}f}]"


def quality(model):
    low, high = model["macro_range_points"]
    return value(low) if low == high else f"[{low:.2f}, {high:.2f}]"


def table_row(*cells):
    return "| " + " | ".join(map(str, cells)) + " |"


def render(root, template):
    out = root / "r2"
    fees = read(out / "final-accounting.json")
    models = read(out / "retained-models.json")["fits"]
    freeze = read(out / "development-freeze.json")
    left, right = freeze["final"], freeze["peers"]["same_backbone"]
    full = freeze["development_contrasts"][right]
    outside = freeze["development_outside_primary_groups"][right]

    fit_rows = []
    for seed in freeze["fit_seeds"]:
        directory = out / f"natural/tune-f{seed}/tune"
        results = read(directory / "results.json")
        budget = read(directory / "budget-audit.json")["source_macro_mean_input"]
        a, b = (results["deployments"][k] for k in (left, right))
        c = results["contrasts"][f"{left} vs {right}"]
        group = read(directory / "outside-dev150.json")["paired_candidate_minus_control"][right]
        fit_rows.append(
            table_row(
                seed,
                f"{a['arm']['utility_lambda']} / {b['arm']['utility_lambda']}",
                f"{quality(a)} / {quality(b)}",
                f"{value(budget[left], 1)} / {value(budget[right], 1)}",
                f"{c['quality_delta_points']:+.2f} {interval(c['quality_interval_95'])}",
                f"{group['quality_delta_points']:+.2f}",
            )
        )

    directory = out / "natural/controls-f11/curve"
    controls = read(directory / "results.json")
    controlled_inputs = read(directory / "budget-audit.json")["source_macro_mean_input"]
    control_rows = []
    for name, model in controls["deployments"].items():
        c = controls["contrasts"].get(f"{left} vs {name}")
        effect = "reference"
        if c is not None:
            bounds = c.get("quality_interval_95")
            ci = [-bounds[1], -bounds[0]] if bounds is not None else None
            delta = c.get("quality_delta_points")
            estimate = f"{-delta:+.2f}" if delta is not None else "NA"
            effect = f"{estimate} {interval(ci)}"
        control_rows.append(
            table_row(
                name,
                model["arm"]["utility_lambda"],
                quality(model),
                effect,
                value(controlled_inputs[name], 1),
                value(model["resources"]["episode_live_readout_ms"]["p50"], 0),
            )
        )

    repeat = read(out / "calibration/primary-resource-replay/workload.json")
    frozen_paths = sum(a["changed_task_traces"] for a in repeat["arms"].values())
    forward_ms = sum(
        a["recorded_controller_work"].get("forward_gpu_ms", 0) for a in repeat["arms"].values()
    )
    counts = fees["totals"]
    ci = full.get("quality_interval_95")
    joint = full.get("seed_and_group_sensitivity", {}).get("quality_interval_95")
    sensitivity = freeze["independent_supplement_sensitivity"]["contrasts"]["B1"]
    mechanism = read(out / "mechanism-three-seed.json")["metrics"]
    ablation_paths = controls["paired_behaviour"]

    def differences(method, key):
        return sum(v[key] for v in ablation_paths[f"{left} vs {left}-{method}"].values())

    natural_repeat = read(directory / "candidate-repeat.json")
    snapshots = [d for fit in models.values() for d in fit["snapshots"].values()]
    fields = dict(
        stored_gb=value(sum(s["payload_bytes"] for s in snapshots) / 1e9),
        logical_gb=value(sum(s.get("logical_bytes", s["payload_bytes"]) for s in snapshots) / 1e9),
        archived_snapshots=sum(s["format"] != "native" for s in snapshots),
        noset_changed=differences("NoSet", "deliveries_changed"),
        highest_changed=differences("highest", "deliveries_changed"),
        exact_repeat_wires=natural_repeat["same_wire_matches"],
        repeat_quality_difference=value(
            natural_repeat.get("reader_variation", {}).get("quality_delta_points")
        ),
        cross_effect=f"{mechanism['cross_mae']['macro']:+.5f}",
        cross_joint=interval(mechanism["cross_mae"]["fit_and_native_group_95"], 5),
        regret_effect=f"{mechanism['regret']['macro']:+.5f}",
        regret_joint=interval(mechanism["regret"]["fit_and_native_group_95"], 5),
        fits=len(models),
        snapshots=sum(len(v["snapshots"]) for v in models.values()),
        fit_rows="\n".join(fit_rows),
        control_rows="\n".join(control_rows),
        pooled_effect=f"{full['quality_delta_points']:+.2f}",
        pooled_interval=interval(ci),
        joint_interval=interval(joint),
        outside_effect=f"{outside['quality_delta_points']:+.2f}",
        outside_interval=interval(outside.get("quality_interval_95")),
        outside_joint=interval(
            outside.get("seed_and_group_sensitivity", {}).get("quality_interval_95")
        ),
        b1_sensitivity=f"{sensitivity['quality_delta_points']:+.2f}",
        b1_interval=interval(sensitivity.get("quality_interval_95")),
        b1_joint=interval(
            sensitivity.get("seed_and_group_sensitivity", {}).get("quality_interval_95")
        ),
        p1=f"{fees['p1']:,}",
        p2=f"{fees['p2']:,}",
        p3=f"{fees['p3']:,}",
        default_cycle=f"{fees['p1'] + fees['p2'] + fees['p3']:,}",
        transfer=fees["retrieval_transfer"],
        r2_total=f"{fees['known_physical_requests']:,}",
        historic=f"{fees['inherited_project_total']:,}",
        project_total=f"{fees['project_totals']['settled_new_requests']:,}",
        project_ids=f"{fees['cumulative_distinct_responses']:,}",
        r2_ids=f"{fees['r2_distinct_responses']:,}",
        unknown=fees["unknown_reservations"],
        in_tokens=f"{counts.get('provider_reader_input_tokens', 0):,}",
        out_tokens=f"{counts.get('provider_reader_output_tokens', 0):,}",
        input_records=f"{counts.get('provider_reader_input_tokens_records', 0):,}",
        output_records=f"{counts.get('provider_reader_output_tokens_records', 0):,}",
        cuda_hours=f"{sum(v['cuda_update_hours'] for v in models.values()):.2f}",
        gpu_hours=f"{sum(v['resident_gpu_hours'] for v in models.values()):.2f}",
        cal_changed=frozen_paths,
        cal_seconds=f"{forward_ms / 1000:.1f}",
    )
    return Template(template.read_text(encoding="utf-8")).substitute(fields)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--template", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    tmp = args.output.with_suffix(".part")
    tmp.write_text(render(args.root, args.template), encoding="utf-8")
    tmp.replace(args.output)
