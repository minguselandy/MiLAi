"""Compare shared-head and independently fitted disagreement on paid, exposed DEV states."""

from __future__ import annotations

import argparse
import fcntl
import itertools
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

from diagnose_memory_control_v13_evidence import native_deltas, read_gzip
from milai_lab.runners.control_policy_iteration import model_utilities, sampler_priority
from milai_lab.runners.qrag_milai_env import ComparisonPack
from milai_lab.runners.v13_phase import phase_directory, phase_unit
from repeat_memory_control_v13_finalists import evidence_fit
from run_memory_control_v13_rounds import fit, json_file, publish


def coverage(scores, regrets, slots):
    """Compare positive-score coverage and equal-budget coverage, averaging cutoff ties."""
    positive = scores > 0
    if slots:
        cutoff = np.sort(scores)[-slots]
        above, tied = scores > cutoff, scores == cutoff
        weights = above + tied * ((slots - int(above.sum())) / int(tied.sum()))
    else:
        weights = np.zeros(len(scores))
    total = float(regrets.sum())
    wrong = regrets > 0
    return dict(
        states=len(scores),
        anchor_errors=int(wrong.sum()),
        positive_states=int(positive.sum()),
        anchor_errors_flagged=int((wrong & positive).sum()),
        fraction_anchor_regret_flagged=float(regrets[positive].sum()) / total if total else None,
        equal_slots=slots,
        expected_errors_at_equal_slots=float(weights @ wrong),
        expected_regret_fraction_at_equal_slots=float(weights @ regrets) / total if total else None,
    )


def priority(gaps):
    # The live structured heuristic depends only on within-pair utility differences.
    pair = ("read", "handoff")
    menu = {"actions": [{"id": action} for action in pair]}
    pack = ComparisonPack(pair, (pair,), ())
    return np.asarray(
        [
            sampler_priority("structured", np.stack([row, np.zeros_like(row)]), menu, pack, 1)
            for row in gaps
        ]
    )


def read_capture(root):
    capture = root / "evidence-diagnostic"
    saved = json_file(capture / "warm-11-sampler-signal-cuda.json")
    registration = json_file(capture / "registration.json")
    if registration["role"] != "TUNE_diagnostic" or not saved["matched_continuation"]:
        raise ValueError("Expected the exposed, continuation-matched warm diagnostic")
    rows = saved["pair_sampling_signal"]["rows"]
    states, packs = [], {}
    for row in rows:
        task = row["task_id"]
        if task not in packs:
            packs[task] = read_gzip(capture / "pairs" / f"{task}.json.gz")
        pack = packs[task]
        before = pack["states"][row["before_index"]]
        delta = native_deltas(
            before["labels"], pack["candidate"], saved["utility_lambda"], saved["cost_scale"]
        )
        if (
            pack["split_role"] != "dev"
            or pack["native_group"] != row["native_group"]
            or pack["dataset"] != row["source"]
            or pack["candidate"] != row["read_action"]
            or not np.isclose(row["native_net_gap"], delta["utility"])
        ):
            raise ValueError("Diagnostic state or paid target differs from the seed-11 readout")
        states.append(before["online"])
    return saved, rows, states


def signal_report(rows, shared, independent=None):
    regrets = np.asarray([row["finite_pair_regret"] for row in rows])
    scores = {"shared_four": priority(shared)}
    for columns in itertools.combinations(range(shared.shape[1]), 3):
        scores["shared_" + "".join(map(str, columns))] = priority(shared[:, columns])
    if independent is not None:
        scores["independent_three"] = priority(independent)
    slots = int(np.count_nonzero(scores["shared_four"] > 0))
    by_signal = {name: coverage(values, regrets, slots) for name, values in scores.items()}
    by_source = {}
    for source in sorted({row["source"] for row in rows}):
        mask = np.asarray([row["source"] == source for row in rows])
        local_slots = int(np.count_nonzero(scores["shared_four"][mask] > 0))
        by_source[source] = {
            k: coverage(v[mask], regrets[mask], local_slots) for k, v in scores.items()
        }
    result = dict(pooled=by_signal, by_source=by_source)
    if independent is not None:
        groups = defaultdict(lambda: defaultdict(list))
        for index, row in enumerate(rows):
            groups[row["source"]][row["native_group"]].append(index)
        rng = np.random.default_rng(20261128)
        draws = []
        for _ in range(5000):
            indices = []
            for native in groups.values():
                units = list(native.values())
                for i in rng.integers(len(units), size=len(units)):
                    indices.extend(units[i])
            costs = regrets[indices]
            if not costs.sum():
                continue
            shared_fraction, independent_fraction = (
                coverage(scores[m][indices], costs, min(slots, len(indices)))[
                    "expected_regret_fraction_at_equal_slots"
                ]
                for m in ("shared_four", "independent_three")
            )
            draws.append(independent_fraction - shared_fraction)
        result["paired_equal_slot_regret_difference"] = dict(
            delta=by_signal["independent_three"]["expected_regret_fraction_at_equal_slots"]
            - by_signal["shared_four"]["expected_regret_fraction_at_equal_slots"]
            if regrets.sum()
            else None,
            interval_95=np.quantile(draws, [0.025, 0.975]).tolist() if draws else None,
            defined_draws=len(draws),
            draws=5000,
            seed=20261128,
            grouping="Native groups within source, fixed actors and probe allowance.",
        )
    return result


