"""Summarize native quality, observed-resource coverage and measured end-to-end costs."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import fmean

from milai_lab.datasets.memory_control_normalize import MUSIQUE
from milai_lab.runners.memory_control_reader_timing import FINISHED_HISTOGRAMS
from milai_lab.scorers.memory_control_episode_metrics import (
    QUALITY_AXES,
    SOURCES,
    input_result,
    paired_comparison,
    paired_inline_latency,
    percentiles,
    same_wire_dev_repeat,
    select_dev_records,
)
from milai_lab.scorers.memory_control_native import musique_pair
from report_memory_control_v13_project_cost import readout_charge_evidence, window_records


def measured(values):
    if not values:
        return {"n": 0, "total": None, "p50": None, "p95": None}
    return {
        "n": len(values),
        "total": sum(values),
        "p50": percentiles(values, 0.50),
        "p95": percentiles(values, 0.95),
    }


def annotation_diagnostics(groups):
    covered = defaultdict(Counter)
    quality = defaultdict(list)
    for (source, _), members in groups.items():
        for row in members:
            cov = row["annotation_coverage"]
            if cov["delivered_complete_set"] is None:
                covered[source]["unknown_or_no_annotated_set"] += 1
                continue
            covered[source]["tasks_with_annotated_set"] += 1
            covered[source]["reachable_before_budget"] += cov["available_before_budget"]
            covered[source]["delivered"] += cov["delivered_complete_set"]
            if cov["delivered_complete_set"] and "grade" in row:
                if source == MUSIQUE:
                    if len(members) == 2 and all("grade" in r for r in members):
                        metric = musique_pair([r["grade"]["native_metrics"] for r in members])
                        quality[source].append(metric[QUALITY_AXES[source]])
                else:
                    quality[source].append(row["grade"]["native_metrics"][QUALITY_AXES[source]])
    return {
        s: dict(
            counts,
            measured_native_units=len(quality[s]),
            quality_given_annotated_set=fmean(quality[s]) if quality[s] else None,
        )
        for s, counts in covered.items()
    }


def action_counts(packet, *, by_level=False):
    trace = packet.get("control", {}).get("trace")
    prefix = packet.get("actual_cold_prefix", [])
    if trace is None:
        return None
    common_search = int(bool(prefix) and prefix[0] == "search")
    counts = dict(
        operations=common_search + len(trace),
        common_search=common_search,
        reads=0,
        handoffs=0,
        repeated_object_reads=0,
        r3_after_r2=0,
    )
    if by_level:
        counts.update(r2_reads=0, r3_reads=0)
    opened = {}
    for step in trace:
        choice = next((a for a in step["actions"] if a["id"] == step["selected"]), None)
        if choice is None:
            return None
        if choice["kind"] == "HANDOFF":
            counts["handoffs"] += 1
            counts["reads_before_handoff"] = counts["reads"]
        if choice["kind"] != "READ" or not (step.get("result") or {}).get("ok", False):
            continue
        index = choice["parameters"]["index"]
        expanded = bool(choice["parameters"].get("expand_context"))
        counts["reads"] += 1
        if by_level:
            counts["r3_reads" if expanded else "r2_reads"] += 1
        counts["repeated_object_reads"] += index in opened
        counts["r3_after_r2"] += expanded and opened.get(index) is False
        opened[index] = expanded
    return counts


def source_read_usage(episodes):
    """Count successful reads and measured input on the same native-source task packets."""
    tasks = Counter()
    by_source = defaultdict(lambda: defaultdict(list))
    for packet in episodes.values():
        source = packet["dataset"]
        tasks[source] += 1
        counts = action_counts(packet, by_level=True)
        if counts is not None:
            for axis in ("reads", "r2_reads", "r3_reads", "r3_after_r2", "handoffs"):
                by_source[source][axis].append(counts[axis])
        for axis in ("used_material_tokens", "reader_input_tokens", "reader_output_tokens"):
            value = packet["costs"].get(axis)
            if isinstance(value, (int, float)):
                by_source[source][axis].append(value)
    return {
        source: dict(tasks=n, measures={k: measured(v) for k, v in by_source[source].items()})
        for source, n in tasks.items()
    }


def paired_musique_sufficiency(policy, baseline, roster):
    """Attribute the observed pair-F1 difference to the two deployments' sufficiency gates."""
    groups = defaultdict(list)
    for task in roster["tasks"]:
        if task["dataset"] == MUSIQUE:
            groups[task["native_group"]].append(task["task_id"])
    names = {
        (True, True): "both_pass",
        (True, False): "policy_only",
        (False, True): "baseline_only",
        (False, False): "neither_passes",
    }
    cells = {name: [] for name in names.values()}
    passes = {"policy": 0, "baseline": 0}
    variants = {
        label: {"answerable": defaultdict(list), "unanswerable": defaultdict(list)}
        for label in passes
    }
    unavailable = roster.get("predeclared_unevaluable_tasks", {})
    missing = excluded = 0
    for group, ids in groups.items():
        if len(ids) != 2 or any(
            tid not in run or (run[tid]["dataset"], run[tid]["native_group"]) != (MUSIQUE, group)
            for tid in ids
            for run in (policy, baseline)
        ):
            raise ValueError("MuSiQue comparison requires identical complete native pairs")
        if any(str(tid) in unavailable for tid in ids):
            excluded += 1
            continue
        pairs = [[run[i] for i in ids] for run in (policy, baseline)]
        metrics = [[(p.get("grade") or {}).get("native_metrics") for p in pair] for pair in pairs]
        if not all(m and "gold_answerable" in m for pair in metrics for m in pair):
            missing += 1
            continue
        if [m["gold_answerable"] for m in metrics[0]] != [m["gold_answerable"] for m in metrics[1]]:
            raise ValueError("MuSiQue comparison changed its native answerability labels")
        first, second = [musique_pair(pair) for pair in metrics]
        name = names[bool(first["group_sufficiency"]), bool(second["group_sufficiency"])]
        cells[name].append(
            first["group_answer_sufficiency_f1"] - second["group_answer_sufficiency_f1"]
        )
        for label, pair, natives, gate in zip(
            ("policy", "baseline"), pairs, metrics, (first, second), strict=True
        ):
            passes[label] += int(gate["group_sufficiency"])
            for row, m in zip(pair, natives, strict=True):
                variant = "answerable" if m["gold_answerable"] else "unanswerable"
                measures = variants[label][variant]
                measures["sufficiency_correct"].append(int(m["sufficiency_correct"]))
                counts = action_counts(row)
                if counts is not None:
                    measures["reads"].append(counts["reads"])
                tokens = row.get("costs", {}).get("reader_input_tokens")
                if isinstance(tokens, int):
                    measures["reader_input_tokens"].append(tokens)
    observed = len(groups) - missing - excluded
    return dict(
        paired_groups=observed,
        predeclared_unevaluable_groups=excluded,
        groups_without_joint_native_grades=missing,
        gate_passes=dict(passes),
        variants={
            label: {
                variant: {k: measured(v) for k, v in stats.items()}
                for variant, stats in members.items()
            }
            for label, members in variants.items()
        },
        cells={
            k: dict(
                groups=len(v), contribution_points=100 * sum(v) / observed if observed else None
            )
            for k, v in cells.items()
        },
        scope="Descriptive contributions to observed MuSiQue pair quality in percentage points.",
    )


