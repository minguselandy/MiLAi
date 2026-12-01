"""Reconcile physical Reader receipts and the predeclared paired native endpoints."""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

import numpy as np

from milai_lab.datasets.memory_control_report import write_json
from milai_lab.runners.control_policy_iteration import read_gzip
from milai_lab.runners.control_r2_pool import read
from milai_lab.runners.control_r3_evidence import check_roots, check_terminal
from milai_lab.runners.control_r3_warm import SOURCES


def paired(dev, left, right, seed=11):
    rng = np.random.default_rng(seed)
    results, boots = {}, []
    for source in SOURCES:
        groups = defaultdict(list)
        for group, methods in dev[source].items():
            lhs, rhs = methods[left]["measured"], methods[right]["measured"]
            groups[group].append([lhs["quality"], rhs["quality"], lhs["input"], rhs["input"]])
        rows = np.array([np.mean(v, axis=0) for v in groups.values()])
        draws = rng.integers(0, len(rows), (5000, len(rows)))
        samples = rows[draws].mean(1)
        boots.append(samples)
        means = rows.mean(0)
        results[source] = dict(
            groups=len(rows),
            quality_difference_pp=100 * (means[0] - means[1]),
            interval_pp=np.percentile(100 * (samples[:, 0] - samples[:, 1]), [2.5, 97.5]).tolist(),
            left_input=means[2],
            right_input=means[3],
        )
    boot = np.mean(boots, axis=0)
    return dict(
        per_source=results,
        quality_difference_pp=mean(x["quality_difference_pp"] for x in results.values()),
        interval_pp=np.percentile(100 * (boot[:, 0] - boot[:, 1]), [2.5, 97.5]).tolist(),
        input_ratio=mean(x["left_input"] for x in results.values())
        / mean(x["right_input"] for x in results.values()),
        input_ratio_interval=np.percentile(boot[:, 2] / boot[:, 3], [2.5, 97.5]).tolist(),
    )


def same_wires(dev, left, right):
    strata = defaultdict(list)
    for source, groups in dev.items():
        for group, methods in groups.items():
            a, b = (methods[k]["measured"] for k in (left, right))
            ids = []
            for first, second in zip(a["members"], b["members"], strict=True):
                prior, following = (read_gzip(Path(v["wire_receipt"])) for v in (first, second))
                if prior["task_id"] != following["task_id"]:
                    raise ValueError("Paired DEV comparison crossed tasks")
                ids.append(prior["reader_wire"] == following["reader_wire"])
            same = all(ids)
            strata["same_wire" if same else "changed_wire"].append(
                dict(
                    source=source, group=group, delta_quality_pp=100 * (a["quality"] - b["quality"])
                )
            )
    return {
        k: dict(units=len(rows), delta=group_uncertainty(rows, "delta_quality_pp"))
        for k, rows in strata.items()
    }


def summary(dev):
    table = {}
    for method in ("B0", "B1", "M"):
        source_rows = {}
        for source in SOURCES:
            rows = [v[method] for v in dev[source].values()]
            members = [m for r in rows for m in r["measured"]["members"]]
            source_rows[source] = dict(
                units=len(rows),
                members=len(members),
                quality_pp=100 * mean(r["measured"]["quality"] for r in rows),
                input=mean(r["measured"]["input"] for r in rows),
                group_wall_p50_p95_s=np.percentile(
                    [r["group_wall_seconds"] for r in rows], [50, 95]
                ).tolist(),
                reader_wall_p50_p95_ms=np.percentile(
                    [m["costs"]["reader_wall_ms"] for m in members], [50, 95]
                ).tolist(),
                material_tokens=mean(m["costs"]["reader_material_tokens"] for m in members),
                output_tokens=mean(m["output"] for m in members),
                mean_controller_ms=mean(m["costs"]["controller_wall_ms"] for m in members),
                first_pair_encodes=sum(
                    m["costs"].get("pair_counts", {}).get("first_encodes", 0) for m in members
                ),
                pair_hits=sum(m["costs"].get("pair_counts", {}).get("hits", 0) for m in members),
                pair_seconds=sum(
                    m["costs"].get("pair_counts", {}).get("pair_seconds", 0) for m in members
                ),
            )
        table[method] = dict(
            sources=source_rows,
            quality_pp=mean(x["quality_pp"] for x in source_rows.values()),
            input=mean(x["input"] for x in source_rows.values()),
        )
    return table


