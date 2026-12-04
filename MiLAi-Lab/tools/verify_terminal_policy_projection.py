#!/usr/bin/env python3
"""Finite synthetic memory-choice microbenchmark, NOT MiLAi task evidence.

Eight actions refer to four exact terminal request classes. Each physical
synthetic feedback draw is a Bernoulli outcome from a known class probability.
All measured arms use the SAME draws: the unpooled estimators split them among
aliases; the pooled estimator averages the four draws for each class. There are
no network requests, model APIs, real benchmark examples, or Reader receipts.
NumPy Adam actually updates a linear controller and evaluates unseen synthetic
states. This verifies math and trainability only; it cannot establish benefits
on MuSiQue, QASPER, PersonaMem, or the existing neural encoder.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np

LAB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB_ROOT / "src"))
from milai_lab.methods.terminal_policy_projection import project_policy


def softmax(logits: np.ndarray) -> np.ndarray:
    values = np.exp(logits - logits.max(axis=-1, keepdims=True))
    return values / values.sum(axis=-1, keepdims=True)


def policy(features: np.ndarray, base_logits: np.ndarray, weights: np.ndarray) -> np.ndarray:
    return softmax(base_logits + np.einsum("nad,d->na", features, weights))


def mean_kl(q: np.ndarray, p: np.ndarray) -> float:
    return float(np.mean(np.sum(q * (np.log(q) - np.log(p)), axis=-1)))


def projection_loss_gradient(
    features: np.ndarray, base_logits: np.ndarray, weights: np.ndarray, target: np.ndarray,
) -> tuple[float, np.ndarray]:
    probabilities = policy(features, base_logits, weights)
    loss = float(-np.mean(np.sum(target * np.log(probabilities), axis=-1)))
    gradient = np.einsum("na,nad->d", probabilities - target, features) / len(features)
    return loss, gradient


def direct_loss_gradient(
    features: np.ndarray, base_logits: np.ndarray, weights: np.ndarray,
    reference: np.ndarray, estimates: np.ndarray, beta: float,
) -> tuple[float, np.ndarray]:
    probabilities = policy(features, base_logits, weights)
    log_ratio = np.log(probabilities) - np.log(reference)
    effective = estimates - beta * log_ratio
    centered = effective - np.sum(probabilities * effective, axis=-1, keepdims=True)
    # Negative expected estimated utility plus the KL regularizer.
    loss = float(-np.mean(np.sum(probabilities * estimates, axis=-1))
                 + beta * mean_kl(probabilities, reference))
    gradient = -np.einsum("na,nad->d", probabilities * centered, features) / len(features)
    return loss, gradient


def fit(
    features: np.ndarray, base_logits: np.ndarray, reference: np.ndarray,
    estimates: np.ndarray, target: np.ndarray | None,
    *, steps: int, beta: float, kl_cap: float, learning_rate: float = 0.01,
) -> dict:
    """Adam with TRAIN mean-KL backtracking, shared by all fitted arms.

    This fitted mean-KL gate differs from the projector's per-state constraint;
    maximum state KL is therefore also reported. No test result chooses steps.
    """
    weights = np.zeros(features.shape[-1], dtype=np.float64)
    first_moment, second_moment = np.zeros_like(weights), np.zeros_like(weights)
    initial_hash = hashlib.sha256(weights.tobytes()).hexdigest()
    accepted, rejected, trace = 0, 0, []
    for step in range(1, steps + 1):
        if target is None:
            loss, gradient = direct_loss_gradient(features, base_logits, weights, reference, estimates, beta)
        else:
            loss, gradient = projection_loss_gradient(features, base_logits, weights, target)
        gradient_norm = float(np.linalg.norm(gradient))
        clipped = gradient / max(1.0, gradient_norm)
        next_m = 0.9 * first_moment + 0.1 * clipped
        next_v = 0.999 * second_moment + 0.001 * clipped * clipped
        # Bias correction uses accepted updates, so rejected steps do not age Adam.
        update_index = accepted + 1
        direction = (next_m / (1 - 0.9 ** update_index)) / (
            np.sqrt(next_v / (1 - 0.999 ** update_index)) + 1e-8)
        did_update = False
        for backtrack in range(16):
            proposal = weights - learning_rate * (0.5 ** backtrack) * direction
            trial_policy = policy(features, base_logits, proposal)
            if mean_kl(trial_policy, reference) <= kl_cap + 1e-12:
                weights, first_moment, second_moment = proposal, next_m, next_v
                accepted += 1
                did_update = True
                break
        if not did_update:
            rejected += 1
        if step == 1 or step % 50 == 0 or step == steps:
            actual_policy = policy(features, base_logits, weights)
            trace.append({"step": step, "loss_before_step": loss,
                          "gradient_norm_before_step": gradient_norm,
                          "accepted_updates": accepted,
                          "rejected_updates": rejected,
                          "train_mean_kl_to_reference": mean_kl(actual_policy, reference)})
    return {"weights": weights, "trace": trace, "accepted_updates": accepted,
            "rejected_updates": rejected, "initial_checkpoint_sha256": initial_hash,
            "checkpoint_sha256": hashlib.sha256(weights.tobytes()).hexdigest(),
            "parameter_l2_change": float(np.linalg.norm(weights))}


def make_states(rng: np.random.Generator, count: int, truth_weights: np.ndarray,
                base_weights: np.ndarray) -> dict:
    # Repeated class features deliberately make aliases indistinguishable to the
    # controller. This controlled representation is an explicit limitation.
    class_features = rng.normal(size=(count, 4, len(truth_weights)))
    class_features /= np.sqrt(len(truth_weights))
    class_logits = np.einsum("ncd,d->nc", class_features, truth_weights)
    true_success = 1.0 / (1.0 + np.exp(-class_logits))
    class_cost = rng.uniform(0.05, 0.25, size=(count, 4))
    features = np.repeat(class_features, 2, axis=1)
    costs = np.repeat(class_cost, 2, axis=1)
    truth = np.repeat(true_success, 2, axis=1) - 0.05 * costs
    base_logits = np.einsum("nad,d->na", features, base_weights)
    return {"features": features, "base_logits": base_logits,
            "reference": softmax(base_logits), "true_success": true_success,
            "costs": costs, "truth": truth}


def targets(reference: np.ndarray, estimates: np.ndarray, beta: float, cap: float) -> np.ndarray:
    return np.stack([project_policy(p, q, list(range(len(p))), beta=beta, kl_cap=cap).target
                     for p, q in zip(reference, estimates)])


def evaluate(probabilities: np.ndarray, state: dict) -> dict:
    reference = state["reference"]
    divergences = np.sum(probabilities * (np.log(probabilities) - np.log(reference)), axis=-1)
    return {"exact_expected_utility": float(np.mean(np.sum(probabilities * state["truth"], axis=-1))),
            "gain_over_frozen_reference": float(np.mean(np.sum((probabilities - reference) * state["truth"], axis=-1))),
            "mean_kl_to_reference": float(np.mean(divergences)),
            "max_state_kl_to_reference": float(np.max(divergences))}


def one_seed(seed: int, train_count: int, test_count: int, steps: int) -> dict:
    rng = np.random.default_rng(seed)
    truth_weights = rng.normal(size=6)
    base_weights = 0.35 * truth_weights + 0.2 * rng.normal(size=6)
    train = make_states(rng, train_count, truth_weights, base_weights)
    test = make_states(rng, test_count, truth_weights, base_weights)
    # Same 4 Bernoulli draws per class: 4 classes * 4 draws = 16 per state.
    draws = (rng.random(size=(train_count, 4, 4)) < train["true_success"][..., None]).astype(float)
    unpooled = draws.reshape(train_count, 4, 2, 2).mean(axis=-1).reshape(train_count, 8)
    pooled = np.repeat(draws.mean(axis=-1), 2, axis=1)
    unpooled -= 0.05 * train["costs"]
    pooled -= 0.05 * train["costs"]
    beta, cap = 0.05, 0.02
    target_unpooled = targets(train["reference"], unpooled, beta, cap)
    target_pooled = targets(train["reference"], pooled, beta, cap)
    target_oracle = targets(train["reference"], train["truth"], beta, cap)
    arms = {
        "direct_noisy_advantage": (unpooled, None),
        "projection_without_pool": (unpooled, target_unpooled),
        "projection_with_exact_pool": (pooled, target_pooled),
        "oracle_projection_fitted": (train["truth"], target_oracle),
    }
    results = {}
    for name, (estimate, target) in arms.items():
        run = fit(train["features"], train["base_logits"], train["reference"],
                  estimate, target, steps=steps, beta=beta, kl_cap=cap)
        train_policy = policy(train["features"], train["base_logits"], run["weights"])
        test_policy = policy(test["features"], test["base_logits"], run["weights"])
        weights = run.pop("weights")
        run["weights"] = weights.tolist()
        run["train"] = evaluate(train_policy, train)
        run["unseen_synthetic_test"] = evaluate(test_policy, test)
        if target is not None:
            run["train_target_kl_before"] = mean_kl(target, train["reference"])
            run["train_target_kl_after"] = mean_kl(target, train_policy)
            run["train_unfitted_target"] = evaluate(target, train)
        results[name] = run
    test_oracle = targets(test["reference"], test["truth"], beta, cap)
    alias_gap_unpooled = np.abs(unpooled[:, 0::2] - unpooled[:, 1::2])
    alias_gap_pooled = np.abs(pooled[:, 0::2] - pooled[:, 1::2])
    return {
        "seed": seed, "train_states": train_count, "test_states": test_count,
        "synthetic_feedback_draws_shared_by_all_measured_arms": train_count * 16,
        "real_reader_calls": 0, "provider_request_ids": [],
        "alias_artifact": {
            "mean_abs_alias_utility_gap_without_pool": float(alias_gap_unpooled.mean()),
            "mean_abs_alias_utility_gap_with_pool": float(alias_gap_pooled.mean()),
            "alias_pairs_with_spurious_nonzero_gap_without_pool": int(np.count_nonzero(alias_gap_unpooled)),
        },
        "frozen_reference_test": evaluate(test["reference"], test),
        "oracle_nonparametric_test": evaluate(test_oracle, test),
        "arms": results,
    }


def run_experiment(seeds: list[int], train_count: int = 256, test_count: int = 512,
                   steps: int = 400) -> dict:
    started = time.monotonic()
    runs = [one_seed(seed, train_count, test_count, steps) for seed in seeds]
    summaries = {}
    for name in runs[0]["arms"]:
        values = [run["arms"][name]["unseen_synthetic_test"]["gain_over_frozen_reference"] for run in runs]
        summaries[name] = {"mean_unseen_synthetic_gain": float(np.mean(values)),
                           "seed_std": float(np.std(values, ddof=1)) if len(values) > 1 else None,
                           "per_seed_gain": values,
                           "total_accepted_optimizer_updates": sum(run["arms"][name]["accepted_updates"] for run in runs)}
    pool_minus_unpool = [run["arms"]["projection_with_exact_pool"]["unseen_synthetic_test"]["gain_over_frozen_reference"]
                        - run["arms"]["projection_without_pool"]["unseen_synthetic_test"]["gain_over_frozen_reference"]
                        for run in runs]
    tiny = project_policy([0.5, 0.5], [0.0, 1e-6], [0, 1])
    return {
        "evidence_level": "synthetic_controlled_microbenchmark_only",
        "not_real_milai_benchmark": True, "real_reader_calls": 0,
        "training_algorithm": "NumPy Adam linear residual controller; fixed 400-step default; TRAIN mean-KL backtracking",
        "feedback_source": "known finite synthetic Bernoulli distribution, shared primitive draws",
        "configuration": {"seeds": seeds, "train_states_per_seed": train_count,
                          "test_states_per_seed": test_count, "steps_per_arm": steps,
                          "beta": 0.05, "per_state_target_kl_cap": 0.02,
                          "fitted_train_mean_kl_cap": 0.02, "actions": 8,
                          "terminal_classes": 4, "linear_parameters": 6,
                          "measurement_panel": "all actions; partial panels separately unit-tested"},
        "tiny_gap_check": {"utility_gap": 1e-6, "target_kl": tiny.kl,
                           "eta": tiny.eta, "hard_cap_saturated": tiny.kl > 0.019},
        "summary": summaries,
        "paired_pool_minus_unpool_unseen_gain": pool_minus_unpool,
        "paired_mean_pool_minus_unpool_unseen_gain": float(np.mean(pool_minus_unpool)),
        "limitations": [
            "Synthetic features encode exact terminal aliases; real Host/Reader equivalence is not established here.",
            "Known-quality Bernoulli feedback is simpler than native QA scoring and multi-step memory control.",
            "All arms fit a six-parameter linear controller; this does not validate the actual neural encoder.",
            "Five seeds describe variability and do not establish general real-task or statistical superiority.",
            "Oracle uses inaccessible exact utilities and is a reference, not a deployable baseline.",
            "Projection targets obey per-state KL; fitted models only enforce TRAIN average KL and can exceed the state cap.",
            "Unpooled noise may cancel in linear gradients; no success is assumed and negative paired results are retained.",
            "Identical alias features make the direct objective implicitly average alias feedback; it is a strong useful control, not an estimator that must lose to pooling."
        ],
        "runs": runs, "wall_seconds": time.monotonic() - started,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seeds", type=int, nargs="+", default=[13, 29, 47, 71, 101])
    parser.add_argument("--train-states", type=int, default=256)
    parser.add_argument("--test-states", type=int, default=512)
    parser.add_argument("--steps", type=int, default=400)
    args = parser.parse_args()
    if not args.seeds or len(set(args.seeds)) != len(args.seeds):
        parser.error("provide distinct independent seeds")
    if min(args.train_states, args.test_states, args.steps) <= 0:
        parser.error("counts and steps must be positive")
    report = run_experiment(args.seeds, args.train_states, args.test_states, args.steps)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output.resolve()), "evidence_level": report["evidence_level"],
                      "summary": report["summary"], "wall_seconds": report["wall_seconds"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
