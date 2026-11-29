"""Evaluate the fixed 6k arms in source-matched, balanced DEV windows, then report costs."""

from __future__ import annotations

import argparse
import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import fmean, median

from dispatch_memory_control_v13 import dispatch, order_contract, schedule
from milai_lab.datasets.memory_control_report import write_json
from milai_lab.scorers.memory_control_episode_metrics import (
    _primary_group_quality,
    input_result,
    paired_comparison,
    select_dev_records,
)
from report_memory_control_v13_curves import export_cost_table, point
from report_memory_control_v13_deployment import paired_dev_contrast, summarize_run
from report_memory_control_v13_project_cost import aggregate
from run_memory_control_v13_rounds import (
    MECHANISM_POOL,
    OBJECTIVES,
    collect,
    exposure,
    json_file,
    publish,
)


def register(args):
    root = args.root
    roster = json_file(root / "rosters" / f"{args.cohort}-2048.json")
    count, native_groups = (150, 54) if args.cohort == "curve" else (605, 222)
    groups = {(t["dataset"], t["native_group"]) for t in roster["tasks"]}
    if (
        roster["role"],
        roster["v13_role"],
        len(roster["tasks"]),
        len(groups),
        roster["material_budget"],
    ) != ("dev", args.cohort, count, native_groups, 2048):
        raise ValueError("Development roster differs from the registered task/group counts")
    recipe = json_file(
        Path(__file__).resolve().parents[1] / "configs/memory_control_v13/feedback.json"
    )
    common = dict(
        environment="qrag_milai_v13",
        observation_protocol=recipe["observation"],
        utility_lambda=recipe["utility_lambda"],
        seed=args.seed,
    )
    train = root / f"qr-{args.seed}"
    qr = root / "weights" / train.name / "checkpoint-6000"
    verified = json_file(train / "verified-6000.json")
    if (
        not verified["comparison_to_live_scores"]
        or not verified.get("complete_resume_binding")
        or json_file(qr / "training.json")["calls"] != 6000
        or not (train / "resume-6000.pt").is_file()
    ):
        raise ValueError("Expected the verified QR actor and complete 6k optimizer state")
    arms = {
        "QR": dict(common, name="QR", policy="qrag_milai", checkpoint=str(qr), feedback_calls=6000)
    }
    tag = f"a{args.seed}-f{args.seed}"
    warm_source = root / f"warm-{args.seed}"
    sources = {m: root / "collection" / f"a{args.seed}-{m}-6000" for m in ("PQ-U", "PQ-A")}
    common_pools = set()
    for method, sampler in (("PQ-U", "uniform"), ("PQ-A", "structured")):
        source = sources[method]
        if json_file(source / "progress.json").get("state") != "complete":
            raise ValueError(f"Open 6k collection at {source}")
        # Validate the immutable original collection contract before admitting an evaluator.
        parent = root / "weights/round-models" / f"{tag}-warm-paired/checkpoint"
        collect(
            argparse.Namespace(warm=warm_source, acquisition_seed=args.seed, recipe=recipe),
            source,
            4000,
            1,
            sampler,
            sampler=(parent if method == "PQ-A" else None),
            shared=(sources["PQ-U"] if method == "PQ-A" else None),
        )
        common_pools.add(Path(json_file(source / "mechanism-pool.json")["common_pool"]).resolve())
    if len(common_pools) != 1 or not next(iter(common_pools)).is_file():
        raise ValueError("The two mechanism arms do not share their declared TRAIN pool")
    matched = {}
    for method, objective in OBJECTIVES.items():
        fit = root / "weights/round-models" / f"{tag}-{method}-6000"
        run = json_file(fit / "run.json")
        contract = run["contract"]
        warm = fit.parent / f"{tag}-warm-{objective}" / "checkpoint"
        pool = root / "collection" / f"a{args.seed}-{MECHANISM_POOL[method]}-6000"
        if (
            run["status"] != "completed"
            or not run["reload_scores_equal"]
            or contract["probe"]
            or contract["supervision_mode"] != objective
            or Path(contract["parent"]).resolve() != warm.resolve()
            or contract["input"] != str([pool / "packs"])
            or exposure(pool) != 4000
            or contract["target"] != [1, "pi0-fixedcontext-4"]
        ):
            raise ValueError(f"Unmatched or incomplete 6k fit for {method}")
        if method in {"TIE-U", "NET-U"}:
            keys = (
                "input",
                "target",
                "pair_mask",
                "pair_stage_mass",
                "utility_lambda",
                "cost_scale",
                "pair_weight",
                "epochs",
                "effective_batch",
                "source_weights",
                "lr",
                "object_batch",
                "seed",
            )
            stages = []
            for outcome in (json_file(warm.parent / "run.json"), run):
                stages.append(
                    (
                        {key: outcome["contract"][key] for key in keys},
                        {
                            key: outcome[key]
                            for key in ("roots", "source_exposures", "optimizer_updates")
                        },
                    )
                )
            matched[method] = stages
        arms[method] = dict(
            common, name=method, policy="pretrained_checkpoint", checkpoint=str(fit / "checkpoint")
        )
    if matched["TIE-U"] != matched["NET-U"]:
        raise ValueError(
            "Matched objectives differ in feedback, coefficient mass or optimizer exposure"
        )
    for name, family in (("B1", "rule"), ("Frozen-GTE", "gte-batch8")):
        selected = json_file(root / "baselines" / f"{family}-selection.json")["selected"]
        arms[name] = dict(json_file(root / "baseline-arms" / f"{selected}.json"), name=name)
    if args.tune_methods:
        development = json_file(root / "r1/dev150-results.json")["deployments"]
        for method in args.tune_methods:
            if arms[method] != development[method]["arm"]:
                raise ValueError("Selected TUNE actor differs from its screening deployment")
        arms = {name: arms[name] for name in args.tune_methods}
    if args.scored_objects != recipe["environment"]["scored"]:
        for arm in arms.values():
            arm["deployment_scored_objects"] = args.scored_objects
    order = order_contract(list(arms.values()), args.window, args.seed)
    publish(
        args.registration / "population.json",
        dict(roster, arms=list(arms.values()), v13_dispatch=order),
    )
    publish(
        args.registration / "registration.json",
        dict(
            dispatch=order,
            run_directories={name: name for name in arms},
            max_reader_calls=len(arms) * len(roster["tasks"]),
            max_reader_calls_per_arm={name: len(roster["tasks"]) for name in arms},
            reader_seed=roster["seed"],
            source_roles="TRAIN outcome fits, exposed DEV selection, fresh reserved",
            primary_dev_comparisons=[
                "PQ-U minus DQ",
                "TIE-U minus PQ-U",
                "NET-U minus TIE-U",
                "PQ-A minus PQ-U",
                "each learned arm versus B1 and Frozen-GTE",
            ],
            resampling=dict(unit="source-stratified native group", draws=5000, seed=20261125),
            screening="Review per-source native quality, false stops, overreads and deployment "
            "costs; use TUNE605 for unresolved candidates. Retain DQ or uniform if "
            "extra supervision or sampling complexity has no natural-task support.",
        ),
    )
    publish(args.registration / "dispatch-schedule.json", schedule(order, len(roster["tasks"])))


