"""Read the paid two-action development capture and summarize signed errors on common groups."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from diagnose_memory_control_v13_evidence import native_deltas, read_gzip, summarize_overreads
from milai_lab.datasets.memory_control_report import write_json


def summary(rows):
    over = [r for r in rows if r["native_net_gap"] < 0 and r["prefers_read"]]
    errors = [r for r in rows if r["finite_pair_regret"] > 0]
    ties = [r for r in over if r["native_quality_gap"] == 0]
    result = dict(
        before=len(rows),
        groups=len({(r["source"], r["native_group"]) for r in rows}),
        profitable_read=sum(r["native_net_gap"] > 0 for r in rows),
        profitable_handoff=sum(r["native_net_gap"] < 0 for r in rows),
        false_stops=sum(r["native_net_gap"] > 0 and not r["prefers_read"] for r in rows),
        overreads=len(over),
        observed_quality_tie_costlier_overreads=len(ties),
        signed_all=summarize_overreads(rows),
        signed_overread=summarize_overreads(over),
        regret_mean=float(np.mean([r["finite_pair_regret"] for r in rows])),
    )
    if all("numerator" in r for r in rows):
        result["sampler"] = dict(
            positive_errors=sum(r["numerator"] > 0 for r in errors),
            total_errors=len(errors),
            positive_tie_costlier_errors=sum(r["numerator"] > 0 for r in ties),
            all_heads_wrong=sum(
                all(h * r["native_net_gap"] < 0 for h in r["head_net_gaps"]) for r in errors
            ),
            regret_total=sum(r["finite_pair_regret"] for r in errors),
            regret_flagged=sum(r["finite_pair_regret"] for r in errors if r["numerator"] > 0),
        )
    if errors:
        worst = max(errors, key=lambda r: r["finite_pair_regret"])
        result["largest_measured_local_regret"] = {
            k: worst[k]
            for k in (
                "source",
                "native_group",
                "task_id",
                "before_index",
                "prefers_read",
                "native_net_gap",
                "native_quality_gap",
                "net_gain_error",
                "quality_gain_error",
                "cost_underestimate_contribution",
                "finite_pair_regret",
            )
        }
    return result


def report(directory, scores):
    labels = {}
    for path in sorted((directory / "pairs").glob("*.json.gz")):
        case = read_gzip(path)
        for index, state in enumerate(case["states"]):
            gaps = native_deltas(state["labels"], case["candidate"], 0.05, 1912.0)
            if "utility" in gaps:
                key = case["dataset"], case["native_group"], case["task_id"], index
                if key in labels:
                    raise ValueError("Duplicate before state in the capture")
                labels[key] = gaps
    groups = sorted({(s, g) for s, g, _, _ in labels})
    source_groups = {}
    for i, (s, _) in enumerate(groups):
        source_groups.setdefault(s, []).append(i)
    rng = np.random.default_rng(20261128)
    draws = np.concatenate(
        [rng.choice(v, size=(5000, len(v))) for v in source_groups.values()], axis=1
    )
    stats, matrices = {}, {}
    metrics = [
        "net_gain_error",
        "quality_gain_error",
        "cost_underestimate_contribution",
        "finite_pair_regret",
    ]
    for name, path in scores.items():
        raw = json.loads(path.read_text())
        if raw["utility_lambda"] != 0.05 or raw["cost_scale"] != 1912.0:
            raise ValueError("Incompatible utility scale")
        rows = raw.get("pair_sampling_signal", raw)["rows"]
        seen = set()
        for r in rows:
            key = r["source"], r["native_group"], r["task_id"], r["before_index"]
            truth = labels[key]
            if key in seen or truth["utility"] != r["native_net_gap"]:
                raise ValueError("Scores and paid terminal measurements disagree")
            r["native_quality_gap"] = truth["quality"]
            seen.add(key)
        if seen != labels.keys():
            raise ValueError("Score files do not cover the same observed states")
        matrix = np.asarray(
            [
                [
                    np.mean([r[m] for r in rows if (r["source"], r["native_group"]) == group])
                    for m in metrics
                ]
                for group in groups
            ]
        )
        matrices[name] = matrix
        stats[name] = dict(
            summary(rows),
            by_source={s: summary([r for r in rows if r["source"] == s]) for s in source_groups},
            scores=str(path),
            matched_continuation=raw["matched_continuation"],
            group_mean_interval95=dict(
                zip(
                    metrics,
                    np.quantile(matrix[draws].mean(axis=1), [0.025, 0.975], axis=0).T.tolist(),
                    strict=True,
                )
            ),
        )
    differences = {}
    names = list(scores)
    for i, name in enumerate(names):
        for base in names[:i]:
            delta = matrices[name] - matrices[base]
            ci = np.quantile(delta[draws].mean(axis=1), [0.025, 0.975], axis=0).T
            differences[f"{name}_minus_{base}"] = {
                m: dict(mean=float(v), interval95=limits)
                for m, v, limits in zip(metrics, delta.mean(axis=0), ci.tolist(), strict=True)
            }
    return dict(
        scope="Previously exposed two-action DEV states, fixed pi0 continuation",
        uncertainty="5000 paired draws of native groups stratified by source; group mean",
        new_reader_requests=0,
        methods=stats,
        paired=differences,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument(
        "--score", nargs=2, action="append", metavar=("METHOD", "JSON"), required=True
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    write_json(args.out, report(args.capture, {name: Path(path) for name, path in args.score}))