def packet_measurements(arm, pop, episodes, load_per_attempt):
    groups = defaultdict(list)
    costs = defaultdict(list)
    statuses = Counter()
    operations = defaultdict(list)
    unavailable = pop.get("predeclared_unevaluable_tasks", {})
    for r in episodes.values():
        statuses[r["status"]] += 1
        counts = action_counts(r)
        if counts is not None:
            for axis, number in counts.items():
                operations[axis].append(number)
        if str(r["task_id"]) not in unavailable:
            groups[r["dataset"], r["native_group"]].append(r)
        for k in (
            "reader_input_tokens",
            "reader_output_tokens",
            "reader_cached_tokens",
            "reader_material_tokens",
            "controller_wall_ms",
            "controller_gpu_ms",
            "pool_and_bm25_wall_ms",
            "navigation_and_admission_wall_ms",
            "preflight_wall_ms",
            "read_operation_wall_ms",
            "reader_client_wall_ms",
            "episode_live_readout_ms",
            "scored_read_objects",
            "encoder_padded_tokens",
            "used_material_tokens",
            "encoder_input_tokens",
            "encoder_forwards",
        ):
            v = r["costs"].get(k)
            if type(v) in (int, float):
                costs[k].append(v)
    by_source = {}
    for source in SOURCES:
        scores = []
        unknown = 0
        for (s, _), members in groups.items():
            if s != source:
                continue
            grades = [r["grade"]["native_metrics"] for r in members if "grade" in r]
            if source == MUSIQUE:
                if len(members) != 2:
                    raise ValueError("Incomplete MuSiQue pair")
                if len(grades) == 2:
                    scores.append(musique_pair(grades)[QUALITY_AXES[s]])
                else:
                    unknown += 1
            else:
                scores.extend(v[QUALITY_AXES[s]] for v in grades)
                unknown += len(members) - len(grades)
        total = len(scores) + unknown
        if total == 0:
            raise ValueError("A macro comparison needs all three sources")
        by_source[source] = dict(
            observed=len(scores),
            unknown=unknown,
            mean=fmean(scores) if scores else None,
            full_range=[sum(scores) / total, (sum(scores) + unknown) / total],
        )
    times = (
        [t + load_per_attempt for t in costs["episode_live_readout_ms"]]
        if load_per_attempt is not None
        else []
    )
    return dict(
        arm=arm,
        cohort=pop.get("v13_role", pop["role"]),
        **(
            {"annotation_diagnostics": annotation_diagnostics(groups)}
            if arm.get("policy") == "G"
            and all("annotation_coverage" in r for r in episodes.values())
            else {}
        ),
        registered_tasks=len(episodes),
        registered_groups=len({(t["dataset"], t["native_group"]) for t in pop["tasks"]}),
        material_budget=pop["material_budget"],
        native=by_source,
        macro_range_points=[
            100 * fmean(d["full_range"][k] for d in by_source.values()) for k in (0, 1)
        ],
        status=dict(statuses),
        predeclared_unscorable=len(unavailable),
        action_counts={k: measured(v) for k, v in operations.items()},
        live_readout_plus_load_ms=measured(times),
        resources={k: measured(v) for k, v in costs.items()},
    )