def run(args):
    root = args.root.resolve()
    scope = root / "r1/independent-warm-disagreement"
    scope.mkdir(parents=True, exist_ok=True)
    saved, rows, states = read_capture(root)
    shared = np.asarray([row["head_net_gaps"] for row in rows])
    original = priority(shared)
    if not np.array_equal(original > 0, [row["numerator"] > 0 for row in rows]):
        raise ValueError("Read-only replay differs from the original structured sampler")
    recipe = json_file(root / "fits/a11-f11-recipe.json")
    unit = json_file(root / "fits/a11-f11-cost-scale.json")
    design = dict(
        objective="paired",
        fit_seeds=[11, 29, 47],
        shared_warm=str(root / "warm-11"),
        anchor=str(root / "evidence-diagnostic/warm-11-sampler-signal-cuda.json"),
        source="previously exposed native DEV diagnostic",
        reader_calls=0,
        primary="Fraction of the original seed-11 actor's measured regret covered at the "
        "same number of probes. Each member averages its own four heads. Cutoff ties share "
        "remaining slots equally. Report all-positive coverage and all shared-head triples.",
        training="Fit only missing paired warm actors on the original 2k feedback. Retain "
        "them at the normal final-fit paths. No TRAIN choices use diagnostic identities.",
    )
    publish(scope / "design.json", design)
    publish(scope / "shared-head-controls.json", signal_report(rows, shared))
    if args.action == "register":
        return
    from milai_lab.methods.pretrained_control import PretrainedControl

    with (scope / ".owner.lock").open("a") as owner:
        fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if (scope / "results.json").is_file():
            return
        anchors, members, costs = {}, [], {}
        for seed in design["fit_seeds"]:
            initial = root / "staging/gte/s1/checkpoint"
            parent = initial if seed == 11 else evidence_fit(root, initial, seed, reuse_only=True)
            conf = argparse.Namespace(
                root=root,
                weights=root / "weights/round-models",
                warm=root / "warm-11",
                fit_seed=seed,
                recipe=recipe,
                cost_identity=unit["source"],
                cost_scale_report=root / recipe["cost_scale_report"],
            )
            actor = fit(
                conf, f"a11-f{seed}-warm-paired", conf.warm, parent, "paired", unit["scale"]
            )
            info = json_file(actor.parent / "run.json")
            if (
                info["contract"]["target"] != saved["fit_target"]
                or unit["scale"] != saved["cost_scale"]
            ):
                raise ValueError("Warm actor target differs from paid diagnostic")
            if seed == 11 and actor.resolve() != Path(saved["checkpoint"]).resolve():
                raise ValueError("Expected the registered seed-11 anchor")
            with phase_unit(phase_directory(root), "evaluate"):
                start = time.monotonic()
                model = PretrainedControl.load(actor, device="cuda").eval()
                ready = time.monotonic()
                gaps = []
                for state, row in zip(states, rows, strict=True):
                    values = model_utilities(model, state, saved["utility_lambda"])
                    ids = [a["id"] for a in state["actions"]]
                    gaps.append(
                        values[ids.index(row["read_action"])] - values[ids.index("handoff")]
                    )
                gaps = np.asarray(gaps)
                costs[str(seed)] = dict(
                    checkpoint=str(actor),
                    fit_run=str(actor.parent / "run.json"),
                    published_fit_seconds=info["wall_seconds"],
                    optimizer_updates=info["optimizer_updates"],
                    warm_root_exposures=info["roots"],
                    load_seconds=ready - start,
                    scoring_seconds=time.monotonic() - ready,
                    forward_counters=dict(model.counters),
                )
                del model
            members.append(gaps.mean(axis=1))
            if seed == 11:
                anchors = dict(
                    max_abs_gap_change=float(np.max(np.abs(gaps - shared))),
                    positives_changed=int(np.count_nonzero((priority(gaps) > 0) != (original > 0))),
                )
                shared = gaps
        means = np.asarray(members).T
        publish(
            scope / "results.json",
            dict(
                design=design,
                costs=costs,
                seed11_repeat=anchors,
                **signal_report(rows, shared, means),
                states=[
                    dict(
                        task_id=row["task_id"],
                        before_index=row["before_index"],
                        source=row["source"],
                        native_group=row["native_group"],
                        anchor_regret=row["finite_pair_regret"],
                        native_gap=row["native_net_gap"],
                        shared_head_gaps=heads.tolist(),
                        seed_mean_gaps=vals.tolist(),
                    )
                    for row, heads, vals in zip(rows, shared, means, strict=True)
                ],
            ),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("register", "run"))
    parser.add_argument("--root", required=True, type=Path)
    run(parser.parse_args())
