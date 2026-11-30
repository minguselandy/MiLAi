"""Compare inherited versus freshly initialized value heads on identical warm feedback."""

from __future__ import annotations

import argparse
import fcntl
import time
from pathlib import Path

from milai_lab.runners.v13_phase import phase_directory, phase_unit
from report_memory_control_v13_deployment import paired_dev_contrast, summarize_run
from report_memory_control_v13_project_cost import aggregate
from report_memory_control_v13_r1_errors import report as stopping_report
from run_memory_control_v13_rounds import dispatch_development, fit, json_file, publish
from settle_memory_control_v13_round import invoke


def verify_starts(parent, seed, device):
    import torch

    from milai_lab.methods.pretrained_control import PretrainedControl

    started = time.monotonic()
    cuda = device.startswith("cuda")
    torch.manual_seed(seed)
    inherited = PretrainedControl.load(parent, device=device)
    cpu_state = torch.get_rng_state()
    cuda_state = torch.cuda.get_rng_state(device) if cuda else None
    torch.manual_seed(seed)
    fresh = PretrainedControl.load(parent, device=device, fresh_value_heads=True)
    rng_equal = torch.equal(cpu_state, torch.get_rng_state()) and (
        not cuda or torch.equal(cuda_state, torch.cuda.get_rng_state(device))
    )
    baseline, changed = inherited.state_dict(), fresh.state_dict()
    encoder = [key for key in baseline if not key.startswith("heads.")]
    if baseline.keys() != changed.keys() or not all(
        torch.equal(baseline[k], changed[k]) for k in encoder
    ):
        raise ValueError("A tensor outside the four value heads changed at initialization")
    heads = {k: v.detach().cpu().clone() for k, v in fresh.heads.state_dict().items()}
    differences = sum(not torch.equal(baseline["heads." + k], changed["heads." + k]) for k in heads)
    del inherited, fresh, baseline, changed
    cfg = json_file(parent / "controller.json")
    cfg.setdefault("history", False)
    torch.manual_seed(seed)
    constructed = PretrainedControl(**cfg, device=device)
    expected = constructed.heads.state_dict()
    if (
        not differences
        or not rng_equal
        or expected.keys() != heads.keys()
        or not all(torch.equal(v, expected[k].detach().cpu()) for k, v in heads.items())
    ):
        raise ValueError("The new head tensors or training RNG failed the initialization control")
    return dict(
        parent=str(parent),
        seed=seed,
        device=device,
        unchanged_encoder_tensors=len(encoder),
        fresh_head_tensors=len(heads),
        head_tensors_different_from_parent=differences,
        fresh_heads_equal_constructor=True,
        training_rng_equal_after_load=True,
        wall_seconds=time.monotonic() - started,
        new_reader_requests=0,
    )