def stage_costs(root, seed):
    """Keep shared fits and physical collections at their original paid stages."""
    tag = f"a{seed}-f{seed}"
    fits = {}
    names = [f"{tag}-warm-{objective}" for objective in sorted(set(OBJECTIVES.values()))]
    names.extend(f"{tag}-{method}-6000" for method in OBJECTIVES)
    for name in names:
        directory = root / "weights/round-models" / name
        fit = json_file(directory / "run.json")
        cfg = fit["contract"]
        windows = [json_file(p) for p in (directory / "fit-windows").glob("*.json")]
        metrics = root / "fits" / name
        curve = [
            json.loads(line) for line in (metrics / "curve.jsonl").read_text().splitlines() if line
        ]
        norms = [row["grad_norm"] for row in curve]
        fits[name] = dict(
            preclip_full_objective_gradient=dict(
                recorded_updates=len(norms),
                median=median(norms),
                maximum=max(norms),
                above_unit_clip=sum(x > 1 for x in norms),
            ),
            parent=cfg["parent"],
            source=cfg["input"],
            target=cfg["target"],
            objective=cfg["supervision_mode"],
            pair_mask=cfg.get("pair_mask", "quality_observed" if cfg["pair_weight"] else None),
            pair_weight=cfg["pair_weight"],
            stage_mass=cfg.get("pair_stage_mass"),
            updates=fit["optimizer_updates"],
            roots_exposed=fit["roots"],
            native_source_inventory=cfg["source_inventory"],
            seconds=fit["wall_seconds"],
            gpu_peak_bytes=fit["cuda_peak_bytes"],
            job_seconds=sum(w["wall_seconds"] for w in windows if "wall_seconds" in w),
        )
    warm_roots, warm_groups = set(), set()
    for path in (root / f"warm-{seed}/packs").glob("*.json.gz"):
        with gzip.open(path) as f:
            record = json.load(f)
        warm_roots.add(record["root_state_id"])
        warm_groups.add((record["source"], record["native_group_id"]))
    pools = {}
    for name in ("PQ-U", "PQ-A"):
        folder = root / "collection" / f"a{seed}-{name}-6000"
        usage = json_file(folder / "progress.json")
        computation = [json_file(p) for p in (folder / "compute").glob("*.json")]
        pricing = Counter()
        measured_roots, measured_groups = set(), set()
        for path in (folder / "packs").glob("*.json.gz"):
            with gzip.open(path) as f:
                row = json.load(f)
            measured_roots.add(row["root_state_id"])
            measured_groups.add((row["source"], row["native_group_id"]))
            pricing.update(row.get("dry_run_pricing", {}))
        pools[name] = dict(
            progress=usage,
            new_roots=len(measured_roots),
            new_pack_native_groups=len(measured_groups),
            cumulative_feedback_roots=len(warm_roots | measured_roots),
            cumulative_feedback_native_groups=len(warm_groups | measured_groups),
            observed_all_candidate_forward_gpu_ms=sum(
                c["controller_forward_gpu_ms"] for c in computation
            ),
            observed_all_candidate_input_tokens=sum(
                c["controller_input_tokens"] for c in computation
            ),
            pricing_of_completed_packs=dict(pricing),
            observed_invocation_seconds=sum(c["wall_seconds"] for c in computation),
            observed_preallocation_wait_seconds=sum(
                c["preallocation_phase_wait_seconds"] for c in computation
            ),
            controller_residence_hours=sum(
                c["controller_gpu_residency_hours"] for c in computation
            ),
        )
    s1 = Path(fits[f"{tag}-warm-direct"]["parent"]).parent
    return dict(
        physical_pools=pools,
        fits=fits,
        rule="Uniform 4k feedback is shared by DQ, PQ-U, TIE-U and NET-U. Count it once.",
        s1_prefix={
            k: v
            for k, v in json_file(s1 / "run.json").items()
            if k
            in {
                "optimizer_updates",
                "roots",
                "wall_seconds",
                "cuda_peak_bytes",
                "encoder_input_tokens",
                "source_exposures",
            }
        },
    )


