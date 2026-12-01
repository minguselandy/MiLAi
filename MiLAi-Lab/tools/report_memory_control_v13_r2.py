"""Calibrate on unscored decision traces and dispatch a bounded R2 natural comparison."""

from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from contextlib import closing
from itertools import pairwise

import torch

from milai_lab.datasets.memory_control_store import connect
from milai_lab.methods.control_observation import control_input
from milai_lab.methods.dataset_corpus_runtime import CorpusPool
from milai_lab.runners.control_policy_iteration import read_gzip
from milai_lab.runners.control_r2_pool import parent_checkpoint, publish, read
from milai_lab.runners.memory_control_episode import (
    episode_before_reader,
    make_policy,
    train_sources_disjoint,
)
from milai_lab.runners.v13_phase import phase_directory, phase_unit
from milai_lab.scorers.memory_control_episode_metrics import input_result
from report_memory_control_v13_deployment import (
    action_counts,
    measured,
    paired_dev_contrast,
    summarize_run,
)
from run_memory_control_v13_rounds import dispatch_development

GRID = [0.0, 0.02, 0.05, 0.10, 0.20]


def arms(root, seed=11, selected=("abs_s", "adv_s", "adv_x"), *, include_r1=True):
    out = root / "r2"
    configs = [dict(read(root / "baseline-arms/B1-4.json"), name="B1")]
    checkpoints = {arm: out / "fits" / f"{arm}-f{seed}" / "epoch-6" for arm in selected}
    if include_r1:
        checkpoints["DQ-R1"] = parent_checkpoint(root, seed)
        checkpoints["PQ-A-R1"] = root / "weights/round-models" / f"a11-f{seed}-PQ-A-6000/checkpoint"
    for name, path in checkpoints.items():
        configs.append(
            dict(
                name=name,
                environment="qrag_milai_v13",
                observation_protocol="semantic_nav_delta_v2",
                policy="pretrained_checkpoint",
                seed=seed,
                checkpoint=str(path),
                utility_lambda=0.0,
            )
        )
    return configs


def suite(root, study, seed):
    if study == "primary":
        if seed != 11:
            raise ValueError("The first comparison is the seed11 matrix")
        return "curve", "primary", arms(root), set()
    base = root / "r2"
    results = read(base / "natural/primary/curve/results.json")
    choice = read(base / "development-selection.json")
    candidate, control = choice["candidate"], choice["trainable_control"]
    if (
        candidate == control
        or not {candidate, control} <= {"abs_s", "adv_s", "adv_x"}
        or results["dispatch"]["status"] != "COMPLETED"
    ):
        raise ValueError("Follow-up requires a closed screen and distinct trainable methods")
    configs = arms(root, seed, (candidate, control), include_r1=False)
    if study == "tune":
        return "tune", f"tune-f{seed}", configs, ({"B1"} if seed != 11 else set())
    if study != "controls" or seed != 11 or not choice.get("conditional_controls"):
        raise ValueError("The conditional ablations require a registered contribution")
    selected = configs[1]
    noset = dict(
        selected,
        name=candidate + "-NoSet",
        checkpoint=str(base / "fits" / f"{candidate}-f11-noset" / "epoch-6"),
    )
    highest = dict(selected, name=candidate + "-highest", precision="highest_available")
    return "curve", "controls-f11", [configs[0], selected, noset, highest], {"B1"}


