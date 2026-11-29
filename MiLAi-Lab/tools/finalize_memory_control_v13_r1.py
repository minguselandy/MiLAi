"""Calibrate, repeat and test transfers for the development-selected R1 policy interval."""

from __future__ import annotations

import argparse
import fcntl
from pathlib import Path

from calibrate_memory_control_v13_baselines import calibration_winner, checkpoint_grid, measured
from confirm_memory_control_v13 import select_peer, validate_dev_family
from repeat_memory_control_v13_finalists import aligned_readout, evidence_fit, whole_group_roster
from run_memory_control_v13_rounds import OBJECTIVES, dispatch_development, json_file, publish
from settle_memory_control_v13_round import invoke


def curve_point(root, method, feedback):
    name = method if feedback == 6000 else f"r1-a11-f11-{method}-{feedback}"
    point = json_file(root / "r1/curve-points" / (name + ".json"))
    if (
        point["method"] != method
        or point["usage"]["exposure"] != feedback
        or (point["acquisition_seed"], point["fit_seed"]) != (11, 11)
    ):
        raise ValueError("Curve point does not match the selected method, budget and seeds")
    return point


def checkpoint_rule(root, last):
    selection = json_file(root / f"r1/selection-a11-{last}.json")
    return dict(
        methods=selection["methods"],
        feedback_points=[n for n in (6000, 12000, 24000) if n <= last],
        roster=str(root / "rosters/tune-2048.json"),
        quality_window_points=1.0,
        rule="Keep deployments within one native macro point of the highest lower-bound "
        "quality on full pre-calibration TUNE. Minimize measured Reader input on complete "
        "task coverage, then maximize quality, then prefer the earlier training budget. "
        "Use that same budget for all selected methods before equal-opportunity calibration.",
        additional_reader_calls=0,
    )


def rank_training_points(rows, margin):
    cutoff = max(r["quality_lower_points"] for r in rows) - margin
    eligible = [r for r in rows if r["quality_lower_points"] >= cutoff]
    # Compare token counts only when every eligible deployment has complete metering.
    complete = all(r["reader_input_tokens"] is not None for r in eligible)
    return min(
        eligible,
        key=lambda r: (
            r["reader_input_tokens"] if complete else 0,
            -r["quality_lower_points"],
            r["feedback"],
            r["method"],
        ),
    )


def choose_training_point(root, rule):
    from evaluate_memory_control_v13_r1 import (
        join_policy_tune,
        outside_screening_roster,
        policy_tune_block,
    )
    from report_memory_control_v13_deployment import packet_measurements

    base = root / "r1"
    tune = json_file(Path(rule["roster"]))
    screen = json_file(root / "rosters/curve-2048.json")
    extra = outside_screening_roster(tune, screen)
    ids = {t["task_id"] for t in tune["tasks"]}
    reader, rows = None, []
    contracts = {}
    for feedback in rule["feedback_points"]:
        if feedback == 6000:
            full = json_file(base / "tune605-results.json")["deployments"]
        else:
            suite = base / f"policy-a11-f11-{feedback}"
            primary = json_file(suite / "results.json")["deployments"]
            extension = json_file(suite / "tune-extension/results.json")
        for method in rule["methods"]:
            arm = curve_point(root, method, feedback)["deployment"]["arm"]
            contract = {k: v for k, v in arm.items() if k != "checkpoint"}
            if contracts.setdefault(method, contract) != contract:
                raise ValueError("Training stages changed the pre-calibration deployment")
            if feedback == 6000:
                dep = full[method]
                paths = [dep["path"]]
                reader, packets = policy_tune_block(Path(paths[0]), tune, arm, reader)
            else:
                dep = extension["pooled_native"][method]
                paths = [primary[method]["path"], extension["outside_deployments"][method]["path"]]
                reader, before = policy_tune_block(Path(paths[0]), screen, arm, reader)
                _, after = policy_tune_block(Path(paths[1]), extra, arm, reader)
                packets = join_policy_tune(before, after, ids)
            measured = packet_measurements(arm, tune, packets, None)
            if measured["macro_range_points"] != dep["macro_range_points"]:
                raise ValueError("Native task scores differ from the completed TUNE report")
            tokens = measured["resources"].get("reader_input_tokens", {})
            rows.append(
                dict(
                    method=method,
                    feedback=feedback,
                    paths=paths,
                    quality_lower_points=measured["macro_range_points"][0],
                    reader_input_tokens=tokens.get("total")
                    if tokens.get("n") == len(ids)
                    else None,
                )
            )
    winner = rank_training_points(rows, rule["quality_window_points"])
    return dict(
        feedback=winner["feedback"],
        leading_deployment=winner["method"],
        methods=rule["methods"],
        measurements=rows,
        rule=rule,
    )