def group_uncertainty(rows, field, seed=111):
    """Resample native groups, retaining within-group roots and common outcomes."""
    rng = np.random.default_rng(seed)
    intervals, means = [], []
    by_source = {}
    for source in SOURCES:
        groups = defaultdict(list)
        for r in rows:
            if r["source"] == source:
                groups[r["group"]].append(r[field])
        if not groups:
            by_source[source] = dict(groups=0, observations=0)
            continue
        group_stats = np.array([[sum(x), len(x)] for x in groups.values()])
        samples = group_stats[rng.integers(0, len(groups), (5000, len(groups)))].sum(axis=1)
        boot = samples[:, 0] / samples[:, 1]
        point = group_stats[:, 0].sum() / group_stats[:, 1].sum()
        by_source[source] = dict(
            groups=len(groups),
            observations=int(group_stats[:, 1].sum()),
            point=point,
            ci95=np.percentile(boot, [2.5, 97.5]).tolist(),
        )
        means.append(point)
        intervals.append(boot)
    return dict(
        sources=by_source,
        macro=mean(means) if len(means) == len(SOURCES) else None,
        macro_ci95=np.percentile(np.mean(intervals, axis=0), [2.5, 97.5]).tolist()
        if len(intervals) == len(SOURCES)
        else None,
    )


def action_diagnostics(roots):
    beneficial_roots, nonpositive, levels = [], [], []
    for r in roots:
        if r["independent"] or not r["draws"]:
            continue
        a0 = r["outcomes"][str(r["anchor"])]
        p = np.exp(r["logp"])
        positive, bad = set(), set()
        measured = defaultdict(dict)
        for key, outcome in r["outcomes"].items():
            i = int(key)
            a = r["view"]["bindings"][i]
            if a["kind"] != "READ":
                continue
            (positive if outcome["utility"] > a0["utility"] else bad).add(i)
            measured[a["parameters"]["index"]][bool(a["parameters"].get("expand_context"))] = (
                outcome
            )
        group = dict(source=r["source"], group=r["group"], root=r["root_id"])
        if positive:
            beneficial_roots.append(dict(**group, p=p[r["anchor"]]))
        nonpositive.append(
            dict(**group, p=mean(p[i] / r["proposal"][i] if i in bad else 0.0 for i in r["draws"]))
        )
        for grain in measured.values():
            if set(grain) != {True, False}:
                continue
            levels.append(
                dict(
                    **group,
                    quality_pp=100 * (grain[True]["quality"] - grain[False]["quality"]),
                    input=grain[True]["input"] - grain[False]["input"],
                )
            )
    return dict(
        handoff_when_a_measured_read_helped=group_uncertainty(beneficial_roots, "p"),
        policy_mass_on_nonpositive_reads_iid_estimate=group_uncertainty(nonpositive, "p"),
        same_root_same_object_expansion=dict(
            pairs=len(levels),
            quality_pp=group_uncertainty(levels, "quality_pp"),
            input=group_uncertainty(levels, "input"),
        ),
    )


def mechanisms(roots):
    repeat_map = {r["root_id"].removesuffix("-independent"): r for r in roots if r["independent"]}
    early = defaultdict(list)
    suffix = []
    stopped = []
    grain = defaultdict(list)
    for r in roots:
        if r["independent"]:
            continue
        anchor = r["outcomes"][str(r["anchor"])]
        rep = repeat_map.get(r["root_id"])
        for idx, v in r["outcomes"].items():
            a = r["view"]["bindings"][int(idx)]
            if a["kind"] != "READ":
                continue
            delta = v["utility"] - anchor["utility"]
            qdelta = v["quality"] - anchor["quality"]
            stop = np.exp(r["logp"][r["anchor"]]).item()
            stopped.append(
                dict(
                    source=r["source"],
                    group=r["group"],
                    root=r["root_id"],
                    beneficial=delta > 0,
                    sampled_action_probability=np.exp(r["logp"][int(idx)]).item(),
                    stop_probability=stop,
                )
            )
            grain["expanded" if a["parameters"].get("expand_context") else "focus"].append(
                dict(delta_input=v["input"] - anchor["input"], delta_quality=qdelta)
            )
            if r["origin"] == "paired_early_cold":
                early[r["source"], r["task"], a["id"]].append(
                    dict(
                        round=r["round"],
                        utility=v["utility"],
                        quality=v["quality"],
                        advantage=delta,
                        trace=[m["trace"] for m in v["members"]],
                        group=r["group"],
                        p=np.exp(r["logp"][int(idx)]).item(),
                        receipts=[m["receipt"] for m in v["members"]],
                    )
                )
            if r["origin"] == "legal_suffix" and rep:
                repeated = rep["outcomes"][idx]
                suffix.append(
                    dict(
                        source=r["source"],
                        group=r["group"],
                        task=r["task"],
                        action=a["id"],
                        root=r["root_id"],
                        advantage=delta,
                        repeated_advantage=repeated["utility"]
                        - rep["outcomes"][str(r["anchor"])]["utility"],
                        quality_gain=qdelta,
                        repeated_quality_gain=repeated["quality"]
                        - rep["outcomes"][str(r["anchor"])]["quality"],
                    )
                )
    pairs = []
    for (source, task, aid), values in early.items():
        if len(values) != 2:
            continue
        left, right = sorted(values, key=lambda x: x["round"])
        pairs.append(
            dict(
                source=source,
                task=task,
                action=aid,
                group=left["group"],
                before=left,
                after=right,
                changed_continuation=left["trace"] != right["trace"],
                delta_utility=right["utility"] - left["utility"],
                delta_quality=right["quality"] - left["quality"],
            )
        )
    opportunities = {}
    for beneficial in (True, False):
        subset = [r for r in stopped if r["beneficial"] == beneficial]
        opportunities["positive" if beneficial else "nonpositive"] = dict(
            measured_actions=len(subset),
            native_groups=len({(r["source"], r["group"]) for r in subset}),
            mean_handoff_probability=mean(r["stop_probability"] for r in subset)
            if subset
            else None,
            mean_measured_read_probability=mean(r["sampled_action_probability"] for r in subset)
            if subset
            else None,
        )
    return dict(
        repeated_suffix=suffix,
        paired_early=pairs,
        measured_stop_opportunities=opportunities,
        grain_observed={
            k: dict(
                actions=len(v),
                mean_delta_input=mean(r["delta_input"] for r in v),
                mean_delta_quality=mean(r["delta_quality"] for r in v),
            )
            for k, v in grain.items()
        },
    )


