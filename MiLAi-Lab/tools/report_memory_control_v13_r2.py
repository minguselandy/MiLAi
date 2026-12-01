"""Calibrate on unscored decision traces and dispatch a bounded R2 natural comparison."""

from __future__ import annotations

import json
import statistics
import time
from collections import Counter, defaultdict
from contextlib import closing
from itertools import pairwise
from pathlib import Path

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


def retrieval_selection(root, results):
    """Freeze one new and one historical controller before measuring the transferred menu."""
    folder = root / "r2/retrieval-focus"
    rule = read(folder / "transfer-rule.json")
    if results["dispatch"]["status"] != "COMPLETED" or rule["first_calls"] != 450:
        raise ValueError("Natural screen or retrieval allowance differs")
    selected = []
    choices = {}
    for family in (("abs_s", "adv_s", "adv_x"), ("DQ-R1", "PQ-A-R1")):
        candidates = [name for name in family if name in results["actual_input_match"]]
        if not candidates:
            raise ValueError("No actual source-macro input measurement in a controller family")

        def rank(name):
            b = results["actual_input_match"][name]
            quality = results["deployments"][name]["macro_range_points"][0]
            delta = abs(b["relative_to_B1"])
            return (0, -quality, delta, name) if b["within_5pct"] else (1, delta, -quality, name)

        winner = min(candidates, key=rank)
        selected.append(winner)
        choices[winner] = dict(
            arm=results["deployments"][winner]["arm"],
            actual_input=results["actual_input_match"][winner],
            quality_points=results["deployments"][winner]["macro_range_points"],
        )
    choice = dict(
        methods=selected,
        source=str(root / "r2/natural/primary/curve/results.json"),
        frozen=choices,
        first_calls=450,
        rule=rule,
    )
    publish(folder / "deployment-selection.json", choice)
    return selected


def additional_budget_points(root):
    out = root / "r2"
    rule = read(out / "brackets/rule.json")
    if rule["max_new_reader_requests"] != 300 or rule["max_additional_configurations"] != 2:
        raise ValueError("The bounded budget sensitivity changed")
    original = read(out / "calibration/primary/selected.json")
    natural = read(out / "natural/primary/curve/results.json")
    if natural["dispatch"]["status"] != "COMPLETED":
        raise ValueError("Usage matching requires the closed primary natural roster")
    configs = {a["name"]: a for a in original["arms"]}
    admitted = []
    for name, row in original["table"].items():
        actual = natural["actual_input_match"].get(name)
        if row["status"] != "bracketed" or actual is None or actual["within_5pct"]:
            continue
        (peer,) = [p for p in row["bracket"] if p != row["selected"]]
        admitted.append((abs(row["relative_difference"]), name, peer))
    selected = sorted(admitted, key=lambda x: (-x[0], x[1]))[:2]
    points = {
        name: dict(configs[name], name=name + "-adjacent", utility_lambda=penalty)
        for _, name, penalty in selected
    }
    publish(
        out / "brackets/selection.json",
        dict(
            rule=rule,
            points=points,
            primary_input=natural["actual_input_match"],
            registered_first_calls=len(points) * 150,
        ),
    )
    return list(points.values())


def suite(root, study, seed):
    if study == "primary":
        if seed != 11:
            raise ValueError("The first comparison is the seed11 matrix")
        return "curve", "primary", arms(root), set()
    base = root / "r2"
    results = read(base / "natural/primary/curve/results.json")
    if study == "brackets":
        if seed != 11:
            raise ValueError("Primary budget endpoints use seed11")
        return "curve", "brackets-f11", additional_budget_points(root), set()
    if study == "retrieval":
        if seed != 11:
            raise ValueError("Initial retrieval transfer uses the registered seed11 arms")
        folder = base / "retrieval-focus"
        selected = retrieval_selection(root, results)
        screen = read(folder / "screen.json")
        cache = read(folder / "public-index/manifest.json")
        originals = read(base / "calibration/primary/selected.json")["arms"]
        names = {a["name"] for a in originals} - {"B1"}
        if (
            len(set(selected)) != 2
            or len(selected) != 2
            or not set(selected) <= names
            or screen["results"]["hybrid"]["macro_top8_difference"] <= 0
            or cache["changed"] != 0
            or cache["verified_top32_rankings"] != 150
        ):
            raise ValueError("Retrieval transfer differs from measured coverage and frozen matrix")
        binding = dict(
            method="short_focus_phrase_gte_rrf_v1",
            backbone=cache["model"]["backbone"],
            index=str(folder / "public-index"),
        )
        return (
            "curve",
            "retrieval-f11",
            [dict(a, retrieval=binding) for a in originals if a["name"] in {"B1", *selected}],
            set(),
        )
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
    if tag == "brackets-f11":
        publish(
            dest / "selected.json",
            dict(
                arms=configs,
                reader_requests=0,
                reference=str(root / "r2/calibration/primary/selected.json"),
                readout_rule="already registered adjacent grid point",
            ),
        )
        return configs
    configs = configs or arms(root)
    with phase_unit(phase_directory(dest), "evaluate"), closing(connect(dataset.path)) as db:
        if tag == "primary":
            from milai_lab.runners.control_r2_fit import verify_matched_batch

            verify_matched_batch(root, dataset, device)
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
            if tag.startswith("tune-f") or tag == "controls-f11":
                primary = root / "r2/calibration/primary"
                previous = read(primary / "selected.json")
                witness = next((primary / name).glob("*.json"), None)
                if (
                    witness is not None
                    and read(witness)["arm"] == arm
                    and name in previous["table"]
                ):
                    if name == "B1":
                        target = previous["target"]
                    if target == previous["target"]:
                        table[name] = dict(
                            previous["table"][name], measurement_reused_from=str(primary / name)
                        )
                        deployed.append(next(a for a in previous["arms"] if a["name"] == name))
                        continue
            penalties = (
                [None]
                if arm["policy"] == "B1"
                else [arm["utility_lambda"]]
                if tag == "retrieval-f11"
                else GRID
            )
            policy, model = make_policy(dataset, arm, device)
            cached = CachedReadout(model) if model is not None else None
            if cached:
                menu = getattr(policy, "controller", policy)
                menu.policy = cached
            samples = defaultdict(list)
            for item in pop["tasks"]:
                path = dest / name / f"{item['task_id']}.json"
                if not path.is_file():
                    started, cpu = time.perf_counter(), time.process_time()
                    before = dict(model.counters) if model is not None else {}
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
                            dataset,
                            db,
                            task,
                            arm,
                            policy,
                            model,
                            2048,
                            (pop["seed"] + task["id"]) % (2**31 - 1),
                            pool=pool,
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
                    resource = dict(
                        wall_s=time.perf_counter() - started,
                        cpu_s=time.process_time() - cpu,
                        controller={k: v - before.get(k, 0) for k, v in model.counters.items()}
                        if model is not None
                        else {},
                        reader_requests=0,
                    )
                    publish(path, dict(arm=arm, rows=trace, resources=resource))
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
                grid=None if tag == "retrieval-f11" else GRID,
                readout_rule="frozen_primary_lambda"
                if tag == "retrieval-f11"
                else "nearest_B1_input",
                tolerance=0.05,
                target=target,
                table=table,
                arms=deployed,
                reader_requests=0,
            ),
        )
    return deployed