def final_selection(args, scope):
    root = args.root
    if args.point == 6000:
        policy = json_file(root / "r1/dev150-results.json")
        methods = json_file(root / "r1/selection-a11-12000.json")["methods"]
    else:
        policy = json_file(root / f"r1/policy-a11-f11-{args.point}/results.json")
        methods = policy["selection"]["methods"]
    methods = getattr(args, "selected_methods", methods)
    arms = {}
    grids = {}
    for method in methods:
        point = curve_point(root, method, args.point)
        arm = policy["deployments"][method]["arm"]
        if point["deployment"]["arm"] != arm:
            raise ValueError("Final calibration needs the bound, evaluated policy point")
        common = {k: arm[k] for k in ("environment", "observation_protocol")}
        _, entries = checkpoint_grid(common, Path(arm["checkpoint"]))
        grids[method] = [name for name, _ in entries]
        arms.update(entries)
    cal = json_file(root / "rosters/calibration-2048.json")
    tune = json_file(root / "rosters/tune-2048.json")
    publish(
        scope / "calibration-rule.json",
        dict(
            checkpoint_feedback=args.point,
            methods=methods,
            per_family_lambda=[arms[n]["utility_lambda"] for n in grids[methods[0]]],
            rule=(
                "Within one macro point of the family maximum, minimize mean source p50 latency. "
                "Then maximize quality and break exact ties by name."
            ),
            max_new_calibration_requests=len(arms) * len(cal["tasks"]),
        ),
    )
    paths = dispatch_development(scope / "calibration", cal, arms, 11)
    scores = {name: measured(path) for name, path in paths.items()}
    winners = {
        method: calibration_winner({name: scores[name] for name in names})
        for method, names in grids.items()
    }
    publish(scope / "calibrated-readouts.json", dict(chosen=winners, measurements=scores))
    chosen_arms = {name: arms[name] for name in winners.values()}
    # A single learned finalist still has a practical comparator on its TUNE schedule.
    fixed_paths = {}
    for label, key in (("B1", "rule"), ("Frozen-GTE", "gte-batch8")):
        selected = json_file(root / "baselines" / f"{key}-selection.json")["selected"]
        fixed_paths[label] = root / "baselines/tune" / selected
    if len(chosen_arms) == 1:
        fixed = json_file(fixed_paths["B1"] / "protocol.json")["arm"]
        chosen_arms[fixed["name"]] = fixed
    first = dispatch_development(scope / "tune", tune, chosen_arms, 11)
    families = {
        m: validate_dev_family([first[name]], tune_subset=tune) for m, name in winners.items()
    }
    for label, path in fixed_paths.items():
        fixed_name = json_file(path / "protocol.json")["arm"]["name"]
        families[label] = validate_dev_family([first.get(fixed_name, path)], tune_subset=tune)
    final = min(methods, key=lambda m: (-families[m]["selection_score"], m != "DQ", m))
    same = select_peer(families, [m for m in ["Frozen-GTE", *methods] if m != final], final, True)
    practical = select_peer(families, ["B1", "Frozen-GTE"], final, False)
    result = dict(
        final=final,
        same_backbone=same,
        practical=practical,
        point=args.point,
        families=families,
        rationale=(
            "Rank on full TUNE seed-11 or fixed lower-bound native macro. Select the "
            "strongest peer in each pool. Repeats inherit the chosen deployment penalty."
        ),
        evaluated_policy_methods=methods,
        fresh_reader_requests=0,
    )
    publish(scope / "frozen-candidates.json", result)