def group_examples(runs, names):
    """Retain native-group quality drops on measured pairs, with their actual read counts."""
    if "B1" not in names:
        return {}
    from report_memory_control_v13_deployment import action_counts

    proto, baseline = input_result(runs / "B1")
    groups = defaultdict(list)
    for t in proto["population"]["tasks"]:
        if str(t["task_id"]) not in proto["population"].get("predeclared_unevaluable_tasks", {}):
            groups[t["dataset"], t["native_group"]].append(t["task_id"])
    examples = {}
    for name in sorted(set(names) - {"B1"}):
        _, observed = input_result(runs / name)
        by_source = defaultdict(list)
        for (source, group), ids in groups.items():
            left = [observed[tid] for tid in ids]
            right = [baseline[tid] for tid in ids]
            left_q, right_q = [
                _primary_group_quality(source, a, failure_zero=False) for a in (left, right)
            ]
            if left_q and right_q:
                delta = fmean(left_q) - fmean(right_q)
                by_source[source].append(
                    dict(
                        native_group=group,
                        task_ids=ids,
                        quality_delta=delta,
                        candidate_quality=fmean(left_q),
                        baseline_quality=fmean(right_q),
                        candidate_actions=[action_counts(a) for a in left],
                        baseline_actions=[action_counts(a) for a in right],
                    )
                )
        examples[name] = {
            s: dict(
                observed_groups=len(items),
                groups_with_lower_quality=sum(x["quality_delta"] < 0 for x in items),
                largest_observed_drop=min(
                    (x for x in items if x["quality_delta"] < 0),
                    key=lambda x: x["quality_delta"],
                    default=None,
                ),
            )
            for s, items in by_source.items()
        }
    return examples