def run_accounting(path, episodes):
    windows, partial_log = window_records(path / "windows.jsonl")
    billing, _ = readout_charge_evidence(windows, episodes)
    calls = billing["settled_new_requests"]
    loads = [w.get("policy_load_ms_this_invocation") for w in windows]
    load_known = sum(v for v in loads if v is not None)
    load_complete = (
        all(v is not None for v in loads)
        and not partial_log
        and not billing["packet_only_new_requests"]
    )
    load_ms = load_known if load_complete else None
    load_per_attempt = (
        load_ms / calls
        if calls and load_ms is not None and not billing["unknown_charge_records"]
        else None
    )
    return dict(
        actual_reader_calls=calls,
        reader_charge_coverage=dict(billing),
        reader_charge_lower_bound_only=bool(billing["unknown_charge_records"] or partial_log),
        bounded_window_ledger_coverage_complete=not bool(
            billing["window_charges_without_bounded_slots"]
        ),
        known_policy_load_ms=load_known,
        policy_load_complete=load_complete,
        policy_load_ms=load_ms,
        policy_load_ms_per_attempt=load_per_attempt,
        vllm_running_seconds=measured(
            [
                w["reader_engine"]["vllm_running_seconds"]
                for w in windows
                if w.get("reader_engine", {}).get("matched_requests", 0)
            ]
        ),
        vllm_matched_requests=sum(
            w.get("reader_engine", {}).get("matched_requests", 0) for w in windows
        ),
        vllm_components={
            axis: {
                "known_total": sum(v["vllm_" + axis] for v in observed),
                "matched_requests": sum(v["matched_requests"] for v in observed),
            }
            for axis in (*FINISHED_HISTOGRAMS.values(), "cached_prompt_tokens")
            if (
                observed := [
                    w["reader_engine"]
                    for w in windows
                    if w.get("reader_engine", {}).get("matched_requests", 0)
                    and w["reader_engine"].get("vllm_" + axis) is not None
                ]
            )
        },
        server_gpu_time=None,
        charged_currency=None,
    )


def summarize_run(path):
    if json.loads((path / "run.json").read_text())["status"] != "COMPLETED":
        raise ValueError(f"Evaluation still open at {path}")
    protocol, episodes = input_result(path)
    pop = protocol["population"]
    if len(pop["tasks"]) != len(episodes):
        raise ValueError(f"Incomplete evaluation packets at {path}")
    billing = run_accounting(path, episodes)
    results = packet_measurements(
        protocol["arm"], pop, episodes, billing["policy_load_ms_per_attempt"]
    )
    return dict(path=str(path.resolve()), **results, **billing)