def repeat_selected(args, scope):
    selection = json_file(scope / "frozen-candidates.json")
    chosen = list(dict.fromkeys(selection[k] for k in ("final", "same_backbone", "practical")))
    learned = [method for method in chosen if method in OBJECTIVES]
    families = {m: list(selection["families"][m]["dev_runs"]) for m in chosen}
    root = args.root
    tune_path = root / "rosters/tune-2048.json"
    roster = whole_group_roster(json_file(tune_path), args.repeat_task_cap, 20261128, tune_path)
    roster_path = scope / "fit-repeat-population.json"
    publish(roster_path, roster)
    publish(
        scope / "fit-repeat-allocation.json",
        dict(
            methods=learned,
            fit_seeds=[29, 47],
            calibration="Reuse the seed-11-selected penalty",
            additional_training_reader_cap=0,
            additional_deployment_cap=len(learned) * 2 * len(roster["tasks"]),
            native_groups=len({(t["dataset"], t["native_group"]) for t in roster["tasks"]}),
        ),
    )
    deploy = {}
    for seed in (29, 47):
        parent = evidence_fit(root, root / "staging/gte/s1/checkpoint", seed)
        common = [
            "--root",
            root,
            "--weights",
            root / "weights/round-models",
            "--s1",
            parent,
            "--curve",
            root / "rosters/curve-2048.json",
            "--dataset",
            args.data,
            "--acquisition-seed",
            11,
            "--fit-seed",
            seed,
            "--frozen-data",
            "--refit-only",
        ]
        flags = [arg for method in learned for arg in ("--refit-method", method)]
        invoke("run_memory_control_v13_rounds.py", *common, *flags, "--until", 6000)
        for point in (12000, 24000):
            if point > args.point:
                break
            invoke(
                "run_memory_control_v13_rounds.py",
                *common,
                *flags,
                "--until",
                point,
                "--policy-selection",
                root / f"r1/selection-a11-{point}.json",
            )
        for method in learned:
            prefix = "" if args.point == 6000 else "r1-"
            checkpoint = (
                root / f"weights/round-models/{prefix}a11-f{seed}-{method}-{args.point}/checkpoint"
            )
            arm = selection["families"][method]["arms"][0]
            name = f"{method}-f{seed}-at-{args.point}"
            deploy[name] = dict(arm, name=name, seed=seed, checkpoint=str(checkpoint))
    paths = dispatch_development(scope / "repeats", roster, deploy, 11)
    for method in learned:
        families[method].extend(
            str(paths[f"{method}-f{seed}-at-{args.point}"]) for seed in (29, 47)
        )
    for method, paths in families.items():
        validate_dev_family(
            [Path(p) for p in paths], final=method == selection["final"], tune_subset=roster
        )
    spec = dict(
        families=families,
        final=selection["final"],
        same_backbone=[selection["same_backbone"]],
        practical=[selection["practical"]],
        tune_subset=str(roster_path),
        development_selection=str(scope / "frozen-candidates.json"),
    )
    publish(scope / "selection.json", spec)