def reconcile(folder):
    records = [read_gzip(p) for p in sorted((folder / "receipts").glob("*.json.gz"))]
    ids, intervals = set(), set()
    unresolved = []
    by_scope = defaultdict(Counter)
    for r in records:
        key = r["receipt_id"]
        scope = key.split("-")[0] + ("-repeat" if "-independent-" in key else "")
        tally = by_scope[scope]
        physical = r.get("actual_requests")
        if physical == 1:
            before, after = r["ledger_before"], r["ledger_after"]
            if after - before != 1 or before in intervals:
                raise ValueError("Overlapping or unclosed debit")
            intervals.add(before)
            tally["physical"] += 1
        if r.get("grade") is None:
            unresolved.append(key)
            continue
        rid = r["reader_result"]["response"]["id"]
        if rid in ids or physical != 1:
            raise ValueError("A physical repeat was credited twice")
        ids.add(rid)
        costs = r["costs"]
        tally["input_tokens"] += costs["reader_input_tokens"]
        tally["output_tokens"] += costs["reader_output_tokens"]
        tally["material_tokens"] += costs["reader_material_tokens"]
        tally["scored"] += 1
    if list((folder / "receipts").glob("*.inflight")):
        raise ValueError("Pending physical receipts")
    return dict(
        physical=sum(v["physical"] for v in by_scope.values()),
        distinct_provider_ids=len(ids),
        by_scope=by_scope,
        unresolved=unresolved,
        first_meter=min(intervals),
        last_meter=max(intervals) + 1,
        foreign_meter_increments=max(intervals) + 1 - min(intervals) - len(intervals),
    )


def quality_plot(output, table, contrasts, curve=None):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, (left, right) = plt.subplots(1, 2, figsize=(9.5, 3.9), layout="constrained")
    colors = {"B0": "#546573", "B1": "#d68524", "M": "#207454"}
    for method, v in table.items():
        left.scatter(v["input"], v["quality_pp"], s=60, c=colors[method])
        left.annotate(
            method, (v["input"], v["quality_pp"]), xytext=(6, 2), textcoords="offset points"
        )
    if curve:
        for method in ("B0", "B1", "M"):
            x, y = curve[method], table[method]
            left.plot(
                [x["input"], y["input"]],
                [x["quality_pp"], y["quality_pp"]],
                c=colors[method],
                alpha=0.75,
            )
            left.scatter(x["input"], x["quality_pp"], marker="s", c=colors[method])
        left.set_title("Square: 1024    Circle: 2048 material tokens", fontsize=9)
    left.margins(0.2)
    left.set(
        xlabel="Mean Reader input (tokens per member)",
        ylabel="Equal-source native quality (points)",
    )
    rows = [*contrasts["M-B0"]["per_source"].items(), ("Macro", contrasts["M-B0"])]
    for i, (_, v) in enumerate(rows):
        lo, hi = v["interval_pp"]
        right.plot([lo, hi], [i, i], c="#657374")
        right.scatter(v["quality_difference_pp"], i, c="#207454")
    right.axvline(0, c="#aaaaaa", lw=0.9)
    right.set(
        yticks=range(len(rows)),
        yticklabels=[k for k, _ in rows],
        xlabel="M minus B0 (points, paired 95% interval)",
    )
    fig.savefig(output, dpi=150)
    plt.close(fig)