def measure_calibration_workload(root, dataset, device):
    """Meter the full frozen cost trajectory workload and compare to the original records."""
    out = root / "r2/calibration"
    original = read(out / "primary/selected.json")
    tag = "primary-resource-replay"
    started = time.perf_counter()
    calibrate_cost(root, dataset, device, arms(root), tag)
    report = {}
    for arm in original["arms"]:
        name = arm["name"]
        counters = Counter()
        episodes = changed = 0
        for path in sorted((out / "primary" / name).glob("*.json")):
            old = read(path)
            new = read(out / tag / name / path.name)
            if old["arm"] != new["arm"]:
                raise ValueError("Resource replay changed the controller")
            changed += int(old["rows"] != new["rows"])
            episodes += len(old["rows"])
            m = new["resources"]
            counters.update(m["controller"])
            counters["task_wall_s"] += m["wall_s"]
            counters["task_cpu_s"] += m["cpu_s"]
        report[name] = dict(
            assembled_episodes=episodes,
            changed_task_traces=changed,
            recorded_controller_work=counters,
        )
    path = out / tag / "workload.json"
    if not path.is_file():
        publish(
            path,
            dict(
                arms=report,
                elapsed_s=time.perf_counter() - started,
                reader_requests=0,
                reference=str(out / "primary/selected.json"),
                scope="Independent GPU timing of the frozen pre-Reader calibration trajectories",
            ),
        )
    return read(path)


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
    if tag in {"controls-f11", "retrieval-f11"} and (n != 150 or len(configs) != 3):
        raise ValueError("Unexpected DEV ablation allowance")
    if tag == "brackets-f11" and (n != 150 or not 1 <= len(configs) <= 2):
        raise ValueError("No additional budget deployment registered or wrong quota")
    from milai_lab.datasets.memory_control_report import write_json
    from milai_lab.methods.pretrained_control import deployment_weights

    started = time.perf_counter()
    checkpoints = [Path(a["checkpoint"]) for a in configs if a.get("checkpoint")]
    with deployment_weights(checkpoints) as materialized:
        if materialized:
            write_json(
                base / "weight-materialization" / f"{time.time_ns()}.json",
                dict(
                    checkpoint_bytes=materialized,
                    wall_s=time.perf_counter() - started,
                    scope="One-time lossless model restoration for this dispatch invocation",
                ),
            )
        return dispatch_development(
            base,
            pop,
            {arm["name"]: arm for arm in configs},
            11,
            device=device,
            runs_name="runs",
            allow_single=tag == "brackets-f11",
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
            "retrieval_wall_ms",
            "retrieval_encoder_tokens",
            "retrieval_padded_tokens",
            "retrieval_encoded_focus_texts",
            "retrieval_encoded_queries",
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


def mechanism_contrasts(root, epoch):
    """Matched decision errors on paid held-out states. Keep the native-group unit intact."""
    import numpy as np

    out = root / "r2"
    methods = {
        a: out / f"fits/{a}-f11/diagnostics/epoch-{epoch}/paired_dev.json"
        for a in ("abs_s", "adv_s", "adv_x")
    }
    methods.update({m: out / f"frozen-diagnostics/{m}/paired_dev.json" for m in ("DQ", "PQ-A")})
    records = {
        a: {u["unit"]: u for u in read(p)["units"]} for a, p in methods.items() if p.is_file()
    }
    comparisons = {}
    for name, base in (
        ("adv_s", "abs_s"),
        ("adv_x", "adv_s"),
        ("adv_x", "abs_s"),
        *((a, b) for a in ("abs_s", "adv_s", "adv_x") for b in ("DQ", "PQ-A")),
    ):
        if name not in records or base not in records:
            continue
        left, right = records[name], records[base]
        if set(left) != set(right):
            raise ValueError("Mechanism models have different measured units")
        axes = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
        for key, u in left.items():
            v = right[key]
            src, group = u["source"], u["group"]
            for metric in (
                "cross_mae",
                "cross_sign_correct",
                "both_reversal_correct",
                "stable_both_correct",
            ):
                if u.get(metric) is not None and v.get(metric) is not None:
                    axes[metric][src][group].append(u[metric] - v[metric])
            for lstate, rstate in zip(u["states"], v["states"], strict=True):
                if any(
                    lstate[k] != rstate[k] for k in ("read_id", "net_gain", "quality_advantage")
                ):
                    raise ValueError("Different terminal labels in matched mechanism comparison")
                for metric in ("quality_mae", "net_mae", "regret", "false_stop", "overread"):
                    if lstate.get(metric) is not None and rstate.get(metric) is not None:
                        axes[metric][src][group].append(lstate[metric] - rstate[metric])
                axes["full_menu_action_changed"][src][group].append(
                    int(lstate["full_menu_action"] != rstate["full_menu_action"])
                )
        by_metric = {}
        for metric, slices in axes.items():
            rng = np.random.default_rng(1201)
            strata = {}
            draws = []
            for source, groups in sorted(slices.items()):
                cohort_groups = sorted({u["group"] for u in left.values() if u["source"] == source})
                blocks = np.array([[sum(groups[g]), len(groups[g])] for g in cohort_groups])

                sampled = blocks[rng.integers(len(blocks), size=(5000, len(blocks)))].sum(1)
                values = np.divide(
                    sampled[:, 0],
                    sampled[:, 1],
                    out=np.full(len(sampled), np.nan),
                    where=sampled[:, 1] != 0,
                )
                draws.append(values)
                strata[source] = dict(
                    n=int(blocks[:, 1].sum()),
                    native_groups=len(blocks),
                    mean=float(blocks[:, 0].sum() / blocks[:, 1].sum()),
                    ci95=np.nanquantile(values, [0.025, 0.975]).tolist(),
                    zero_denominator_draws=int(np.isnan(values).sum()),
                )
            by_metric[metric] = dict(
                sources=strata,
                macro=statistics.mean(s["mean"] for s in strata.values())
                if len(strata) == 3
                else None,
                macro_ci95=np.nanquantile(np.mean(draws, axis=0), [0.025, 0.975]).tolist()
                if len(strata) == 3
                else None,
            )
        comparisons[f"{name} vs {base}"] = by_metric
    errors = {}
    ties = {}
    for path in (out / "collect-pilot/dev/packs").glob("*.json.gz"):
        state = read_gzip(path)
        ids = [a["id"] for a in state["online"]["actions"]]
        ties[path.name.removesuffix(".json.gz")] = ids.index(
            state["candidate_action_id"]
        ) < ids.index(state["anchor_action_id"])
    for arm, pairs in records.items():
        by_source = defaultdict(lambda: defaultdict(list))
        for pair in pairs.values():
            for i, state in enumerate(pair["states"]):
                actual, pred, q, estimated_q = (
                    state[k] for k in ("net_gain", "estimated_net", "quality_advantage", "estimate")
                )
                if actual is None:
                    continue
                # Both values are for the same paid action pair at common lambda=.05.
                vals = by_source[pair["source"]]
                vals["original_regret"].append(state["regret"])
                # Resolve exact ties with the original, executable menu order.
                for label, net in (
                    ("observed_quality_regret", q - (estimated_q - pred)),
                    ("observed_cost_regret", estimated_q - (q - actual)),
                ):
                    choose = net > 0 or (net == 0 and ties[f"{pair['unit']}-{i}"])
                    vals[label].append(max(0.0, actual) - (actual if choose else 0.0))
                vals["always_handoff_regret"].append(max(0.0, actual))
                vals["always_read_regret"].append(max(0.0, -actual))
                vals["quality_bias"].append(estimated_q - q)
                vals["net_bias"].append(pred - actual)
        errors[arm] = {
            s: {k: dict(n=len(v), mean=statistics.mean(v)) for k, v in axes.items()}
            for s, axes in by_source.items()
        }
    return dict(
        epoch=epoch,
        common_lambda=0.05,
        paired_differences=comparisons,
        observed_axis_replacement=errors,
        scope="Paid two-action terminal feedback and common legal menus on independent DEV groups",
        reader_requests=0,
    )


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
        if name == "profile" and not (dest / "complete.json").is_file():
            # Fresh reproductions start directly with the corrected executable-history cache.
            continue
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
    from report_memory_control_v13_project_cost import aggregate

    producers = {
        out / stage / role for stage in acquisition for role in acquisition[stage]["roles"]
    }
    producers.update(
        runs / p["name"] for p in read(runs.parent / "registration/population.json")["arms"]
    )
    billing = aggregate(out, include_paths=producers)
    billing.pop("snapshot_utc")
    if billing["reconciled_observed_requests"] is not None and (
        billing["reconciled_observed_requests"] != total + natural["known_reader_calls"]
    ):
        raise ValueError("Distinct billing slots disagree with the fixed phase receipts")
    publish(out / "first-cycle-billing.json", billing)
    summary = dict(
        full_cycle_usage=billing["totals"],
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


def retrieval_transfer_result(root, base, results):
    from diagnose_memory_control_v13_recall import admitted, task_evidence
    from milai_lab.methods.dataset_control_states import full_objects
    from milai_lab.methods.memory_control_dataset import MemoryControlDataset

    out = root / "r2"
    original = read(out / "natural/primary/curve/results.json")["deployments"]
    roster = read(root / "rosters/curve-2048.json")
    dataset = MemoryControlDataset(Path(roster["dataset_path"]))
    packets = {}
    paired = {}
    for name, run in results.items():
        if {k: v for k, v in run["arm"].items() if k != "retrieval"} != original[name]["arm"]:
            raise ValueError("Retrieval transfer changed the frozen controller or readout")
        paired[name] = paired_dev_contrast(run, original[name], 5000, dev_roster=roster)
        _, packets[name] = input_result(Path(run["path"]))
    coverage = defaultdict(lambda: defaultdict(Counter))
    with closing(connect(dataset.path)) as db:
        for spec in roster["tasks"]:
            tid = spec["task_id"]
            source = spec["dataset"]
            task = db.execute(
                "SELECT * FROM experiment_tasks WHERE id=? AND experiment_role='dev'", (tid,)
            ).fetchone()
            pool = CorpusPool(db, task["root_id"])
            evidence = task_evidence(db, task, pool)
            screen = read(out / "retrieval-focus/screen-tasks" / f"{tid}.json")
            expected = screen["rankings"]["hybrid"][:8]
            for name, all_packets in packets.items():
                row = all_packets[tid]
                if row.get("retrieved_focus_ids") != expected:
                    raise ValueError(
                        "Live transfer menu differs from the independently indexed public views"
                    )
                env = dataset.start_task(db, task, pool, expected, 2048)
                env.state.action_history = []
                env.replay(6, row["actual_cold_prefix"])
                material = pool.normalized_delivery(env.ops.opened)
                if env.plan_packet(material.evidence).packet != row["delivered_material"]:
                    raise ValueError("Transfer action replay changed actual delivered material")
                counts = coverage[name][source]
                counts["verified_menus_and_deliveries"] += 1
                if evidence.sets:
                    counts["annotated"] += 1
                    counts["reachable"] += admitted(pool, expected, evidence)
                    spans = [span for vid in env.opened.values() for span in pool.views[vid].ranges]
                    complete = full_objects(spans, pool, evidence.positive)
                    counts["delivered_complete_set"] += any(g <= complete for g in evidence.sets)
    index = out / "retrieval-focus/public-index"
    publish(
        base / "retrieval-transfer.json",
        dict(
            paired_quality_input_latency=paired,
            annotation_coverage=coverage,
            public_index=read(index / "manifest.json"),
            index_bytes=sum(p.stat().st_size for p in index.iterdir() if p.is_file()),
            timing_scope="Paired tasks across two successive balanced-order deployment windows",
            new_training_labels=0,
        ),
    )


def outside_screen_result(root, results):
    from evaluate_memory_control_v13_r1 import outside_screening_roster
    from milai_lab.scorers.memory_control_episode_metrics import (
        paired_comparison,
        select_dev_records,
    )
    from report_memory_control_v13_deployment import packet_measurements

    subset = outside_screening_roster(
        read(root / "rosters/tune-2048.json"), read(root / "rosters/curve-2048.json")
    )
    choice = read(root / "r2/development-selection.json")
    candidate = choice["candidate"]
    arms = {}
    contrasts = {}
    for name, r in results.items():
        path = Path(r["path"])
        protocol, rows = input_result(path)
        projected, selected = select_dev_records(protocol, rows, subset)
        m = packet_measurements(
            protocol["arm"], projected["population"], selected, r["policy_load_ms_per_attempt"]
        )
        arms[name] = {
            k: m[k]
            for k in (
                "registered_tasks",
                "registered_groups",
                "native",
                "macro_range_points",
                "resources",
            )
        }
        if name != candidate:
            d = paired_comparison(
                [Path(results[candidate]["path"])],
                path,
                repeats=5000,
                seed=20261201,
                dev_roster=subset,
            )
            contrasts[name] = {
                k: d[k]
                for k in (
                    "quality_delta_points",
                    "quality_interval_95",
                    "reader_input_token_savings",
                    "token_savings_interval_95",
                    "source_strata",
                )
            }
    return dict(
        arms=arms,
        paired_candidate_minus_control=contrasts,
        scope="Intact development groups in full TUNE outside the primary DEV150 roster",
        reader_requests_for_projection=0,
    )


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
    elif tag == "brackets-f11":
        canonical = read(root / "rosters/curve-2048.json")
        primary = read(root / "r2/natural/primary/curve/results.json")
        selected = read(root / "r2/brackets/selection.json")["points"]
        target = primary["actual_input_match"]["B1"]["macro_mean_input"]
        match = {
            a: dict(
                macro_mean_input=x,
                relative_to_B1=x / target - 1.0,
                within_5pct=abs(x / target - 1.0) <= 0.05,
            )
            for a, x in input_macro.items()
        }
        for original, a in selected.items():
            for peer in (original, "B1"):
                contrasts[a["name"] + " vs primary " + peer] = paired_dev_contrast(
                    results[a["name"]], primary["deployments"][peer], 5000, dev_roster=canonical
                )
        pairs = []
    elif tag == "retrieval-f11":
        selected = read(root / "r2/retrieval-focus/deployment-selection.json")["methods"]
        pairs = [(selected[0], selected[1]), (selected[0], "B1"), (selected[1], "B1")]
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

    if tag.startswith("tune-f"):
        publish(base / "outside-dev150.json", outside_screen_result(root, results))
    if tag == "retrieval-f11":
        retrieval_transfer_result(root, base, results)
    if tag == "controls-f11":
        from milai_lab.scorers.memory_control_episode_metrics import same_wire_dev_repeat

        candidate = read(root / "r2/development-selection.json")["candidate"]
        left = root / "r2/natural/primary/curve/runs" / candidate
        right = runs / candidate
        _, first = input_result(left)
        _, second = input_result(right)
        wire_matches = sum(
            bool(v.get("reader_wire")) and v.get("reader_wire") == second[t].get("reader_wire")
            for t, v in first.items()
        )
        result = dict(tasks=len(first), same_wire_matches=wire_matches, new_reader_requests=0)
        if wire_matches == len(first) and all(
            r.get("grade") for packets in (first, second) for r in packets.values()
        ):
            result["reader_variation"] = same_wire_dev_repeat(
                left, right, read(root / "rosters/curve-2048.json"), repeats=5000, seed=20261201
            )
        publish(base / "candidate-repeat.json", result)
        granularity = {}
        for name in results:
            _, records = input_result(runs / name)
            stats = defaultdict(Counter)
            for row in records.values():
                counts = stats[row["dataset"]]
                violations = 0
                for step in row.get("control", {}).get("trace", []):
                    actions = {a["id"]: a for a in step["actions"]}
                    action = actions[step["selected"]]
                    if action["kind"] != "READ":
                        continue
                    index = action["parameters"]["index"]
                    higher = any(
                        a["kind"] == "READ"
                        and a["parameters"].get("index") == index
                        and a["parameters"].get("expand_context")
                        for a in actions.values()
                    )
                    expanded = bool(action["parameters"].get("expand_context"))
                    counts["reads"] += 1
                    counts["higher_available"] += int(higher)
                    counts["higher_chosen"] += int(expanded)
                    counts["lower_as_highest_legal"] += int(not higher and not expanded)
                    violations += int(higher and not expanded)
                counts["lower_when_higher_legal"] += violations
                counts["tasks_with_lower_when_higher_legal"] += int(violations > 0)
            if name.endswith("-highest") and any(
                c["lower_when_higher_legal"] for c in stats.values()
            ):
                raise ValueError("A constrained transfer selected a nonmaximal legal read level")
            granularity[name] = {source: dict(c) for source, c in stats.items()}
        publish(base / "actual-granularity.json", dict(arms=granularity, reader_requests=0))

    if tag == "primary" or tag == "controls-f11":
        from diagnose_memory_control_v13_recall import diagnose

        publish(
            base / "material-coverage.json",
            diagnose(
                Path(pop["dataset_path"]),
                root / "annotated-evidence-curve",
                [runs / name for name in results],
                allow_arm_schedule=True,
            ),
        )
    if tag == "primary":
        from milai_lab.runners.control_r2_accounting import noise_support

        noise_support(root)
        first_cycle_resources(root)
        for epoch in (2, 4, 6):
            publish(root / "r2" / f"mechanism-epoch-{epoch}.json", mechanism_contrasts(root, epoch))


def frozen_development(root):
    """Build a seven-deployment specification only from completed natural TUNE fits."""
    from milai_lab.scorers.memory_control_episode_metrics import paired_comparison

    out = root / "r2"
    choice = read(out / "development-selection.json")
    candidate, control = choice["candidate"], choice["trainable_control"]
    if (
        choice.get("conditional_controls")
        and not (out / "natural/controls-f11/curve/results.json").is_file()
    ):
        raise ValueError("The registered NoSet and granularity comparisons are still open")
    roster = read(root / "rosters/tune-2048.json")
    families = {name: dict(arms=[], dev_runs=[]) for name in (candidate, control, "B1")}
    identities = {}
    for seed in (11, 29, 47):
        tag = f"tune-f{seed}"
        suite_path = out / "natural" / tag / "tune"
        results = read(suite_path / "results.json")
        if results["dispatch"]["status"] != "COMPLETED":
            raise ValueError("Freeze requires complete natural TUNE evaluation")
        calib = read(out / "calibration" / tag / "selected.json")
        if calib["grid"] != GRID or calib["reader_requests"] != 0:
            raise ValueError("Cost operating points must precede natural quality readings")
        registered = {a["name"]: a for a in calib["arms"]}
        for method in (candidate, control, "B1") if seed == 11 else (candidate, control):
            run = suite_path / "runs" / method
            proto = read(run / "protocol.json")
            arm = proto["arm"]
            if (
                read(run / "run.json")["status"] != "COMPLETED"
                or arm != registered[method]
                or proto["population"]["tasks"] != roster["tasks"]
                or len(roster["tasks"]) != 605
            ):
                raise ValueError("Natural family or TUNE task allocation changed")
            if method != "B1":
                cp = out / "fits" / f"{method}-f{seed}" / "epoch-6"
                contract = read(cp.parent / "run.json")["contract"]
                semantics = "absolute_anchor" if method == "abs_s" else "signed_advantage"
                settings = read(cp / "controller.json")
                expected_parent = parent_checkpoint(root, seed)
                parent_settings = read(expected_parent / "controller.json")
                if (
                    Path(contract["parent"]) != expected_parent
                    or contract["target"]["parent"] != str(expected_parent)
                    or settings["backbone"] != parent_settings["backbone"]
                    or settings["cost_scale"] != 1912
                    or settings["limit"] != 2048
                    or settings["anchor_rule"] != "current_delivery"
                ):
                    raise ValueError("Frozen R2 lineage or deployable scale differs")
                if (
                    Path(arm["checkpoint"]) != cp
                    or not ((cp / "control.pt").is_file() or (cp / "control.xor.json").is_file())
                    or arm["seed"] != seed
                    or contract["seed"] != seed
                    or contract["arm"] != method
                    or contract["epochs"] != 6
                    or contract["root_batch"] != 32
                    or contract["profile"]
                    or contract["no_set"]
                    or contract["quality_semantics"] != semantics
                    or settings["quality_semantics"] != semantics
                    or contract["target"]["schema"] != "compatible_pool_target.v1"
                    or contract["anchor_rule"] != "current_delivery"
                ):
                    raise ValueError(
                        "The R2 frozen deployment differs from its seed-specific full fit"
                    )
                recipe = {
                    k: contract[k]
                    for k in (
                        "input_protocol",
                        "anchor_rule",
                        "quality_semantics",
                        "root_count",
                        "source_weights",
                        "alpha_advantage",
                        "alpha_cross",
                        "lr",
                        "epochs",
                        "sequence_limit",
                        "root_batch",
                        "trainable_parameters",
                        "total_updates",
                    )
                }
                recipe["backbone"] = str(Path(settings["backbone"]).resolve())
                recipe["target"] = {k: v for k, v in contract["target"].items() if k != "parent"}
                if identities.setdefault(method, recipe) != recipe:
                    raise ValueError("Fitting seeds changed the R2 method or TRAIN data")
                arm = dict(arm, name=f"{method}-f{seed}")
            families[method]["arms"].append(arm)
            families[method]["dev_runs"].append(str(run))
    contrasts = {}
    for peer in (control, "B1"):
        m = paired_comparison(
            [Path(p) for p in families[candidate]["dev_runs"]],
            [Path(p) for p in families[peer]["dev_runs"]],
            dev_roster=roster,
            repeats=5000,
            seed=20261201,
            primary_comparisons=2,
        )
        contrasts[peer] = {
            k: m[k]
            for k in (
                "quality_delta_points",
                "quality_interval_95",
                "seed_and_group_sensitivity",
                "source_strata",
                "reader_input_token_savings",
                "token_savings_interval_95",
                "by_seed",
            )
            if k in m
        }
    from evaluate_memory_control_v13_r1 import outside_screening_roster

    outside = outside_screening_roster(roster, read(root / "rosters/curve-2048.json"))
    sensitivity = {}
    for peer in (control, "B1"):
        m = paired_comparison(
            [Path(p) for p in families[candidate]["dev_runs"]],
            [Path(p) for p in families[peer]["dev_runs"]],
            dev_roster=outside,
            repeats=5000,
            seed=20261201,
            primary_comparisons=2,
        )
        sensitivity[peer] = {
            k: m[k]
            for k in (
                "quality_delta_points",
                "quality_interval_95",
                "seed_and_group_sensitivity",
                "reader_input_token_savings",
                "by_seed",
            )
            if k in m
        }
    return dict(
        experiment="memory_control_v13_r2",
        root=str(root),
        final=candidate,
        peers=dict(same_backbone=control, practical="B1"),
        families=families,
        method_contracts=identities,
        development_contrasts=contrasts,
        development_outside_primary_groups=sensitivity,
        independent_supplement_sensitivity=supplement_sensitivity(
            root, families, candidate, control, roster
        ),
        deployment_selection="quality-blind B1 macro input matching",
        lambda_grid=GRID,
        input_tolerance=0.05,
        primary="native_macro_quality_superiority_at_similar_reader_input",
        comparisons=2,
        one_sided_family_alpha=0.025,
        target_effect_points=1.0,
        shared_collection_across_fits=True,
        d0_acquisition_seed=11,
        d1_collection_records=[
            str(out / stage / "complete.json") for stage in ("collect-pilot", "collect-main")
        ],
        fit_seeds=[11, 29, 47],
        new_confirmation_scores_read=0,
    )


def supplement_missing(root, dataset, tag, cohort):
    from milai_lab.runners.control_policy_iteration import PreparedReaderRequest
    from milai_lab.runners.control_r2_collection import IndependentReceipts
    from milai_lab.scorers.memory_control_episode_metrics import _paired_metrics
    from report_memory_control_v13_deployment import packet_measurements

    out = root / "r2"
    base = out / "natural" / tag / cohort
    summary = read(base / "results.json")
    if not tag.startswith("tune-f") or summary["dispatch"]["status"] != "COMPLETED":
        raise ValueError("Missing-wire supplementation requires a closed full TUNE window")
    dest = out / "supplements" / tag
    with phase_unit(phase_directory(out), "evaluate"), closing(connect(dataset.path)) as db:
        scoped = {
            name: input_result(Path(run["path"])) for name, run in summary["deployments"].items()
        }
        missing = [
            (name, tid)
            for name, (_, rows) in scoped.items()
            for tid, row in rows.items()
            if row.get("status") == "reader_interrupted"
            and not row.get("grade")
            and row.get("reader_wire")
        ]
        bracket = read(out / "brackets/selection.json")["registered_first_calls"]
        other = sum(
            read(p)["max_reader_requests"]
            for p in (out / "supplements").glob("*/registration.json")
            if p.parent != dest
        )
        if len(missing) + other + bracket > 315:
            raise ValueError("Supplement exceeds the remaining P3 reserve")
        publish(
            dest / "registration.json",
            dict(
                role="tune_fixed_wire_missing",
                run=str(base),
                tasks=missing,
                max_reader_requests=len(missing),
                originals_preserved=True,
            ),
        )
        meter = IndependentReceipts(dest / "receipts", dataset, db)
        for name, tid in missing:
            old = scoped[name][1][tid]
            task = db.execute(
                "SELECT * FROM experiment_tasks WHERE id=? AND experiment_role='dev'", (tid,)
            ).fetchone()
            key = f"{name}-{tid}"
            if task is None or (task["dataset"], task["native_group"]) != (
                old["dataset"],
                old["native_group"],
            ):
                raise ValueError("Supplement changed the native task")
            if meter.path(key).exists():
                new = read_gzip(meter.path(key))
            else:
                prepared = dict(
                    status="ready",
                    reader_wire=old["reader_wire"],
                    capacity=old["capacity"],
                    visible_source_aliases=old["visible_source_aliases"],
                    source=old["dataset"],
                    costs=dict(reader_material_tokens=old["costs"]["reader_material_tokens"]),
                )
                new = meter.measure_batch([PreparedReaderRequest(task, key)], [(prepared, True)])[0]
            if new["reader_wire"] != old["reader_wire"]:
                raise ValueError("Supplement changed the paid original wire")
            # Only the independent QA/usage sensitivity overlays these fields in memory.
            if new.get("grade"):
                costs = {
                    **old["costs"],
                    **{k: new["costs"][k] for k in ("reader_input_tokens", "reader_output_tokens")},
                }
                scoped[name][1][tid] = {
                    **old,
                    "grade": new["grade"],
                    "costs": costs,
                    "status": new["status"],
                    "reader_result": new["reader_result"],
                }
        arms = {}
        for name, (proto, rows) in scoped.items():
            v = packet_measurements(proto["arm"], proto["population"], rows, None)
            arms[name] = dict(
                native=v["native"],
                macro_range_points=v["macro_range_points"],
                macro_reader_input=statistics.mean(
                    statistics.mean(
                        row["costs"]["reader_input_tokens"]
                        for row in rows.values()
                        if row["dataset"] == source
                    )
                    for source in v["native"]
                )
                if all(row["costs"].get("reader_input_tokens") is not None for row in rows.values())
                else None,
            )
        contrasts = {}
        choice = read(out / "development-selection.json")
        if "B1" in scoped:
            for name in (choice["candidate"], choice["trainable_control"]):
                proto, rows = scoped[name]
                m = _paired_metrics(
                    proto["population"],
                    [rows],
                    [scoped["B1"][1]],
                    [proto["arm"]["seed"]],
                    [None],
                    repeats=5000,
                    seed=20261201,
                    primary_comparisons=1,
                )
                contrasts[name] = {
                    k: m.get(k)
                    for k in (
                        "quality_delta_points",
                        "quality_interval_95",
                        "reader_input_token_savings",
                        "token_savings_interval_95",
                    )
                }
        paid = [read_gzip(p) for p in (dest / "receipts").glob("*.json.gz")]
        publish(
            dest / "result.json",
            dict(
                arms=arms,
                against_B1=contrasts,
                paid=sum(r["actual_requests"] or 0 for r in paid),
                unknown=sum(r["actual_requests"] is None for r in paid),
                succeeded=sum(bool(r.get("grade")) for r in paid),
                scope=(
                    "Independent same-wire answer and usage sensitivity. "
                    "Original firsts and latency are retained."
                ),
            ),
        )


def transfer_source_effects(root):
    from report_memory_control_v13_deployment import paired_musique_sufficiency

    natural = root / "r2/natural"
    original = read(natural / "primary/curve/results.json")["deployments"]
    base = natural / "retrieval-f11/curve"
    transferred = read(base / "results.json")["deployments"]
    old_coverage = read(natural / "primary/curve/material-coverage.json")[
        "measured_native_quality_by_delivery"
    ]
    new_coverage = read(base / "retrieval-transfer.json")["annotation_coverage"]
    roster = read(root / "rosters/curve-2048.json")
    effects = {}
    for name, run in transferred.items():
        before = original[name]
        _, left = input_result(Path(run["path"]))
        _, right = input_result(Path(before["path"]))
        effects[name] = dict(
            native_quality_and_delivery={
                source: dict(
                    delta_quality_points=(
                        100 * (value["mean"] - before["native"][source]["mean"])
                        if value["mean"] is not None
                        and before["native"][source]["mean"] is not None
                        else None
                    ),
                    original_delivered_complete=old_coverage[name][source]
                    .get("delivered", {})
                    .get("n", 0),
                    transferred_delivered_complete=new_coverage[name][source].get(
                        "delivered_complete_set", 0
                    ),
                    annotation_denominator=new_coverage[name][source]["annotated"],
                )
                for source, value in run["native"].items()
            },
            paired_musique_gate=paired_musique_sufficiency(left, right, roster),
        )
    publish(base / "source-effects.json", dict(arms=effects, reader_requests=0))


def historical_tune_anchors(root):
    from milai_lab.scorers.memory_control_episode_metrics import paired_comparison

    out = root / "r2"
    roster = read(root / "rosters/tune-2048.json")
    original = read(out / "natural/primary/curve/results.json")["deployments"]
    current = read(out / "natural/tune-f11/tune/results.json")["deployments"]
    target = {
        k: {key: v for key, v in original[k]["arm"].items() if key != "name"}
        for k in ("DQ-R1", "PQ-A-R1")
    }
    candidates = defaultdict(list)
    for path in sorted((root / "r1").rglob("protocol.json")):
        protocol = read(path)
        pop = protocol.get("population") or {}
        arm = protocol.get("arm") or {}
        if (pop.get("role"), pop.get("v13_role"), pop.get("tasks")) != (
            "dev",
            "tune",
            roster["tasks"],
        ):
            continue
        clean = {k: v for k, v in arm.items() if k != "name"}
        for name, wanted in target.items():
            if clean == wanted and read(path.parent / "run.json").get("status") == "COMPLETED":
                candidates[name].append(path.parent)
    results = {k: [] for k in target}
    for name, paths in candidates.items():
        for path in paths:
            historical = summarize_run(path)
            contrasts = {}
            for method, v in current.items():
                if method == "B1":
                    continue
                m = paired_comparison(
                    [Path(v["path"])], path, repeats=5000, seed=20261201, dev_roster=roster
                )
                contrasts[method] = {
                    k: m[k]
                    for k in (
                        "quality_delta_points",
                        "quality_interval_95",
                        "reader_input_token_savings",
                        "token_savings_interval_95",
                    )
                }
            results[name].append(
                dict(
                    run=str(path),
                    arm=historical["arm"],
                    historical_macro_range_points=historical["macro_range_points"],
                    contrasts=contrasts,
                )
            )
    publish(
        out / "historical-tune-anchors.json",
        dict(
            results=results,
            new_reader_requests=0,
            scope=(
                "Already exposed historical seed11 TUNE, same complete roster and exact deployed "
                "arm except display name"
            ),
        ),
    )


def supplement_sensitivity(root, families, candidate, control, roster):
    from milai_lab.scorers.memory_control_episode_metrics import _paired_metrics

    out = root / "r2"
    adjusted = defaultdict(list)
    seeds = defaultdict(list)
    replacements = []
    for name in (candidate, control, "B1"):
        for p in map(Path, families[name]["dev_runs"]):
            protocol, records = input_result(p)
            seed = protocol["arm"].get("seed")
            corrected = {**records}
            supplement = out / "supplements" / p.parents[2].name
            if (supplement / "result.json").is_file():
                for method, tid in read(supplement / "registration.json")["tasks"]:
                    if method != name:
                        continue
                    first = records[tid]
                    repeat = read_gzip(supplement / "receipts" / f"{method}-{tid}.json.gz")
                    if first.get("grade") or first["reader_wire"] != repeat["reader_wire"]:
                        raise ValueError(
                            "Supplement sensitivity changed an observed first or its wire"
                        )
                    if repeat.get("grade"):
                        costs = {
                            **first["costs"],
                            **{
                                k: repeat["costs"][k]
                                for k in ("reader_input_tokens", "reader_output_tokens")
                            },
                        }
                        corrected[tid] = {
                            **first,
                            "grade": repeat["grade"],
                            "costs": costs,
                            "status": repeat["status"],
                            "reader_result": repeat["reader_result"],
                        }
                        replacements.append(
                            dict(family=name, seed=seed, task_id=tid, source=first["dataset"])
                        )
            adjusted[name].append(corrected)
            seeds[name].append(seed)
    contrasts = {}
    for peer in (control, "B1"):
        m = _paired_metrics(
            roster,
            adjusted[candidate],
            adjusted[peer],
            seeds[candidate],
            seeds[peer],
            repeats=5000,
            seed=20261201,
            primary_comparisons=2,
        )
        contrasts[peer] = {
            k: m[k]
            for k in (
                "quality_delta_points",
                "quality_interval_95",
                "reader_input_token_savings",
                "token_savings_interval_95",
                "seed_and_group_sensitivity",
            )
            if k in m
        }
    return dict(
        replacements=replacements,
        contrasts=contrasts,
        scope=(
            "Independent same-wire replacements for missing first grades/usage only. "
            "Original estimates are retained."
        ),
    )


def retained_models(root):
    """Verify the logical model inventory and actual root exposure for each retained fit."""
    out = root / "r2"
    by_seed = {}
    fits = {}
    for path in sorted((out / "fits").iterdir()):
        if not (path / "run.json").is_file():
            continue
        run = read(path / "run.json")
        c = run["contract"]
        if c["profile"]:
            continue
        if (
            run["status"] != "completed"
            or not run["reload_scores_equal"]
            or read(path / "complete.json")["status"] != "completed"
        ):
            raise ValueError(f"Unfinished fit at {path}")
        updates = [read(f) for f in sorted((path / "updates").glob("*.json"))]
        order = [m["root_ids"] for m in updates]
        if by_seed.setdefault(c["seed"], order) != order:
            raise ValueError("Different actual root exposure within the same fitting seed")
        epochs = defaultdict(list)
        for m in updates:
            epochs[m["epoch"]].extend(m["root_ids"])
        if len(epochs) != 6 or any(
            len(ids) != len(set(ids)) or len(ids) != c["root_count"] for ids in epochs.values()
        ):
            raise ValueError("A fit did not traverse each root exactly once per epoch")
        snapshots = {}
        for epoch in (2, 4, 6):
            directory = path / f"epoch-{epoch}"
            native = directory / "control.pt"
            meta = directory / "control.xor.json"
            cfg = read(directory / "controller.json")
            if cfg["quality_semantics"] != c["quality_semantics"] or cfg["no_set"] != c["no_set"]:
                raise ValueError("Stored controller semantics changed")
            if native.is_file():
                snapshots[str(epoch)] = dict(
                    directory=str(directory), format="native", payload_bytes=native.stat().st_size
                )
            else:
                record = read(meta)
                base = Path(record["base"])
                payload = Path(record["delta"])
                if (
                    payload != directory / "control.xor.gz"
                    or payload.stat().st_size != record["delta_bytes"]
                    or base.stat().st_size != record["logical_bytes"]
                    or not record["no_sha_validation"]
                ):
                    raise ValueError("Unrestorable checkpoint archive")
                snapshots[str(epoch)] = dict(
                    directory=str(directory),
                    format=record["schema"],
                    metadata=str(meta),
                    logical_bytes=record["logical_bytes"],
                    payload_bytes=record["delta_bytes"],
                    verify_and_encode_seconds=record.get("encode_and_verify_wall_s"),
                )
        journal = [
            json.loads(line)
            for f in (path / "executions").glob("*.jsonl")
            for line in f.read_text().splitlines()
            if line.strip()
        ]
        windows = [read(f) for f in (path / "fit-windows").glob("*.json")]
        fits[path.name] = dict(
            seed=c["seed"],
            arm=c["arm"],
            no_set=c["no_set"],
            snapshots=snapshots,
            parameters=c["trainable_parameters"],
            canonical_updates=len(updates),
            canonical_exposures=sum(len(ids) for ids in order),
            executed_updates=len(journal),
            executed_exposures=sum(m["roots"] for m in journal),
            cuda_update_hours=sum(
                m["cuda_forward_ms"] + m["cuda_backward_ms"] + m["cuda_optimizer_ms"]
                for m in journal
            )
            / 3600000,
            resident_gpu_hours=sum(w["wall_seconds"] for w in windows if "wall_seconds" in w)
            / 3600,
            unsettled_fit_windows=sum("wall_seconds" not in w for w in windows),
            input_tokens=sum(m["input_tokens"] for m in journal),
            padded_tokens=sum(m["batch_padded_tokens"] for m in journal),
        )
    expected = {"abs_s-f11", "adv_s-f11", "adv_x-f11"}
    if (out / "development-selection.json").is_file():
        decision = read(out / "development-selection.json")
        expected.update(
            f"{method}-f{seed}"
            for seed in decision["fit_seeds"]
            for method in (decision["candidate"], decision["trainable_control"])
        )
        if decision.get("conditional_controls"):
            expected.add(decision["candidate"] + "-f11-noset")
    if set(fits) != expected:
        raise ValueError(f"Closed fit inventory differs: expected {expected}, found {set(fits)}")
    publish(
        out / "retained-models.json",
        dict(
            fits=fits,
            matched_order_within_seed=True,
            native_restore_command=str(out / "restore-snapshot.sh"),
            sha_validation=False,
        ),
    )


def budget_audit(root, tag, cohort):
    """Distinguish complete provider metering from a separately measured same-wire reference."""
    out = root / "r2"
    base = out / "natural" / tag / cohort
    result = read(base / "results.json")

    def complete_mean(columns):
        observed = []
        for c in columns.values():
            item = c["resources"]["reader_input_tokens"]
            if item["n"] != c["tasks"]:
                return None
            observed.append(item["total"] / item["n"])
        return statistics.mean(observed)

    actual = {name: complete_mean(columns) for name, columns in result["workloads"].items()}
    reference = base
    if "B1" not in result["workloads"]:
        reference = out / ("natural/tune-f11/tune" if cohort == "tune" else "natural/primary/curve")
    ref = complete_mean(read(reference / "results.json")["workloads"]["B1"])
    sensitivity = None
    if ref is None and reference == out / "natural/tune-f11/tune":
        extra = out / "supplements/tune-f11/result.json"
        if extra.is_file():
            sensitivity = read(extra)["arms"]["B1"]["macro_reader_input"]

    def relative(values, anchor):
        return {
            k: (v / anchor - 1.0 if v is not None and anchor else None) for k, v in values.items()
        }

    ratios = {}
    choice = out / "development-selection.json"
    if choice.exists():
        s = read(choice)
        left = actual.get(s["candidate"])
        right = actual.get(s["trainable_control"])
        if left is not None and right is not None:
            ratios[s["candidate"] + " relative to " + s["trainable_control"]] = left / right - 1.0
    return dict(
        source_macro_mean_input=actual,
        original_rule_reference=str(reference),
        original_rule_mean=ref,
        original_relative_to_rule=relative(actual, ref),
        rule_mean_with_independent_missing_wire=sensitivity,
        relative_to_supplemented_rule=relative(actual, sensitivity)
        if sensitivity is not None
        else {},
        matched_trainable_comparison=ratios,
        tolerance=0.05,
    )


def deployment_table(root):
    import csv

    out = root / "r2"
    records = []
    for path in sorted((out / "natural").glob("*/*/results.json")):
        data = read(path)
        tag = path.parents[1].name
        for method, model in data["deployments"].items():
            meta = dict(
                suite=tag,
                cohort=model["cohort"],
                method=method,
                fit_seed=model["arm"].get("seed"),
                deployed_lambda=model["arm"].get("utility_lambda"),
            )
            for source, v in data["workloads"][method].items():
                native = model["native"][source]
                cost = v["resources"]
                offset = model["policy_load_ms_per_attempt"]
                latency = cost["episode_live_readout_ms"]
                records.append(
                    dict(
                        **meta,
                        source=source,
                        tasks=v["tasks"],
                        quality_lower_points=100 * native["full_range"][0],
                        quality_upper_points=100 * native["full_range"][1],
                        input_known=cost["reader_input_tokens"]["n"],
                        input_tokens=cost["reader_input_tokens"]["total"],
                        output_known=cost["reader_output_tokens"]["n"],
                        output_tokens=cost["reader_output_tokens"]["total"],
                        material_tokens=cost["reader_material_tokens"]["total"],
                        reads=sum(int(k) * n for k, n in v["read_count_histogram"].items()),
                        controller_gpu_ms=cost.get("controller_gpu_ms", {}).get("total"),
                        p50_steady_ms=latency["p50"],
                        p95_steady_ms=latency["p95"],
                        amortized_policy_load_ms_per_attempt=offset,
                        p50_with_load_ms=latency["p50"] + offset
                        if latency["p50"] is not None and offset is not None
                        else None,
                        p95_with_load_ms=latency["p95"] + offset
                        if latency["p95"] is not None and offset is not None
                        else None,
                    )
                )
            cost = model["resources"]
            latency = cost["episode_live_readout_ms"]
            loaded = model["live_readout_plus_load_ms"] or {}
            records.append(
                dict(
                    **meta,
                    source="SOURCE_MACRO_QUALITY_AND_WORKLOAD_TOTALS",
                    tasks=model["registered_tasks"],
                    quality_lower_points=model["macro_range_points"][0],
                    quality_upper_points=model["macro_range_points"][1],
                    input_known=cost["reader_input_tokens"]["n"],
                    input_tokens=cost["reader_input_tokens"]["total"],
                    output_known=cost["reader_output_tokens"]["n"],
                    output_tokens=cost["reader_output_tokens"]["total"],
                    material_tokens=cost["reader_material_tokens"]["total"],
                    reads=model["action_counts"]["reads"]["total"],
                    controller_gpu_ms=cost.get("controller_gpu_ms", {}).get("total"),
                    p50_steady_ms=latency["p50"],
                    p95_steady_ms=latency["p95"],
                    amortized_policy_load_ms_per_attempt=model["policy_load_ms_per_attempt"],
                    p50_with_load_ms=loaded.get("p50"),
                    p95_with_load_ms=loaded.get("p95"),
                )
            )
    destination = out / "natural-deployments.csv"
    temporary = destination.with_suffix(".tmp")
    with temporary.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    temporary.replace(destination)


def close_accounts(root):
    """Close the phase and project ledgers against distinct physical provider responses."""
    from report_memory_control_v13_project_cost import aggregate

    out = root / "r2"
    from milai_lab.runners.control_r2_accounting import multihop_support
    from milai_lab.runners.control_r2_diagnostics import three_fit_mechanism
    from report_memory_control_v13_deployment import paired_musique_sufficiency

    multihop_support(root)
    if (out / "natural/retrieval-f11/curve/retrieval-transfer.json").is_file():
        transfer_source_effects(root)
    if (out / "development-selection.json").is_file():
        historical_tune_anchors(root)
        three_fit_mechanism(root)
    retained_models(root)
    deployment_table(root)
    requests = {}
    for stage in ("collect-pilot", "collect-main"):
        row = read(out / stage / "accounting.json")
        requests[stage] = dict(
            physical=row["physical_reader_requests"], unknown=row["unknown_reservations"]
        )
    for path in sorted((out / "natural").glob("*/*/runs/dispatch-summary.json")):
        run = read(path)
        if run["status"] != "COMPLETED":
            raise ValueError(f"Open natural dispatch {path.parent}")
        suite = path.parents[1]
        publish(suite / "budget-audit.json", budget_audit(root, suite.parent.name, suite.name))
        population = read(suite / "registration/population.json")
        methods = [arm["name"] for arm in population["arms"]]
        baseline = (
            path.parent / "B1"
            if "B1" in methods
            else out
            / (
                "natural/tune-f11/tune/runs/B1"
                if population["v13_role"] == "tune"
                else "natural/primary/curve/runs/B1"
            )
        )
        _, baseline_packets = input_result(baseline)
        sufficiency = {}
        for name in methods:
            if name != "B1":
                _, packets = input_result(path.parent / name)
                sufficiency[name] = paired_musique_sufficiency(
                    packets, baseline_packets, population
                )
        publish(
            suite / "musique-sufficiency.json",
            dict(baseline_run=str(baseline), comparisons=sufficiency),
        )
        tag = path.parents[2].name
        if tag in requests:
            raise ValueError("Duplicate stage billing identity")
        requests[tag] = dict(
            physical=run["known_reader_calls"], unknown=run["unknown_packet_charges"]
        )

    for path in sorted((out / "supplements").glob("*/result.json")):
        rec = read(path)
        requests["missing-" + path.parent.name] = dict(physical=rec["paid"], unknown=rec["unknown"])

    def allocated(key):
        return requests[key]["physical"] + requests[key]["unknown"]

    p1 = allocated("collect-pilot")
    p2 = allocated("collect-main") + allocated("primary")
    p3 = sum(
        allocated(k)
        for k in requests
        if k.startswith(("tune-f", "controls-f", "brackets-f", "missing-"))
    )
    transfer = allocated("retrieval-f11") if "retrieval-f11" in requests else 0
    if p1 > 960 or p2 > 3204 or p3 > 5000 or p1 + p2 + p3 > 9164 or transfer > 450:
        raise ValueError("A registered R2 Reader ceiling was exceeded")
    known = sum(r["physical"] for r in requests.values())
    unknown = sum(r["unknown"] for r in requests.values())
    r2 = aggregate(out)
    project = aggregate(root)
    historic = read(root / "r1/deployment-batching/project-reader-costs.json")
    if (
        r2["totals"]["settled_new_requests"] != known
        or project["totals"]["settled_new_requests"]
        != known + historic["totals"]["settled_new_requests"]
    ):
        raise ValueError("Publication differs from original project plus R2 physical charges")
    publish(
        out / "final-accounting.json",
        dict(
            stages=requests,
            known_physical_requests=known,
            unknown_reservations=unknown,
            p1=p1,
            p2=p2,
            p3=p3,
            retrieval_transfer=transfer,
            totals=r2["totals"],
            project_totals=project["totals"],
            r2_distinct_responses=r2["distinct_observed_provider_requests"],
            cumulative_distinct_responses=project["distinct_observed_provider_requests"],
            r2_checked_slots=r2["distinct_checked_slots"],
            cumulative_checked_slots=project["distinct_checked_slots"],
            inherited_project_total=historic["totals"]["settled_new_requests"],
            resource_replay=str(out / "calibration/primary-resource-replay/workload.json"),
            sha_validation=False,
        ),
    )