def transfers(args, scope):
    from milai_lab.datasets.memory_control_report import write_json
    from milai_lab.scorers.memory_control_episode_metrics import (
        cold_level_coverage,
        input_result,
        paired_budget_response_metrics,
        paired_level_response_metrics,
        select_dev_records,
    )
    from report_memory_control_v13_deployment import paired_dev_contrast, summarize_run

    selection = json_file(scope / "frozen-candidates.json")
    final, practical = selection["final"], selection["practical"]
    methods = (final, practical)
    curve = json_file(args.root / "rosters/curve-2048.json")
    out = scope / "transfer"
    anchors, arms = {}, {}
    for method in methods:
        family = selection["families"][method]
        path = Path(family["selection_basis"]["run"])
        anchors[method] = select_dev_records(*input_result(path), curve)
        arms[method] = anchors[method][0]["arm"]
        if arms[method] != family["arms"][0]:
            raise ValueError("Transfer anchor differs from frozen full-TUNE deployment")
    levels = ("R2", "R3_only", "lowest_available", "highest_available")
    publish(
        out / "design.json",
        dict(
            source_actors=arms,
            reference_budget=2048,
            held_budgets=[1024, 512],
            fixed_levels=levels,
            reference="Reuse seed-11/fixed full TUNE packets projected to natural DEV150",
            additional_reader_cap=len(curve["tasks"]) * (len(levels) + 2 * len(methods)),
            additional_training_calls=0,
        ),
    )
    budget_results = {}
    for budget in (1024, 512):
        roster = json_file(args.root / f"rosters/curve-{budget}.json")
        paths = dispatch_development(
            out / f"budget-{budget}", roster, {arm["name"]: arm for arm in arms.values()}, 11
        )
        measured, changes = {}, {}
        for method in methods:
            path = paths[arms[method]["name"]]
            proto, records = select_dev_records(*input_result(path), roster)
            original, reference = anchors[method]
            changes[method] = paired_budget_response_metrics(
                original, proto, reference, records, repeats=5000, seed=20261125
            )
            measured[method] = summarize_run(path)
        budget_results[str(budget)] = dict(
            deployments=measured,
            changes_from_2048=changes,
            final_minus_practical=paired_dev_contrast(measured[final], measured[practical], 5000),
        )
    policies = {level: dict(arms[final], name=level, precision=level) for level in levels}
    paths = dispatch_development(out / "legal-levels", curve, policies, 11)
    original, reference = anchors[final]
    readouts, packets, deployments = {}, {}, {}
    for level, path in paths.items():
        proto, current = select_dev_records(*input_result(path), curve)
        if proto["arm"] != policies[level]:
            raise ValueError("Level readout changed the deployed model or legal menu")
        # Normalize the reporting name after checking the exact bound arm.
        canonical = dict(proto, arm=dict(proto["arm"], name=original["arm"]["name"]))
        readouts[level] = paired_level_response_metrics(
            original, canonical, reference, current, repeats=5000, seed=20261125
        )
        packets[level] = current
        deployments[level] = summarize_run(path)
    direct = {}
    for low, high in (("R2", "R3_only"), ("lowest_available", "highest_available")):
        coverage = cold_level_coverage(curve, packets[low], high, packets[high])
        direct[high + "_minus_" + low] = dict(
            measured_pair=paired_dev_contrast(deployments[high], deployments[low], 5000),
            legal_first_step_and_path_counts=coverage["tasks_by_source"],
        )
    write_json(
        out / "results.json",
        dict(
            budgets=budget_results,
            levels_against_learned=readouts,
            level_deployments=deployments,
            paired_fixed_levels=direct,
            reference_time_scope="2048 learned/fixed anchor uses its original TUNE window",
        ),
    )