def report(project):
    folder = project / "r3/stage-b"
    spec = read(folder / "registration.json")
    roots = [read_gzip(p) for p in sorted((folder / "roots").glob("*.json.gz"))]
    records = [read_gzip(p) for p in sorted((folder / "dev").glob("*.json.gz"))]
    dev = defaultdict(lambda: defaultdict(dict))
    if any(o.get("utility") is None for r in roots for o in r["outcomes"].values()):
        raise ValueError("Incomplete training branches")
    for j, r in enumerate(spec["dev"]):
        for m in ("B0", "B1", "M"):
            row = read_gzip(folder / "dev" / f"{m}-{j}.json.gz")
            if (
                any(r[k] != row[k] for k in ("source", "task", "group"))
                or row["measured"]["missingness"] != "complete"
            ):
                raise ValueError("Incomplete or mismatched native DEV unit")
            check_terminal(row["measured"], r["source"], folder / "receipts")
            dev[r["source"]][r["group"]][m] = row
    if len(records) != 144 or len(roots) != 120 or any(len(dev[s]) != 16 for s in SOURCES):
        raise ValueError("Stage-B cohort or repeat count differs")
    validated = check_roots(roots, folder)
    rounds = []
    for i in (1, 2):
        rows = [r for r in roots if r["round"] == i and not r["independent"]]
        repeats = [r for r in roots if r["round"] == i and r["independent"]]
        for source in SOURCES:
            subset = [r for r in rows if r["source"] == source]
            if len(subset) != 16 or len([r for r in repeats if r["source"] == source]) != 4:
                raise ValueError("Incorrect per-source allocation")
        rounds.append(
            dict(
                round=i,
                groups=len({(r["source"], r["group"]) for r in rows}),
                roots=len(rows),
                suffix=sum(r["origin"] == "legal_suffix" for r in rows),
                forced=sum(len(r["logp"]) == 1 for r in rows),
                repeat_roots=len(repeats),
                draws=sum(len(r["draws"]) for r in rows),
                outcomes=sum(len(r["outcomes"]) for r in rows),
                updates=read(project / f"r3/pi{i}/contract.json")["updates"],
            )
        )
    table = summary(dev)
    contrasts = {
        a + "-" + b: paired(dev, a, b) for a, b in (("M", "B0"), ("M", "B1"), ("B1", "B0"))
    }
    detail = mechanisms(roots)
    accounting = reconcile(folder)
    replay = read(folder / "checkpoint-replay.json")
    sensitivity = replay["acquired_semantics"]["pi2"]
    gates = dict(
        learned_semantic_sensitivity=sensitivity["mean_total_variation"]
        > max(1e-5, replay["max_abs_logp_error"]),
        suffix_replicated_positive=any(
            r["advantage"] > 0 and r["repeated_advantage"] > 0 for r in detail["repeated_suffix"]
        ),
        early_changed_improved=any(
            r["changed_continuation"] and r["delta_utility"] > 0 and r["delta_quality"] > 0
            for r in detail["paired_early"]
        ),
        cold_M_B1_positive=contrasts["M-B1"]["quality_difference_pp"] > 0,
    )
    curve = None
    if abs(contrasts["M-B0"]["input_ratio"] - 1) > 0.05:
        alternative = defaultdict(lambda: defaultdict(dict))
        for j, r in enumerate(spec["dev"]):
            for m in ("B0", "B1", "M"):
                measured = read_gzip(folder / "dev1024" / f"{m}-{j}.json.gz")
                if measured["budget"] != 1024 or measured["task"] != r["task"]:
                    raise ValueError("Cost-curve deployment identity differs")
                check_terminal(measured["measured"], r["source"], folder / "receipts")
                alternative[r["source"]][r["group"]][m] = measured
        curve = dict(
            table=summary(alternative),
            comparisons={
                a + "-" + b: paired(alternative, a, b) for a, b in (("M", "B0"), ("M", "B1"))
            },
        )
    result = dict(
        stage="B",
        cost_curve_1024=curve,
        table=table,
        comparisons=contrasts,
        wire_strata={k: same_wires(dev, *k.split("-")) for k in contrasts},
        rounds=rounds,
        mechanisms=detail,
        action_diagnostics=action_diagnostics(roots),
        early_group_effects=group_uncertainty(detail["paired_early"], "delta_utility"),
        repeat_suffix_effects=group_uncertainty(detail["repeated_suffix"], "repeated_advantage"),
        accounting=accounting,
        validated_measurements=validated,
        gates=gates,
        checkpoint_replay=replay,
        recall=read(folder / "recall-diagnostic.json")["sources"],
        within_primary_cost=abs(contrasts["M-B0"]["input_ratio"] - 1) <= 0.05,
        sampling_scope=(
            "one collection and fit seed, independent Reader repeats for registered training roots"
        ),
        sha_validation=False,
    )
    write_json(folder / "results.json", result)
    quality_plot(folder / "quality-cost.png", table, contrasts, curve["table"] if curve else None)
    return result