def reader_tariff_savings(candidate, baseline):
    """Bounds for Reader-only linear input/output tariffs, without assuming a price ratio."""
    savings = {}
    for key in ("reader_input_tokens", "reader_output_tokens"):
        for run in (candidate, baseline):
            stat = run.get("resources", {}).get(key, {})
            if (
                run.get("reader_charge_lower_bound_only")
                or run.get("actual_reader_calls") is None
                or stat.get("n") != run["actual_reader_calls"]
                or stat.get("total") is None
            ):
                return None
        denominator = baseline["resources"][key]["total"]
        if denominator <= 0:
            return None
        savings[key] = 1.0 - candidate["resources"][key]["total"] / denominator
    return dict(
        token_savings=savings,
        possible_savings_range=[min(savings.values()), max(savings.values())],
        scope="Reader-only workload at common nonnegative per-input and per-output prices, "
        "with no separate cache or fixed fee. Prices are unspecified.",
    )


def paired_dev_contrast(candidate, baseline, repeats, *, dev_roster=None):
    """Compare two completed DEV deployments on their common roster."""
    left, right = Path(candidate["path"]), Path(baseline["path"])
    for path in (left, right):
        population = json.loads((path / "protocol.json").read_text())["population"]
        if population["role"] != "dev" or population.get("v13_role") not in {"curve", "tune"}:
            raise ValueError("The development contrast requires natural DEV deployments")
        if json.loads((path / "run.json").read_text())["status"] != "COMPLETED":
            raise ValueError("Both development deployments must be complete")
    result = paired_comparison([left], right, repeats=repeats, seed=20261125, dev_roster=dev_roster)
    fields = (
        "configured_tasks",
        "independent_groups",
        "paired_measurements_complete",
        "quality_delta_points",
        "quality_interval_95",
        "reader_input_token_savings",
        "token_savings_interval_95",
        "source_strata",
        "shared_request_sensitivity",
        "scored_request_equality_by_source",
    )
    contrast = {key: result[key] for key in fields}
    contrast["end_to_end_latency"] = paired_inline_latency(
        [left],
        right,
        repeats=repeats,
        seed=20261125,dev_roster=dev_roster,
        policy_load_ms_per_task={
            left: candidate["policy_load_ms_per_attempt"],
            right: baseline["policy_load_ms_per_attempt"],
        },
    )
    lo, hi = candidate["macro_range_points"]
    base_lo, base_hi = baseline["macro_range_points"]
    contrast["difference_range_given_unobserved"] = [lo - base_hi, hi - base_lo]
    contrast["quality_observations_complete"] = lo == hi and base_lo == base_hi
    contrast["reader_linear_tariff_sensitivity"] = reader_tariff_savings(candidate, baseline)
    return contrast


def summarize_dev_subset(path, roster, arm, *, expected_comparison=None):
    """Select entire groups from an already paid natural DEV run of this frozen policy."""
    if json.loads((path / "run.json").read_text())["status"] != "COMPLETED":
        raise ValueError("Reference readout is incomplete")
    protocol, packets = input_result(path)
    parent = protocol["population"]
    if (
        protocol.get("readout_schedule") != "inline"
        or (expected_comparison is not None and protocol["comparison"] != expected_comparison)
        or {k: v for k, v in protocol["arm"].items() if k != "name"}
        != {k: v for k, v in arm.items() if k != "name"}
    ):
        raise ValueError("Reference readout differs from the bound policy or Reader")
    _, selected = select_dev_records(protocol, packets, roster)
    accounting = run_accounting(path, packets)
    results = packet_measurements(arm, roster, selected, accounting["policy_load_ms_per_attempt"])
    return dict(
        kind="existing_dev_native_group_subset",
        source_run=str(path.resolve()),
        source_tasks=len(parent["tasks"]),
        source_settled_calls=accounting["actual_reader_calls"],
        source_policy_load_ms_per_attempt=accounting["policy_load_ms_per_attempt"],
        new_reader_calls=0,
        task_ids=list(selected),
        **results,
    )


