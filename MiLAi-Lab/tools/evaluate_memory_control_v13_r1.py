"""Evaluate the fixed 6k arms in source-matched, balanced DEV windows, then report costs."""

from __future__ import annotations

import argparse
from pathlib import Path

from dispatch_memory_control_v13 import dispatch, order_contract, schedule
from milai_lab.datasets.memory_control_report import write_json
from report_memory_control_v13_curves import point
from report_memory_control_v13_deployment import paired_dev_contrast, summarize_run
from report_memory_control_v13_project_cost import aggregate
from run_memory_control_v13_rounds import MECHANISM_POOL, OBJECTIVES, exposure, json_file, publish


def register(args):
    root = args.root
    roster = json_file(root / "rosters/curve-2048.json")
    groups = {(t["dataset"], t["native_group"]) for t in roster["tasks"]}
    if (
        roster["role"],
        roster["v13_role"],
        len(roster["tasks"]),
        len(groups),
        roster["material_budget"],
    ) != ("dev", "curve", 150, 54, 2048):
        raise ValueError("Expected the natural DEV150/54 roster")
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
        or json_file(qr / "training.json")["calls"] != 6000
        or not (train / "resume-6000.pt").is_file()
    ):
        raise ValueError("Expected the verified QR actor and complete 6k optimizer state")
    arms = {
        "QR": dict(common, name="QR", policy="qrag_milai", checkpoint=str(qr), feedback_calls=6000)
    }
    tag = f"a{args.seed}-f{args.seed}"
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
        arms[method] = dict(
            common, name=method, policy="pretrained_checkpoint", checkpoint=str(fit / "checkpoint")
        )
    for name, family in (("B1", "rule"), ("Frozen-GTE", "gte-batch8")):
        selected = json_file(root / "baselines" / f"{family}-selection.json")["selected"]
        arms[name] = dict(json_file(root / "baseline-arms" / f"{selected}.json"), name=name)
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
            reader_seed=roster["seed"],
            source_roles="TRAIN outcome fits, exposed DEV selection, fresh reserved",
        ),
    )
    publish(args.registration / "dispatch-schedule.json", schedule(order, len(roster["tasks"])))


def readout(args):
    root = args.root
    rows = {}
    usage = {}
    for method in ("QR", *OBJECTIVES, "B1", "Frozen-GTE"):
        out = args.runs / method
        rows[method] = summarize_run(out)
        if args.scored_objects == 8 and method not in {"B1", "Frozen-GTE"}:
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
    contrasts = {
        (a + "_minus_" + b): paired_dev_contrast(rows[a], rows[b], 5000)
        for a, b in (
            ("PQ-U", "DQ"),
            ("TIE-U", "PQ-U"),
            ("NET-U", "TIE-U"),
            ("PQ-A", "PQ-U"),
            *((a, b) for a in ("QR", *OBJECTIVES) for b in ("B1", "Frozen-GTE")),
        )
    }
    write_json(
        args.runs.parent / "dev150-results.json",
        dict(
            deployments=rows,
            usage=usage,
            contrasts=contrasts,
            scored_objects=args.scored_objects,
            protocol="original_fixed_pool"
            if args.scored_objects == 8
            else "frozen_candidate_transfer",
        ),
    )
    write_json(args.runs.parent / "project-reader-costs.json", aggregate(root))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--window", type=int, default=16)
    parser.add_argument("--device", default="cuda")
    parser.add_argument("--scored-objects", type=int, choices=(8, 16, 32), default=8)
    parser.add_argument("--limit-windows", type=int)
    args = parser.parse_args()
    args.root = args.root.resolve()
    output = args.root / "r1"
    if args.scored_objects != 8:
        output = output / f"candidate-transfer-{args.scored_objects}"
    args.registration = output / "dev150-registration"
    args.runs = output / "dev150"
    register(args)
    if dispatch(args, expected_role="curve")["status"] == "COMPLETED":
        readout(args)