def outside_screening_roster(full, dev):
    """Project full TUNE onto the intact native groups absent from DEV150."""
    metadata = {t["task_id"]: t for t in full["tasks"]}
    select_dev_records({"population": full}, metadata, dev)
    exposed = {(t["dataset"], t["native_group"]) for t in dev["tasks"]}
    tasks = [t for t in full["tasks"] if (t["dataset"], t["native_group"]) not in exposed]
    ids = {str(t["task_id"]) for t in tasks}
    return dict(
        full,
        tasks=tasks,
        target_tasks=len(tasks),
        task_counts=dict(Counter(t["dataset"] for t in tasks)),
        predeclared_unevaluable_tasks={
            k: v for k, v in full.get("predeclared_unevaluable_tasks", {}).items() if k in ids
        },
    )


def tune_group_sensitivity(root, methods):
    """Inspect candidate choices on whole TUNE groups outside the original DEV150 screen."""
    full = json_file(root / "rosters/tune-2048.json")
    dev = json_file(root / "rosters/curve-2048.json")
    outside = outside_screening_roster(full, dev)
    candidates = {m: Path(d["path"]) for m, d in methods.items()}
    baseline_name = json_file(root / "baselines/rule-selection.json")["selected"]
    ref = root / "baselines/tune" / baseline_name
    if json_file(ref / "run.json")["status"] != "COMPLETED":
        raise ValueError("Missing historical full-TUNE practical control")
    results = {}
    keys = (
        "quality_delta_points",
        "quality_interval_95",
        "reader_input_token_savings",
        "token_savings_interval_95",
        "source_strata",
        "independent_groups",
    )
    for label, roster in (("full", full), ("outside_dev150", outside)):
        comparisons = {}
        for i, (m, path) in enumerate(candidates.items()):
            other = {baseline_name: ref}
            if label == "outside_dev150":
                other.update({n: candidates[n] for n in list(candidates)[:i]})
            for n, baseline in other.items():
                raw = paired_comparison(
                    [path], baseline, dev_roster=roster, repeats=5000, seed=20261125
                )
                comparisons[m + "_minus_" + n] = {k: raw[k] for k in keys}
        results[label] = dict(
            tasks=len(roster["tasks"]),
            groups=len({(t["dataset"], t["native_group"]) for t in roster["tasks"]}),
            comparisons=comparisons,
        )
    return dict(
        results=results,
        practical_reference=str(ref),
        new_reader_requests=0,
        scope="Development only. Historical B1 and selected TUNE runs use different time windows.",
    )


def policy_tune_block(path, roster, arm, reader=None):
    if json_file(path / "run.json")["status"] != "COMPLETED":
        raise ValueError("A policy TUNE block needs a closed development run")
    protocol, packets = select_dev_records(*input_result(path), roster)
    if protocol["arm"] != arm or (reader is not None and reader != protocol["comparison"]):
        raise ValueError("Policy or Reader changed between TUNE blocks")
    return protocol["comparison"], packets


def join_policy_tune(first, second, full_ids):
    if first.keys() & second.keys() or (first.keys() | second.keys()) != full_ids:
        raise ValueError("Policy TUNE blocks must cover every task exactly once")
    return {**first, **second}


