"""Read the paid two-action development capture and summarize signed errors on common groups."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from diagnose_memory_control_v13_evidence import native_deltas, read_gzip, summarize_overreads
from milai_lab.datasets.memory_control_report import write_json


def observed_axis_replacement(rows, remaining_error):
    """Replace one predicted READ-minus-HANDOFF axis by its paid observation."""
    over = stopped = ties = 0
    regret = []
    for row in rows:
        truth = row["native_net_gap"]
        gap = truth + row[remaining_error]
        # These scores are reconstructed by subtracting error terms from measured gaps.
        # Treat machine-precision cancellation as a tie in the original legal menu.
        tied = abs(gap) <= 1e-12
        read = row["read_first_in_tie"] if tied else gap > 0
        ties += int(tied)
        over += int(read and truth < 0)
        stopped += int(not read and truth > 0)
        regret.append(max(0.0, truth) - read * truth)
    return dict(
        overreads=over,
        false_stops=stopped,
        reconstructed_ties=ties,
        finite_pair_regret_mean=float(np.mean(regret)),
    )


def initializer_alignment(rows):
    initial = np.array([r["s1_evidence_score_gap"] for r in rows])
    fitted = np.array([r["native_quality_gap"] + r["quality_gain_error"] for r in rows])
    correlation = None
    if len(rows) > 1 and np.std(initial) > 0 and np.std(fitted) > 0:
        correlation = float(np.corrcoef(initial, fitted)[0, 1])
    ties = [
        i
        for i, row in enumerate(rows)
        if row["native_quality_gap"] == 0 and row["native_net_gap"] < 0
    ]
    return dict(
        n=len(rows),
        mean_initial_evidence_gap=float(initial.mean()),
        mean_fitted_quality_gap=float(fitted.mean()),
        initial_positive=int(np.sum(initial > 0)),
        fitted_positive=int(np.sum(fitted > 0)),
        pearson_same_before=correlation,
        costly_observed_quality_ties=len(ties),
        initial_positive_on_costly_ties=int(np.sum(initial[ties] > 0)),
        fitted_positive_on_costly_ties=int(np.sum(fitted[ties] > 0)),
    )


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
    result["with_observed_quality_gap"] = observed_axis_replacement(
        rows, "cost_underestimate_contribution"
    )
    result["with_observed_relative_cost"] = observed_axis_replacement(rows, "quality_gain_error")
    cost_shortfall = [r["relative_cost_underestimate_tokens"] for r in rows]
    result["relative_total_cost_underestimate_tokens"] = dict(
        positive=sum(x > 0 for x in cost_shortfall),
        mean=float(np.mean(cost_shortfall)),
        p10_median_p90=np.quantile(cost_shortfall, [0.1, 0.5, 0.9]).tolist(),
    )
    if all("s1_evidence_score_gap" in r for r in rows):
        result["initializer_alignment"] = initializer_alignment(rows)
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


def report(directory, scores, initializer=None):
    model = None
    if initializer is not None:
        import torch

        from milai_lab.methods.pretrained_control import PretrainedControl

        declaration = json.loads((initializer.parent / "run.json").read_text())
        if (
            declaration["status"] != "completed"
            or declaration["contract"]["supervision_mode"] != "evidence"
            or declaration["contract"]["probe"]
        ):
            raise ValueError("Need a completed S1 parent for the initialization comparison")
        model = PretrainedControl.load(initializer, device="cpu").eval()
    continuation = json.loads((directory / "registration.json").read_text())["continuation"]
    labels = {}
    for path in sorted((directory / "pairs").glob("*.json.gz")):
        case = read_gzip(path)
        for index, state in enumerate(case["states"]):
            gaps = native_deltas(state["labels"], case["candidate"], 0.05, 1912.0)
            if "utility" in gaps:
                key = case["dataset"], case["native_group"], case["task_id"], index
                if key in labels:
                    raise ValueError("Duplicate before state in the capture")
                menu = [a["id"] for a in state["online"]["actions"]]
                gaps["read_first_in_tie"] = menu.index(case["candidate"]) < menu.index("handoff")
                if model is not None:
                    with torch.inference_mode():
                        quality, _ = model.score(state["online"])
                        gaps["s1_evidence_score_gap"] = float(
                            quality[menu.index(case["candidate"])].mean()
                            - quality[menu.index("handoff")].mean()
                        )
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
        if raw["measured_continuation"] != continuation:
            raise ValueError("Prediction readout belongs to a different measured continuation")
        rows = raw.get("pair_sampling_signal", raw)["rows"]
        seen = set()
        for r in rows:
            key = r["source"], r["native_group"], r["task_id"], r["before_index"]
            truth = labels[key]
            if key in seen or truth["utility"] != r["native_net_gap"]:
                raise ValueError("Scores and paid terminal measurements disagree")
            r["native_quality_gap"] = truth["quality"]
            if model is not None:
                r["s1_evidence_score_gap"] = truth["s1_evidence_score_gap"]
            r["read_first_in_tie"] = truth["read_first_in_tie"]
            r["relative_cost_underestimate_tokens"] = (
                r["cost_underestimate_contribution"] * raw["cost_scale"] / raw["utility_lambda"]
            )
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
        scope="Previously exposed two-action DEV states under the recorded frozen continuation",
        measured_continuation=continuation,
        uncertainty="5000 paired draws of native groups stratified by source; group mean",
        new_reader_requests=0,
        **(
            dict(
                initializer=str(initializer),
                initializer_scope="Same legal inputs. S1 gaps are weak-evidence head preferences, "
                "compared with fitted terminal quality gaps on identical actions.",
            )
            if model is not None
            else {}
        ),
        methods=stats,
        paired=differences,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument(
        "--score", nargs=2, action="append", metavar=("METHOD", "JSON"), required=True
    )
    parser.add_argument(
        "--initializer",
        type=Path,
        help="Optional read-only CPU S1 score on the same observed action pairs",
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    write_json(
        args.out,
        report(args.capture, {name: Path(path) for name, path in args.score}, args.initializer),
    )