class CachedReadout:
    """Reuse raw scores only for exactly equal public menus of a task and a frozen model."""

    def __init__(self, model):
        self.model = model
        self.scores = {}
        self.penalty = 0.0

    @torch.inference_mode()
    def choose(self, state, actions):
        online = control_input(state, actions)
        key = json.dumps(online, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        if key not in self.scores:
            self.scores[key] = self.model.score(online)
        quality, future = self.scores[key]
        values = self.model.net_from_scores(online, quality, future, self.penalty)
        return actions[values.mean(1).argmax().item()].id


def calibration_point(rows):
    source = defaultdict(list)
    for r in rows:
        source[r["source"]].append(r["prompt_tokens"])
    return dict(
        by_source={s: statistics.mean(v) for s, v in source.items()},
        macro=statistics.mean(statistics.mean(v) for v in source.values()),
        tasks=len(rows),
    )


def choose_point(points, target):
    ranked = sorted(points, key=lambda p: (abs(p["macro"] / target - 1.0), p["penalty"] or 0.0))
    selected = ranked[0]
    brackets = [
        (a, b) for a, b in pairwise(points) if (a["macro"] - target) * (b["macro"] - target) < 0
    ]
    bracket = min(brackets, key=lambda ab: abs(ab[0]["macro"] - ab[1]["macro"])) if brackets else []
    within = abs(selected["macro"] / target - 1.0) <= 0.05
    bracket = sorted(bracket, key=lambda point: -point["macro"])
    return dict(
        status="matched" if within else ("bracketed" if bracket else "unmatched"),
        selected=selected["penalty"],
        relative_difference=selected["macro"] / target - 1.0,
        within_tolerance=abs(selected["macro"] / target - 1.0) <= 0.05,
        bracket=[p["penalty"] for p in bracket]
        if abs(selected["macro"] / target - 1.0) > 0.05
        else [],
    )


def calibrate_cost(root, dataset, device, configs=None, tag="primary"):
    dest = root / "r2/calibration" / tag
    pop = read(root / "rosters/calibration-2048.json")
    configs = configs or arms(root)
    with phase_unit(phase_directory(dest), "evaluate"), closing(connect(dataset.path)) as db:
        estimates = []
        for path in sorted((root / "warm-11/receipts").glob("*.json.gz")):
            receipt = read_gzip(path)
            observed = receipt["costs"].get("reader_input_tokens")
            if (
                observed is not None
                and receipt.get("reader_wire")
                and receipt.get("actual_requests") == 1
            ):
                estimates.append((receipt["capacity"]["prompt_tokens"], observed))
            if len(estimates) >= 150:
                break
        publish(
            dest / "estimator.json",
            dict(
                real_wires=len(estimates),
                signed_mean_error=statistics.mean(a - b for a, b in estimates),
                max_abs_error=max(abs(a - b) for a, b in estimates),
                new_reader_requests=0,
            ),
        )
        table = {}
        deployed = []
        for arm in configs:
            train_sources_disjoint(arm, pop["tasks"])
            name = arm["name"]
            penalties = [None] if arm["policy"] == "B1" else GRID
            policy, model = make_policy(dataset, arm, device)
            cached = CachedReadout(model) if model is not None else None
            if cached:
                policy.policy = cached
            samples = defaultdict(list)
            for item in pop["tasks"]:
                path = dest / name / f"{item['task_id']}.json"
                if not path.is_file():
                    task = db.execute(
                        "SELECT * FROM experiment_tasks WHERE id=? AND experiment_role='dev'",
                        (item["task_id"],),
                    ).fetchone()
                    if (
                        task["native_group"] != item["native_group"]
                        or task["dataset"] != item["dataset"]
                    ):
                        raise ValueError("Calibration roster mismatch")
                    pool = CorpusPool(db, task["root_id"])
                    if cached:
                        cached.scores.clear()
                    trace = []
                    for penalty in penalties:
                        if cached:
                            cached.penalty = penalty
                        packet = episode_before_reader(
                            dataset, db, task, arm, policy, model, 2048, 11, pool=pool
                        )
                        if not packet.get("reader_wire"):
                            # An invalid native option set has no dispatched wire.
                            if packet.get("failure_reason") != "invalid_options":
                                raise ValueError(
                                    f"Uncosted wire {task['id']}: {packet.get('failure_reason')}"
                                )
                            prompt = 0
                        else:
                            prompt = packet["capacity"]["prompt_tokens"]
                        trace.append(
                            dict(
                                task=task["id"],
                                source=item["dataset"],
                                penalty=penalty,
                                material_tokens=packet["costs"]["reader_material_tokens"],
                                prompt_tokens=prompt,
                                prefix=packet["actual_cold_prefix"],
                            )
                        )
                    publish(path, dict(arm=arm, rows=trace))
                saved = read(path)
                if saved["arm"] != arm:
                    raise ValueError("Changed calibration arm")
                for row in saved["rows"]:
                    samples[row["penalty"]].append(row)
            points = [
                dict(penalty=penalty, **calibration_point(samples[penalty]))
                for penalty in penalties
            ]
            if name == "B1":
                target = points[0]["macro"]
            selected = choose_point(points, target)
            table[name] = dict(points=points, **selected)
            deployed.append(
                dict(arm, utility_lambda=selected["selected"]) if model is not None else arm
            )
            del cached, policy, model
        publish(
            dest / "selected.json",
            dict(
                grid=GRID,
                tolerance=0.05,
                target=target,
                table=table,
                arms=deployed,
                reader_requests=0,
            ),
        )
    return deployed


def evaluate(root, device, cohort="curve", tag="primary", exclude=()):
    configs = read(root / "r2/calibration" / tag / "selected.json")["arms"]
    configs = [a for a in configs if a["name"] not in exclude]
    base = root / "r2/natural" / tag / cohort
    pop = read(root / "rosters" / f"{cohort}-2048.json")
    n = len(pop["tasks"])
    if tag == "primary" and (cohort != "curve" or n != 150 or len(configs) != 6):
        raise ValueError("First natural comparison is the registered six-arm DEV150")
    if tag.startswith("tune-") and (n != 605 or len(configs) != (3 if tag == "tune-f11" else 2)):
        raise ValueError("Unexpected follow-up TUNE allowance")
    if tag == "controls-f11" and (n != 150 or len(configs) != 3):
        raise ValueError("Unexpected DEV ablation allowance")
    return dispatch_development(
        base, pop, {arm["name"]: arm for arm in configs}, 11, device=device, runs_name="runs"
    )


def source_workloads(path):
    _, packets = input_result(path)
    groups = defaultdict(list)
    for p in packets.values():
        groups[p["dataset"]].append(p)
    results = {}
    for source, members in groups.items():
        values = {}
        for key in (
            "reader_input_tokens",
            "reader_output_tokens",
            "reader_material_tokens",
            "unique_source_chars",
            "controller_gpu_ms",
            "episode_live_readout_ms",
        ):
            values[key] = measured(
                [p["costs"][key] for p in members if p["costs"].get(key) is not None]
            )
        reads = Counter()
        delivery = Counter()
        for p in members:
            counts = action_counts(p)
            if counts:
                reads[counts["reads"]] += 1
                if counts["handoffs"]:
                    delivery[counts["reads_before_handoff"]] += 1
        results[source] = dict(
            tasks=len(members),
            resources=values,
            read_count_histogram=dict(reads),
            reads_at_handoff_histogram=dict(delivery),
        )
    return results


def trajectory_contrasts(runs, methods, pairs):
    # Packet text stays local. Direct equality also covers distinct paths with equal deliveries.
    paths = {}
    for name in methods:
        _, packets = input_result(runs / name)
        paths[name] = {
            tid: (r["dataset"], r.get("actual_cold_prefix"), r.get("delivered_material"))
            for tid, r in packets.items()
        }
    out = {}
    for candidate, baseline in pairs:
        if candidate not in paths or baseline not in paths:
            continue
        counts = defaultdict(Counter)
        for tid, (source, prefix, delivery) in paths[candidate].items():
            other_source, other_prefix, other_delivery = paths[baseline][tid]
            if source != other_source:
                raise ValueError("Task pairing changed source")
            c = counts[source]
            c["tasks"] += 1
            if prefix is not None and other_prefix is not None:
                c["paths_observed"] += 1
                c["paths_changed"] += prefix != other_prefix
            if delivery is not None and other_delivery is not None:
                c["deliveries_observed"] += 1
                c["deliveries_changed"] += delivery != other_delivery
        out[f"{candidate} vs {baseline}"] = {source: dict(c) for source, c in counts.items()}
    return out


def first_cycle_resources(root):
    out = root / "r2"
    acquisition = {
        name: read(out / name / "accounting.json") for name in ("collect-pilot", "collect-main")
    }
    total = sum(x["physical_reader_requests"] for x in acquisition.values())
    runs = out / "natural/primary/curve/runs"
    natural = read(runs / "dispatch-summary.json")
    unknown = (
        sum(x["unknown_reservations"] for x in acquisition.values())
        + natural["unknown_packet_charges"]
    )
    if total + natural["known_reader_calls"] + unknown > 4164:
        raise ValueError("P1/P2 actual calls exceed the fixed study budget")
    fits = {}
    dp = out / "fits"
    for name in ("profile", "profile-replayed", "abs_s", "adv_s", "adv_x"):
        dest = dp / (name + "-f11")
        updates = [read(p) for p in sorted((dest / "updates").glob("*.json"))]
        done = read(dest / "complete.json")
        actual_steps = [
            json.loads(line)
            for p in sorted((dest / "executions").glob("*.jsonl"))
            for line in p.read_text().splitlines()
            if line.strip()
        ] or updates
        windows = [read(p) for p in (dest / "fit-windows").glob("*.json")]
        fits[name] = dict(
            terminal=done,
            executed_optimizer_steps=len(actual_steps),
            actual_root_exposures=sum(m["roots"] for m in actual_steps),
            input_tokens=sum(m["input_tokens"] for m in updates),
            active_update_s=sum(m["wall_s"] for m in updates),
            cpu_prepare_s=sum(m["cpu_prepare_s"] for m in updates),
            cuda_forward_s=sum(m["cuda_forward_ms"] for m in updates) / 1000,
            cuda_backward_s=sum(m["cuda_backward_ms"] for m in updates) / 1000,
            cuda_optimizer_s=sum(m["cuda_optimizer_ms"] for m in updates) / 1000,
            peak_allocated_bytes=max(m["peak_cuda_bytes"] for m in updates),
            peak_reserved_bytes=max(
                (m["peak_cuda_reserved_bytes"] for m in updates if "peak_cuda_reserved_bytes" in m),
                default=None,
            ),
            clip_active_updates=sum(m["clip_active"] for m in updates),
            device_window_hours=sum(w.get("wall_seconds", 0) for w in windows) / 3600,
            windows=windows,
            unsettled_windows=sum("wall_seconds" not in w for w in windows),
        )
    initial = [
        read(dp / (arm + "-f11") / "initialization.json") for arm in ("abs_s", "adv_s", "adv_x")
    ]
    if any(
        p["initial_relative_scores"] != initial[0]["initial_relative_scores"] for p in initial[1:]
    ):
        raise ValueError("Seed11 initial relative logits differ across matched arms")
    epoch_roots = {}
    for arm in ("abs_s", "adv_s", "adv_x"):
        epoch_roots[arm] = [
            read(p)["root_ids"] for p in sorted((dp / (arm + "-f11") / "updates").glob("*.json"))
        ]
    if not epoch_roots["adv_x"] == epoch_roots["adv_s"] == epoch_roots["abs_s"]:
        raise ValueError("Matched seed11 arms have different actual root exposures")
    summary = dict(
        matched_training_order=True,
        matched_initial_relative_scores=True,
        acquisition=acquisition,
        training=fits,
        natural=natural,
        r2_collected_physical=total,
        r2_evaluation_physical=natural["known_reader_calls"],
        unknown_reservations=unknown,
        request_ceiling=4164,
        prior_project_report=str(root / "r1/deployment-batching/project-reader-costs.json"),
        r1_reconciled_requests=read(root / "r1/deployment-batching/project-reader-costs.json")[
            "reconciled_observed_requests"
        ],
        r1_plus_r2_known_requests=read(root / "r1/deployment-batching/project-reader-costs.json")[
            "reconciled_observed_requests"
        ]
        + total
        + natural["known_reader_calls"],
    )
    publish(out / "resources.json", summary)


def report_natural(root, cohort="curve", tag="primary"):
    base = root / "r2/natural" / tag / cohort
    runs = base / "runs"
    pop = read(base / "registration/population.json")
    results = {a["name"]: summarize_run(runs / a["name"]) for a in pop["arms"]}
    workloads = {name: source_workloads(runs / name) for name in results}
    input_macro = {}
    for name, columns in workloads.items():
        inputs = [c["resources"]["reader_input_tokens"] for c in columns.values()]
        if all(i["n"] == c["tasks"] for i, c in zip(inputs, columns.values(), strict=True)):
            input_macro[name] = statistics.mean(i["total"] / i["n"] for i in inputs)
    target = input_macro.get("B1")
    match = (
        {
            name: dict(
                macro_mean_input=value,
                relative_to_B1=value / target - 1.0,
                within_5pct=abs(value / target - 1.0) <= 0.05,
            )
            for name, value in input_macro.items()
        }
        if target
        else {}
    )
    contrasts = {}
    if tag == "primary":
        pairs = [("adv_x", "adv_s"), ("adv_s", "abs_s"), ("adv_x", "abs_s")] + [
            (a, b) for a in ("adv_x", "adv_s", "abs_s") for b in ("DQ-R1", "PQ-A-R1", "B1")
        ]
    else:
        selection = read(root / "r2/development-selection.json")
        pairs = [
            (selection["candidate"], other) for other in results if other != selection["candidate"]
        ]
    for candidate, baseline in pairs:
        if candidate in results and baseline in results:
            contrasts[f"{candidate} vs {baseline}"] = paired_dev_contrast(
                results[candidate], results[baseline], 5000
            )
    publish(
        base / "results.json",
        dict(
            deployments=results,
            contrasts=contrasts,
            paired_behaviour=trajectory_contrasts(runs, results, pairs),
            workloads=workloads,
            actual_input_match=match,
            dispatch=read(runs / "dispatch-summary.json"),
        ),
    )

    if tag == "primary":
        first_cycle_resources(root)