def extend_policy_tune(args):
    """Buy only the missing native TUNE groups for already evaluated policy checkpoints."""
    from milai_lab.scorers.memory_control_episode_metrics import _paired_metrics
    from report_memory_control_v13_deployment import (
        packet_measurements,
        paired_musique_sufficiency,
        source_read_usage,
    )
    from run_memory_control_v13_rounds import dispatch_development

    root = args.root
    suite = root / "r1" / f"policy-a{args.seed}-f{args.seed}-{args.extend_policy_point}"
    reviewed = json_file(suite / "results.json")
    methods = args.tune_methods or reviewed["selection"]["methods"]
    if not set(methods) <= reviewed["deployments"].keys():
        raise ValueError("TUNE extension requires previously evaluated deployments")
    full, screen = (
        json_file(root / "rosters" / f"{cohort}-2048.json") for cohort in ("tune", "curve")
    )
    outside = outside_screening_roster(full, screen)
    arms, first, reader = {}, {}, None
    for method in methods:
        dep = reviewed["deployments"][method]
        path = Path(dep["path"])
        arm = dep["arm"]
        reader, first[method] = policy_tune_block(path, screen, arm, reader)
        arms[arm["name"]] = arm
    folder = suite / "tune-extension"
    publish(
        folder / "design.json",
        dict(
            methods=methods,
            previous_feedback=args.extend_policy_point,
            credited_screen_tasks=len(screen["tasks"]),
            additional_tune_tasks=len(outside["tasks"]),
            additional_evaluation_cap=len(methods) * len(outside["tasks"]),
            additional_training_feedback=0,
            original_paths={m: reviewed["deployments"][m]["path"] for m in methods},
            purpose="Compare selected policies on all intact TUNE groups before a scale decision. "
            "The original DEV150 contributes one observation per task.",
        ),
    )
    paths = dispatch_development(folder, outside, arms, args.seed, device=args.device)
    pooled, joined, remaining = {}, {}, {}
    full_ids = {t["task_id"] for t in full["tasks"]}
    for method in methods:
        arm = reviewed["deployments"][method]["arm"]
        path = paths[arm["name"]]
        _, packets = policy_tune_block(path, outside, arm, reader)
        joined[method] = join_policy_tune(first[method], packets, full_ids)
        remaining[method] = summarize_run(path)
        vals = packet_measurements(arm, full, joined[method], None)
        pooled[method] = dict(
            native=vals["native"],
            macro_range_points=vals["macro_range_points"],
            action_counts=vals["action_counts"],
            reader_input=vals["resources"].get("reader_input_tokens"),
            reader_output=vals["resources"].get("reader_output_tokens"),
        )
    keys = (
        "quality_delta_points",
        "quality_interval_95",
        "reader_input_token_savings",
        "token_savings_interval_95",
        "source_strata",
        "independent_groups",
        "scored_request_equality_by_source",
        "shared_request_sensitivity",
    )

    def contrast(a, b, aa, ba):
        v = _paired_metrics(
            full, (a,), (b,), (aa.get("seed"),), (ba.get("seed"),), repeats=5000, seed=20261125
        )
        return {
            **{k: v[k] for k in keys},
            "musique_pair_gates": paired_musique_sufficiency(a, b, full),
        }

    comparisons, prior, previous_changes = {}, {}, {}
    six = json_file(root / "r1/tune605-results.json")["deployments"]
    previous_point = reviewed["selection"]["from_feedback"]
    previous_suite = suite.with_name(f"policy-a{args.seed}-f{args.seed}-{previous_point}")
    prior_tune = previous_suite / "tune-extension/results.json"
    previous_blocks = {}
    if previous_point > 6000 and prior_tune.is_file():
        earlier_screen = json_file(previous_suite / "results.json")["deployments"]
        previous_blocks = {
            m: (earlier_screen[m], dep)
            for m, dep in json_file(prior_tune)["outside_deployments"].items()
        }
    for i, m in enumerate(methods):
        arm = reviewed["deployments"][m]["arm"]
        for n in methods[:i]:
            comparisons[m + "_minus_" + n] = contrast(
                joined[m], joined[n], arm, reviewed["deployments"][n]["arm"]
            )
        if m in six:
            proto, observed = select_dev_records(*input_result(Path(six[m]["path"])), full)
            if proto["comparison"] != reader:
                raise ValueError("Reader changed between stages")
            prior[m] = contrast(joined[m], observed, arm, proto["arm"])
        if m in previous_blocks:
            screened, extra = previous_blocks[m]
            previous_arm = screened["arm"]
            if {k: v for k, v in previous_arm.items() if k != "checkpoint"} != {
                k: v for k, v in arm.items() if k != "checkpoint"
            }:
                raise ValueError("Policy stages changed the deployment contract")
            _, before = policy_tune_block(Path(screened["path"]), screen, previous_arm, reader)
            _, after = policy_tune_block(Path(extra["path"]), outside, previous_arm, reader)
            previous_changes[m] = contrast(
                joined[m], join_policy_tune(before, after, full_ids), arm, previous_arm
            )
    write_json(
        folder / "results.json",
        dict(
            pooled_native=pooled,
            source_read_usage={m: source_read_usage(packets) for m, packets in joined.items()},
            comparisons=comparisons,
            quality_and_tokens_since_6k=prior,
            **(
                {
                    "previous_policy_feedback": previous_point,
                    "quality_and_tokens_since_previous_policy_point": previous_changes,
                }
                if previous_changes
                else {}
            ),
            outside_deployments=remaining,
            paired_outside={
                a + "_minus_" + b: paired_dev_contrast(remaining[a], remaining[b], 5000)
                for i, a in enumerate(methods)
                for b in methods[:i]
            },
            source_weighting_of_reader_input_savings=(
                "Paired savings compare the equally weighted source means. "
                "Pooled Reader input totals retain the actual task counts."
            ),
            scope="Disjoint measured DEV groups. Times belong to the original windows.",
        ),
    )
    write_json(folder / "project-reader-costs.json", aggregate(root))