def timing_block_sensitivity(runs, omitted):
    """Re-read common complete task blocks after a measured service or host load interval."""
    dispatcher = runs / "dispatch-windows.jsonl"
    events = [json.loads(line) for line in dispatcher.read_text().splitlines() if line]
    if not events or not omitted <= {e["block"] for e in events}:
        raise ValueError("Unknown or empty dispatch schedule")
    selected = [e for e in events if e["block"] not in omitted]
    arms = {e["arm"] for e in events}
    by_method = {}
    spans = None
    for arm in sorted(arms):
        included = [e for e in selected if e["arm"] == arm]
        current_spans = [tuple(e["span"]) for e in included]
        if not included or (spans is not None and current_spans != spans):
            raise ValueError("Need the same nonempty complete blocks for each method")
        spans = current_spans
        ids = {e["slot"] for e in included}
        directory = runs / arm
        protocol, packets = input_result(directory)
        pop = protocol["population"]
        windows, partial = window_records(directory / "windows.jsonl")
        rows = [w for w in windows if w["dispatch_slot"] in ids]
        if partial or len(rows) != len(included) or not all(w["window_complete"] for w in rows):
            raise ValueError("Incomplete or repeated timing window")
        loads = [w["policy_load_ms_this_invocation"] for w in rows]
        calls = sum(w["reader_requests_this_invocation"] for w in rows)
        offset = sum(loads) / calls if calls and all(v is not None for v in loads) else None
        tasks = [t for a, b in spans for t in pop["tasks"][a:b]]
        times = [packets[t["task_id"]]["costs"].get("episode_live_readout_ms") for t in tasks]
        known = [v for v in times if isinstance(v, (int, float))]
        by_method[arm] = dict(
            registered_tasks=len(times),
            paid_requests=calls,
            latency_ms=measured(known),
            latency_with_amortized_load_ms=measured(
                [v + offset for v in known] if offset is not None else []
            ),
            whole_window_load_ms_per_call=offset,
            sources=dict(Counter(t["dataset"] for t in tasks)),
        )
    return dict(
        omitted_task_blocks=sorted(omitted),
        included_task_spans=spans,
        methods=by_method,
        additional_reader_requests=0,
        scope="Post hoc latency sensitivity on identical complete blocks",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("runs", nargs="+", type=Path)
    p.add_argument("--output", required=True, type=Path)
    comparison = p.add_mutually_exclusive_group()
    comparison.add_argument(
        "--latency-baseline", type=Path, help="Reference run for paired task latency"
    )
    comparison.add_argument(
        "--repeat-of", type=Path, help="First paid run of the same DEV policy and wires"
    )
    p.add_argument("--dev-roster", type=Path, help="Whole DEV groups for the comparison")
    comparison.add_argument(
        "--omit-timing-blocks",
        nargs="+",
        type=int,
        help="One dispatcher directory, omit these full blocks for timing sensitivity",
    )
    args = p.parse_args()
    if args.omit_timing_blocks is not None:
        if len(args.runs) != 1 or args.dev_roster:
            p.error("Block sensitivity requires one interleaved run directory")
        report = timing_block_sensitivity(args.runs[0], set(args.omit_timing_blocks))
        args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
        raise SystemExit(0)
    if args.dev_roster and not (args.latency_baseline or args.repeat_of):
        p.error("--dev-roster requires a paired comparison")
    if args.repeat_of:
        if not args.dev_roster or len(args.runs) != 1:
            p.error("--repeat-of requires one repeated run and its --dev-roster")
        report = same_wire_dev_repeat(
            args.repeat_of,
            args.runs[0],
            json.loads(args.dev_roster.read_text()),
            repeats=5000,
            seed=20261125,
        )
    elif args.latency_baseline:
        offsets = {
            path: summarize_run(path)["policy_load_ms_per_attempt"]
            for path in [*args.runs, args.latency_baseline]
        }
        report = paired_inline_latency(
            args.runs,
            args.latency_baseline,
            repeats=5000,
            seed=20261125,
            policy_load_ms_per_task=offsets,
            dev_roster=json.loads(args.dev_roster.read_text()) if args.dev_roster else None,
        )
        report.update(
            candidate_runs=[str(path) for path in args.runs],
            baseline_run=str(args.latency_baseline),
            dev_roster=str(args.dev_roster) if args.dev_roster else None,
        )
    else:
        report = [summarize_run(path) for path in args.runs]
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