def run(args):
    root = args.root.resolve()
    stage = root / "r1/head-initialization"
    parent = root / "staging/gte/s1/checkpoint"
    warm = root / "warm-11"
    weights = root / "weights/round-models"
    reference = weights / "a11-f11-warm-direct/checkpoint"
    original = json_file(reference.parent / "run.json")
    unit = json_file(root / "fits/a11-f11-cost-scale.json")
    recipe = json_file(root / "fits/a11-f11-recipe.json")
    cohort = json_file(root / "rosters/curve-2048.json")
    deployed = json_file(root / "r1/dev150-results.json")["deployments"]["DQ"]["arm"]
    evidence = root / "r1/policy-a11-f11-12000/aligned-stopping-results.json"
    observed = json_file(evidence)["DQ"]["signed_all"]
    if (
        original["status"] != "completed"
        or not original["reload_scores_equal"]
        or original["contract"]["parent"] != str(parent)
        or original["contract"].get("fresh_value_heads")
        or original["contract"]["input"] != str([warm / "packs"])
        or original["contract"]["supervision_mode"] != "direct"
        or json_file(parent.parent / "run.json")["contract"]["supervision_mode"] != "evidence"
    ):
        raise ValueError(
            "The reference must be the completed direct warm fit from the evidence initializer"
        )
    design = dict(
        reason="DQ overestimates quality gains under its own continuation. "
        "Compare the four inherited S1 heads with a fresh start on the same encoder and data.",
        trigger=str(evidence),
        observed_errors=observed,
        reference=str(reference),
        shared_parent=str(parent),
        warm_data=str(warm),
        fit_seed=11,
        source_role="TRAIN",
        changed="Use the constructor values of all four outcome heads on loading S1. "
        "Inherit the same reranker tensors and preserve the training RNG state in both arms.",
        epochs=original["contract"]["epochs"],
        per_fit_updates=original["optimizer_updates"],
        training_feedback=recipe["warm_feedback_calls"],
        additional_training_reader_calls=0,
        diagnostic_capture=str(root / "evidence-diagnostic"),
        additional_diagnostic_reader_calls=0,
        population=str(root / "rosters/curve-2048.json"),
        max_natural_reader_calls=2 * len(cohort["tasks"]),
        scope="Head initialization on the common 2k feedback. Fixed deployment penalty, "
        "balanced natural DEV windows, and a dedicated development readout.",
    )
    publish(stage / "design.json", design)
    if args.action == "register":
        if not (stage / "cpu-start.json").is_file():
            publish(stage / "cpu-start.json", verify_starts(parent, 11, "cpu"))
        return
    with (stage / ".owner.lock").open("a") as lease:
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if (stage / "results.json").is_file():
            return
        if not (stage / "cuda-start.json").is_file():
            with phase_unit(phase_directory(root), "evaluate"):
                publish(stage / "cuda-start.json", verify_starts(parent, 11, "cuda"))
        common = argparse.Namespace(
            root=root,
            weights=weights,
            warm=warm,
            fit_seed=11,
            recipe=recipe,
            cost_identity=unit["source"],
            cost_scale_report=root / recipe["cost_scale_report"],
        )
        inherited = fit(common, reference.parent.name, warm, parent, "direct", unit["scale"])
        fresh = fit(
            common,
            "r1-a11-f11-warm-direct-fresh-heads",
            warm,
            parent,
            "direct",
            unit["scale"],
            fresh_value_heads=True,
        )
        fitted = json_file(fresh.parent / "run.json")
        contract = dict(fitted["contract"])
        if contract.pop("fresh_value_heads", False) is not True or contract != original["contract"]:
            raise ValueError("Warm fits differ in more than the declared value-head initialization")
        if (
            fitted["roots"] != original["roots"]
            or fitted["optimizer_updates"] != original["optimizer_updates"]
        ):
            raise ValueError("Warm fit exposure or optimization schedule changed")
        checkpoints = {"inherited": inherited, "fresh-heads": fresh}
        arms = {}
        scores = {}
        for label, checkpoint in checkpoints.items():
            arm = dict(deployed, name=label, checkpoint=str(checkpoint))
            arms[label] = arm
            scores[label] = stage / (label + "-stopping.json")
            if not scores[label].is_file():
                with phase_unit(phase_directory(root), "evaluate"):
                    invoke(
                        "diagnose_memory_control_v13_evidence.py",
                        "--output",
                        root / "evidence-diagnostic",
                        "score",
                        "--checkpoint",
                        checkpoint,
                        "--device",
                        "cuda",
                        "--utility-lambda",
                        arm["utility_lambda"],
                        "--require-matched-continuation",
                        "--result",
                        scores[label],
                    )
            score = json_file(scores[label])
            if score["checkpoint"] != str(checkpoint) or not score["matched_continuation"]:
                raise ValueError(
                    "Stopping diagnostic is bound to another checkpoint or continuation"
                )
        observed_stopping = stopping_report(root / "evidence-diagnostic", scores)
        paths = dispatch_development(stage / "natural", cohort, arms, 11)
        deployments = {name: summarize_run(path) for name, path in paths.items()}
        contrast = paired_dev_contrast(deployments["fresh-heads"], deployments["inherited"], 5000)
        if not (stage / "project-reader-costs.json").exists():
            publish(stage / "project-reader-costs.json", aggregate(root))
        publish(
            stage / "results.json",
            dict(
                design=design,
                stopping=observed_stopping,
                deployments=deployments,
                fresh_minus_inherited=contrast,
                fits={key: str(path.parent / "run.json") for key, path in checkpoints.items()},
                actual_evaluation_calls=sum(d["actual_reader_calls"] for d in deployments.values()),
            ),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("register", "run"))
    parser.add_argument("--root", required=True, type=Path)
    run(parser.parse_args())