def readout(args):
    root = args.root
    rows = {}
    usage = {}
    for method in json_file(args.registration / "registration.json")["run_directories"]:
        out = args.runs / method
        rows[method] = summarize_run(out)
        if (
            args.cohort == "curve"
            and args.scored_objects == 8
            and method not in {"B1", "Frozen-GTE"}
        ):
            train = root / f"qr-{args.seed}" if method == "QR" else None
            fits, rollouts = [], []
            if not train:
                fit = Path(rows[method]["arm"]["checkpoint"]).parent
                warm = Path(json_file(fit / "run.json")["contract"]["parent"]).parent
                s1 = Path(json_file(warm / "run.json")["contract"]["parent"]).parent
                fits = [s1, warm, fit]
                rollouts = [
                    root / f"warm-{args.seed}",
                    root / "collection" / f"a{args.seed}-{MECHANISM_POOL[method]}-6000",
                ]
            dest = args.runs.parent / "curve-points" / (method + ".json")
            point(
                argparse.Namespace(
                    evaluation=out,
                    method=method,
                    calls=6000,
                    qr=train,
                    rollouts=rollouts,
                    fits=fits,
                    acquisition_seed=args.seed,
                    fit_seed=args.seed,
                    output=dest,
                )
            )
            usage[method] = json_file(dest)["usage"]
    if args.cohort == "tune":
        comparisons = [(a, b) for i, a in enumerate(rows) for b in list(rows)[:i]]
    else:
        comparisons = (
            ("PQ-U", "DQ"),
            ("TIE-U", "PQ-U"),
            ("NET-U", "TIE-U"),
            ("PQ-A", "PQ-U"),
            *((a, b) for a in ("QR", *OBJECTIVES) for b in ("B1", "Frozen-GTE")),
        )
    contrasts = {
        (a + "_minus_" + b): paired_dev_contrast(rows[a], rows[b], 5000) for a, b in comparisons
    }
    write_json(
        args.runs.parent
        / ("dev150-results.json" if args.cohort == "curve" else "tune605-results.json"),
        dict(
            deployments=rows,
            usage=usage,
            contrasts=contrasts,
            observed_native_group_examples_against_B1=group_examples(args.runs, rows),
            scored_objects=args.scored_objects,
            protocol="original_fixed_pool"
            if args.scored_objects == 8
            else "frozen_candidate_transfer",
        ),
    )
    if args.cohort == "tune" and args.scored_objects == 8:
        write_json(
            args.runs.parent / "tune605-group-sensitivity.json", tune_group_sensitivity(root, rows)
        )
    if args.scored_objects != 8:
        original_dir = root / "r1"
        reference = json_file(
            original_dir
            / ("dev150-results.json" if args.cohort == "curve" else "tune605-results.json")
        )["deployments"]
        roster = json_file(root / "rosters" / f"{args.cohort}-2048.json")
        moved = {}
        for method, outcome in rows.items():
            if outcome["arm"] != {
                **reference[method]["arm"],
                "deployment_scored_objects": args.scored_objects,
            }:
                raise ValueError("Candidate transfer changed the frozen actor or readout")
            delta = paired_comparison(
                [Path(outcome["path"])],
                Path(reference[method]["path"]),
                dev_roster=roster,
                repeats=5000,
                seed=20261125,
            )
            moved[method] = {
                k: delta[k]
                for k in (
                    "quality_delta_points",
                    "quality_interval_95",
                    "reader_input_token_savings",
                    "token_savings_interval_95",
                    "source_strata",
                )
            }
        write_json(
            args.runs.parent / f"{args.cohort}-versus-original-candidates.json",
            dict(
                scored_objects=args.scored_objects,
                baseline_scored_objects=8,
                method_contrasts=moved,
                training_reader_calls=0,
                scope="Frozen deployment transfer, different measured time windows",
            ),
        )
    billing = aggregate(root)
    write_json(args.runs.parent / (args.runs.name + "-project-reader-costs.json"), billing)
    write_json(args.runs.parent / "project-reader-costs.json", billing)
    if args.cohort == "curve" and args.scored_objects == 8:
        write_json(args.runs.parent / "training-stage-costs.json", stage_costs(root, args.seed))
        points = [json_file(args.runs.parent / "curve-points" / (name + ".json")) for name in usage]
        export_cost_table(args.runs.parent, points, [rows["B1"], rows["Frozen-GTE"]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument(
        "--extend-policy-point",
        type=int,
        choices=(12000, 24000),
        help="Extend a closed selected-policy DEV150 with the other TUNE groups",
    )
    parser.add_argument("--window", type=int, default=16)
    parser.add_argument("--device", default="cuda")
    parser.add_argument(
        "--tune-methods",
        nargs="+",
        choices=("QR", *OBJECTIVES, "B1", "Frozen-GTE"),
        help="Matched TUNE605 window for methods selected on the completed DEV150",
    )
    parser.add_argument("--scored-objects", type=int, choices=(8, 16, 32), default=8)
    parser.add_argument("--limit-windows", type=int)
    args = parser.parse_args()
    args.root = args.root.resolve()
    if args.extend_policy_point:
        if (
            args.scored_objects != 8
            or args.limit_windows is not None
            or (
                args.tune_methods
                and (
                    len(set(args.tune_methods)) != len(args.tune_methods)
                    or len(args.tune_methods) < 2
                )
            )
        ):
            parser.error(
                "Use distinct selected original-protocol deployments for a complete TUNE extension"
            )
        extend_policy_tune(args)
        raise SystemExit(0)
    output = args.root / "r1"
    if args.scored_objects != 8:
        output = output / f"candidate-transfer-{args.scored_objects}"
    args.cohort = "tune" if args.tune_methods else "curve"
    if args.tune_methods and (
        len(set(args.tune_methods)) != len(args.tune_methods) or len(args.tune_methods) < 2
    ):
        parser.error("Select at least two distinct deployments for paired TUNE605 windows")
    cohort_name = "tune605" if args.tune_methods else "dev150"
    args.registration = output / f"{cohort_name}-registration"
    args.runs = output / cohort_name
    register(args)
    if dispatch(args, expected_role=args.cohort)["status"] == "COMPLETED":
        readout(args)