def aligned(args, scope):
    root = args.root
    if args.action == "aligned-point":
        suite = root / f"r1/policy-a11-f11-{args.point}"
        study = json_file(suite / "results.json")
        arms = {
            method: study["deployments"][method]["arm"] for method in study["selection"]["methods"]
        }
        scope = suite
    else:
        selection = json_file(scope / "frozen-candidates.json")
        arms = {
            m: selection["families"][m]["arms"][0]
            for m in (selection["final"], selection["same_backbone"])
            if m in OBJECTIVES
        }
    summaries = {}
    for method, arm in arms.items():
        point = curve_point(root, method, args.point)
        last_round = Path(point["acquisition_paths"][-1])
        capture = root / "r1/aligned-evidence" / last_round.name
        aligned_readout(root, scope, method, 11, arm, last_round, args.data, capture_dir=capture)
        result = json_file(scope / f"evidence-{method}-f11.json")
        # The labels of each method are conditional on its own generating policy.
        rows = result["pair_sampling_signal"]["rows"]
        costs = json_file(capture / "capture.json")
        summaries[method] = dict(
            capture=str(capture),
            training_target=result["fit_target"],
            measured_continuation=result["measured_continuation"],
            continuation_utility_lambda=json_file(last_round / "round.json")["utility_lambda"],
            utility_lambda=result["utility_lambda"],
            value_scope="Quality and cost measured using the frozen target continuation. "
            "The reported net advantage uses the evaluated deployment penalty.",
            observed_states=len(rows),
            overreads=sum(r["native_net_gap"] < 0 and r["prefers_read"] for r in rows),
            false_stops=sum(r["native_net_gap"] > 0 and not r["prefers_read"] for r in rows),
            profitable_handoffs=sum(r["native_net_gap"] < 0 for r in rows),
            profitable_reads=sum(r["native_net_gap"] > 0 for r in rows),
            regret_mean=sum(r["finite_pair_regret"] for r in rows) / len(rows) if rows else None,
            signed_all=result["pair_sampling_signal"]["all_before_signed_error"],
            source_overread=result["overread_utility_error"],
            costs=costs,
        )
    publish(scope / "aligned-stopping-results.json", summaries)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "register-points",
            "choose-point",
            "select",
            "repeat",
            "transfer",
            "aligned",
            "aligned-point",
        ),
    )
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--point", choices=("6000", "12000", "24000", "auto"), required=True)
    parser.add_argument(
        "--data", type=Path, default=Path("/cra/milai-datasets/memory_control_v1_2")
    )
    parser.add_argument(
        "--repeat-task-cap",
        type=int,
        default=605,
        help="Maximum whole-group TUNE tasks per newly fitted repeat",
    )
    args = parser.parse_args()
    args.root = args.root.resolve()
    if args.repeat_task_cap < 1:
        parser.error("Use a positive fit-repeat task allowance")
    if args.action in {"register-points", "choose-point"}:
        if args.point not in {"12000", "24000"}:
            parser.error("Specify the last measured policy budget for stage selection")
        selection_dir = args.root / "r1" / f"training-point-through-{args.point}"
        rule = checkpoint_rule(args.root, int(args.point))
        if args.action == "register-points":
            publish(selection_dir / "rule.json", rule)
        else:
            if json_file(selection_dir / "rule.json") != rule:
                raise ValueError("The registered development choice changed")
            publish(selection_dir / "selection.json", choose_training_point(args.root, rule))
        raise SystemExit(0)
    if args.point == "auto":
        if args.action == "aligned-point":
            parser.error("Use an explicit policy interval for its training-target diagnostic")
        choice = json_file(args.root / "r1/training-point-through-24000/selection.json")
        args.point = choice["feedback"]
        args.selected_methods = choice["methods"]
    else:
        args.point = int(args.point)
    if args.action == "aligned-point" and args.point == 6000:
        parser.error("The 6k fixed-pool diagnostics use the shared development capture")
    scope = (
        args.root
        / "r1"
        / (
            f"policy-a11-f11-{args.point}"
            if args.action == "aligned-point"
            else f"final-{args.point}"
        )
    )
    scope.mkdir(parents=True, exist_ok=True)
    with (scope / ".owner.lock").open("a") as owner:
        fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        {
            "select": final_selection,
            "repeat": repeat_selected,
            "transfer": transfers,
            "aligned": aligned,
            "aligned-point": aligned,
        }[args.action](args, scope)
