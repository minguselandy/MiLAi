"""Check the internal consistency of saved full natural-experiment artifacts.

This is not a security boundary, independent scientific review, or proof that a
provider was actually contacted. Native scoring remains an audited external step.
Synthetic/unit-test evidence cannot complete the natural experiment. Adequate
negative and inconclusive full studies may complete; a missing fresh confirmation
does not prevent development completion but cannot establish an innovation claim.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path


SOURCES = {"musique_full", "qasper", "personamem_v2"}
ARMS = {"T", "S0", "D", "M"}
TRAIN_ARMS = {"D", "M"}
ROLES = {"train_fit", "projection_select", "teacher_select", "dev", "confirm"}


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def jsonl(path):
    with Path(path).open(encoding="utf-8") as stream:
        result = [json.loads(line) for line in stream if line.strip()]
    if any(not isinstance(row, dict) for row in result):
        raise ValueError("JSONL rows must be objects")
    return result


def numeric(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def integer(value, minimum=0):
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def identity(value):
    return isinstance(value, str) and bool(value.strip())


def verify(output, config):
    output = Path(output).resolve()
    errors, artifacts = [], []
    manifest_path = output / "experiment_evidence.json"
    result = {"completed": False, "study_id": config["study_id"],
              "experiment_status": "EVIDENCE_INCOMPLETE", "artifacts": artifacts,
              "summary": {}, "errors": errors}
    if not manifest_path.is_file():
        errors.append("Missing experiment_evidence.json: no natural experiment has been verified")
        return result
    try:
        evidence = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(evidence, dict):
            raise ValueError("evidence manifest must be an object")
    except (OSError, ValueError) as exc:
        errors.append(f"Unreadable evidence manifest: {exc}")
        return result

    def check(condition, message):
        if not condition:
            errors.append(message)

    def artifact(name, spec=None):
        entry = spec if spec is not None else evidence.get(name, {})
        if not isinstance(entry, dict) or not entry.get("path") or not entry.get("sha256"):
            errors.append(f"Missing artifact path/hash: {name}")
            return None
        path = Path(entry["path"])
        path = (path if path.is_absolute() else output / path).resolve()
        if not path.is_relative_to(output):
            errors.append(f"Artifact outside the run output: {name}")
            return None
        if not path.is_file() or path.stat().st_size == 0:
            errors.append(f"Missing/empty artifact: {name}")
            return None
        digest = sha256(path)
        if digest != entry["sha256"]:
            errors.append(f"Artifact hash mismatch: {name}")
            return None
        artifacts.append({"path": str(path), "sha256": digest, "kind": name})
        return path

    def rows(name):
        path = artifact(name)
        if not path:
            return []
        try:
            return jsonl(path)
        except (ValueError, OSError) as exc:
            errors.append(f"Invalid {name}: {exc}")
            return []

    def object_artifact(name):
        path = artifact(name)
        if not path:
            return {}
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                raise ValueError("expected JSON object")
            return value
        except (ValueError, OSError) as exc:
            errors.append(f"Invalid {name}: {exc}")
            return {}

    def natural(row, kind):
        check(row.get("data_kind") == "natural_reader_experiment", f"Non-natural {kind} in evidence")
        check(row.get("synthetic") is not True and row.get("test_fixture") is not True,
              f"Synthetic/test-only {kind} cannot complete a natural experiment")

    check(evidence.get("schema_version") == 1, "Unsupported evidence schema")
    check(evidence.get("study_id") == config["study_id"], "Wrong study identity")
    natural(evidence, "manifest")
    check(evidence.get("completed_tier") == "full", "Only completed_tier=full can complete this study; startup is insufficient")
    status = evidence.get("experiment_status")
    check(status in {"COMPLETED_POSITIVE", "COMPLETED_NEGATIVE", "COMPLETED_INCONCLUSIVE"},
          "Experiment has no terminal scientific status")
    training_config = config.get("training", {})
    required_roots = max(192, training_config.get("full_roots_per_round", 192))
    required_rounds = set(range(1, max(3, training_config.get("rounds", 3)) + 1))
    # This release verifies the registered balanced 192-root protocol, not arbitrary
    # changes to root allocation. Larger registered plans must retain these minima.
    frozen = object_artifact("protocol")
    check(frozen.get("study_id") == config["study_id"], "Frozen protocol is for another study")
    check(frozen.get("reader_call_cap") == config["limits"]["reader_call_cap"], "Budget changed after registration")
    check(frozen.get("reader_frozen") is True and frozen.get("native_scorer_frozen") is True,
          "Reader and native scorer must be frozen")
    check(frozen.get("full_roots_per_round") == required_roots, "Full root count differs from frozen protocol")
    check(frozen.get("full_fit_roots_per_source") == 51 and frozen.get("full_select_roots_per_source") == 13,
          "Expected full source allocation is 51 fit + 13 projection-select roots")
    primary_budget = frozen.get("primary_budget", 2048)
    check(primary_budget == 2048, "The registered primary material budget is 2048")
    budgets = frozen.get("evaluation_budgets", [1024, 1536, 2048])
    check(budgets == [1024, 1536, 2048], "Evaluation must retain registered 1024/1536/2048 budgets")
    expected_seeds = frozen.get("action_seeds")
    expected_repeats = frozen.get("reader_repeats")
    for values, label in ((expected_seeds, "action_seeds"), (expected_repeats, "reader_repeats")):
        check(isinstance(values, list) and len(values) == 2 and all(integer(x) for x in values)
              and len(set(values)) == 2, f"Protocol must register two distinct {label}")
    expected_seeds = expected_seeds if isinstance(expected_seeds, list) else []
    expected_repeats = expected_repeats if isinstance(expected_repeats, list) else []

    split_rows = rows("split_manifest")
    roles, split_counts, registered_dev_tasks, registered_bundles = {}, Counter(), {}, {}
    for row in split_rows:
        key = (row.get("source"), row.get("native_group"))
        role = row.get("role")
        check(key[0] in SOURCES and identity(key[1]), "Invalid native group identity")
        check(role in ROLES, "Unrecognized split role")
        check(key not in roles, "Duplicate native group in split manifest")
        roles[key] = role
        split_counts[role] += 1
        bundles = row.get("reader_bundles", {})
        check(isinstance(bundles, dict), "reader_bundles must map focal task IDs to actual Reader member task IDs")
        valid_bundles = {}
        for focal, members in bundles.items() if isinstance(bundles, dict) else []:
            expected_size = 2 if key[0] == "musique_full" else 1
            valid = (identity(focal) and isinstance(members, list) and len(members) == expected_size
                     and all(identity(member) for member in members) and len(set(members)) == expected_size
                     and focal in members)
            check(valid, "Invalid frozen Reader bundle: Mu requires two distinct actual tasks including the focal task")
            if valid:
                valid_bundles[focal] = set(members)
        registered_bundles[key] = valid_bundles
        if role == "dev":
            tasks = row.get("task_ids")
            valid_tasks = isinstance(tasks, list) and bool(tasks) and all(identity(t) for t in tasks)
            check(valid_tasks and len(tasks) == len(set(tasks)), "DEV split rows must freeze unique task_ids")
            registered_dev_tasks[key] = set(tasks) if valid_tasks else set()
    check(bool(split_rows), "No source/native-group split manifest")

    receipts = rows("receipts")
    receipt_ids, provider_ids, by_receipt = set(), set(), {}
    attempts, attempts_by_tier = 0, Counter()
    for receipt in receipts:
        rid = receipt.get("receipt_id")
        check(identity(rid), "Missing physical receipt ID")
        check(rid not in receipt_ids, "Repeated physical receipt is being counted twice")
        receipt_ids.add(rid)
        by_receipt[rid] = receipt
        count = receipt.get("physical_attempts")
        check(integer(count, 1) and count == 1, "One receipt must represent exactly one physical provider dispatch")
        attempts += 1
        tier = receipt.get("tier")
        check(tier in {"startup", "full"}, "Reader dispatch lacks its startup/full tier")
        attempts_by_tier[tier] += 1
        natural(receipt, "receipt")
        check(receipt.get("status") in {"returned", "failed"}, "Unresolved/unknown provider dispatch remains")
        if receipt.get("status") == "returned":
            pid = receipt.get("provider_response_id")
            check(identity(pid), "Returned request lacks a provider response ID")
            check(pid not in provider_ids, "One provider response was counted as multiple physical requests")
            provider_ids.add(pid)
            check(integer(receipt.get("input_tokens")), "Missing measured integer Reader token usage")
    check(attempts > 0, "No measured Reader dispatches")
    check(attempts <= config["limits"]["reader_call_cap"], "Cumulative Reader call cap exceeded")
    for tier, default in (("startup", 7500), ("full", 25000)):
        cap = training_config.get(f"{tier}_reader_call_cap", default)
        check(attempts_by_tier[tier] <= cap, f"{tier} Reader call cap exceeded")

    def linked_receipts(row, label):
        ids = row.get("receipt_ids", [])
        check(isinstance(ids, list) and bool(ids), f"{label} lacks physical receipt links")
        if not isinstance(ids, list):
            return []
        check(len(ids) == len(set(ids)), f"{label} repeats a receipt within one observation")
        check(all(r in by_receipt for r in ids), f"{label} references unknown receipts")
        resolved = [by_receipt[r] for r in ids if r in by_receipt]
        check(all(r.get("status") == "returned" and r.get("tier") == "full" for r in resolved),
              f"{label} references failed/startup receipts")
        check(all(all(r.get(field) == row.get(field) for field in ("source", "native_group"))
                  for r in resolved), f"{label} receipt source/native-group identity mismatch")
        source, group, focal = (row.get(field) for field in ("source", "native_group", "task_id"))
        expected_members = registered_bundles.get((source, group), {}).get(focal)
        if source == "musique_full":
            check(expected_members is not None and len(expected_members) == 2,
                  f"{label} Mu focal task lacks a frozen two-member reader_bundles mapping")
        else:
            expected_members = expected_members or {focal}
        if expected_members is not None:
            check({r.get("task_id") for r in resolved} == expected_members,
                  f"{label} receipt task members differ from the frozen Reader bundle")
        if source == "musique_full":
            # One identifier denotes ONE physical two-member bundle repeat.
            # Keep each receipt's actual task_id; do not replace its companion
            # identity with a virtual focal ID to make joins pass.
            physical_bundles = defaultdict(list)
            for receipt in resolved:
                bundle_id = receipt.get("reader_bundle_id")
                check(identity(bundle_id), "Mu receipt needs reader_bundle_id for complete-repeat grouping")
                physical_bundles[bundle_id].append(receipt)
            for members in physical_bundles.values():
                check(len(members) == 2 and {r.get("task_id") for r in members} == expected_members,
                      "Mu physical Reader bundle must contain exactly both registered task members")
            if label == "Evaluation":
                check(len(resolved) == 2 and len(physical_bundles) == 1,
                      "Each Mu evaluation repeat must reference exactly one complete two-member bundle")
        elif label == "Evaluation":
            check(len(resolved) == 1, "Each single-member evaluation repeat must reference one receipt")
        if label == "Measured root":
            check(all(r.get("round") == row.get("round") for r in resolved),
                  "Root reuses feedback from a different frozen round")
        return resolved

    roots = rows("root_manifest")
    roots_by_round, root_ids, round_groups = defaultdict(list), set(), defaultdict(set)
    root_roles = {}
    for row in roots:
        natural(row, "root")
        check(row.get("tier") == "full", "Full root_manifest contains startup roots")
        arm, round_id = row.get("arm"), row.get("round")
        key = (arm, round_id)
        check(arm in TRAIN_ARMS and round_id in required_rounds, "Unexpected full root arm/round")
        source, group, task = row.get("source"), row.get("native_group"), row.get("task_id")
        check(source in SOURCES and identity(group) and identity(task), "Root lacks source/group/task identity")
        role = row.get("role")
        check(role in {"train_fit", "projection_select"} and roles.get((source, group)) == role,
              "Root role disagrees with native-group split")
        root_id = row.get("root_id")
        check(identity(root_id), "Root lacks root_id")
        check((arm, round_id, root_id) not in root_ids, "Duplicate root counted toward full sample size")
        root_ids.add((arm, round_id, root_id))
        check((source, group) not in round_groups[key], "Multiple roots from one native group cannot inflate full round size")
        round_groups[key].add((source, group))
        root_roles[arm, round_id, root_id] = role
        linked_receipts(row, "Measured root")
        roots_by_round[key].append(row)
    for arm in TRAIN_ARMS:
        for round_id in required_rounds:
            current = roots_by_round[arm, round_id]
            check(len(current) >= required_roots, f"{arm} round {round_id}: fewer than {required_roots} actual full roots; capacity exhaustion remains incomplete")
            allocations = Counter((row.get("source"), row.get("role")) for row in current)
            for source in SOURCES:
                check(allocations[source, "train_fit"] >= 51 and allocations[source, "projection_select"] >= 13,
                      f"{arm} round {round_id} {source}: needs 51 fit + 13 select native groups")

    logs = rows("training_log")
    updates, previous_step, steps_seen = Counter(), {}, defaultdict(set)
    for row in logs:
        natural(row, "training update")
        check(row.get("tier") in {"startup", "full"}, "Training log lacks startup/full tier")
        if row.get("tier") != "full" or row.get("accepted") is not True:
            continue
        arm, round_id = row.get("arm"), row.get("round")
        key = (arm, round_id)
        check(arm in TRAIN_ARMS and round_id in required_rounds, "Unexpected trained full arm/round")
        check(row.get("role") == "train_fit", "A non-training group generated a gradient update")
        check(numeric(row.get("gradient_norm")) and row["gradient_norm"] > 0, "Accepted optimizer step has no finite nonzero gradient")
        check(numeric(row.get("parameter_delta_l2")) and row["parameter_delta_l2"] > 0, "Accepted optimizer step did not change parameters")
        groups = row.get("native_groups", [])
        check(isinstance(groups, list) and bool(groups), "Training update lacks native-group provenance")
        for group in groups if isinstance(groups, list) else []:
            check(roles.get((group.get("source"), group.get("native_group"))) == "train_fit",
                  "Training update used a non-fit or unknown group")
        step = row.get("optimizer_step")
        check(integer(step, 1) and step > previous_step.get(key, 0), "Optimizer steps are duplicated or out of order")
        if integer(step, 1):
            previous_step[key] = step
            steps_seen[key].add(step)
        updates[key] += 1
    for arm in TRAIN_ARMS:
        for round_id in required_rounds:
            check(updates[arm, round_id] >= 10, f"{arm} round {round_id}: fewer than 10 evidenced accepted full updates")

    checkpoint_ids = defaultdict(dict)
    for spec in evidence.get("checkpoints", []):
        path = artifact("checkpoint", spec)
        if path:
            check(spec.get("tier") == "full", "Initial/final checkpoint comes from startup")
            arm, stage = spec.get("arm"), spec.get("stage")
            check(arm in TRAIN_ARMS and stage in {"initial", "final"}, "Unexpected checkpoint arm/stage")
            check(stage not in checkpoint_ids[arm], "Duplicate checkpoint stage")
            checkpoint_ids[arm][stage] = sha256(path)
    for arm in TRAIN_ARMS:
        ids = checkpoint_ids[arm]
        check("initial" in ids and "final" in ids, f"{arm} full initial/final checkpoints missing")
        if "initial" in ids and "final" in ids:
            check(ids["initial"] != ids["final"], f"{arm} full weights did not change")
    check(checkpoint_ids["D"].get("initial") is not None
          and checkpoint_ids["D"].get("initial") == checkpoint_ids["M"].get("initial"),
          "D/M full must restart from the same frozen S0 checkpoint")

    summaries = rows("round_training_summary")
    summary_keys = set()
    for row in summaries:
        arm, round_id = row.get("arm"), row.get("round")
        key = (arm, round_id)
        check(row.get("tier") == "full" and arm in TRAIN_ARMS and round_id in required_rounds,
              "Unexpected full round summary")
        check(key not in summary_keys, "Duplicate full round training summary")
        summary_keys.add(key)
        check(integer(row.get("epochs_completed"), 10), "Full training must execute at least 10 epochs per arm/round")
        check(row.get("accepted_updates") == updates[key], "Round summary accepted updates disagree with logs")
        selected_step = row.get("selected_optimizer_step")
        check(integer(selected_step, 10) and selected_step in steps_seen[key]
              and sum(step <= selected_step for step in steps_seen[key]) >= 10,
              "Selected round checkpoint does not retain at least 10 evidenced updates")
        check(row.get("selection_role") == "projection_select", "Round checkpoint was not selected on projection-select")
        check(row.get("fit_root_count") == sum(r.get("role") == "train_fit" for r in roots_by_round[key])
              and row.get("select_root_count") == sum(r.get("role") == "projection_select" for r in roots_by_round[key]),
              "Round summary root counts disagree with root_manifest")
        check(numeric(row.get("select_target_kl")) and row["select_target_kl"] >= 0,
              "Missing measured selection target KL")
    check(summary_keys == {(arm, rnd) for arm in TRAIN_ARMS for rnd in required_rounds},
          "All three full training rounds need summaries for both D and M")

    evaluation = rows("evaluation")
    cells, evaluated_tasks = {}, defaultdict(set)
    # Each task averages action seeds and Reader repeats; native groups average
    # tasks; sources average native groups; macro averages the three sources.
    measured = defaultdict(list)
    for row in evaluation:
        natural(row, "evaluation")
        check(row.get("tier") == "full", "Primary evaluation contains startup results")
        arm, source, group, task = (row.get(k) for k in ("arm", "source", "native_group", "task_id"))
        check(arm in ARMS and source in SOURCES and identity(group) and identity(task), "Unknown evaluation arm/source/group/task")
        check(roles.get((source, group)) == "dev", "Development evaluation must use fixed DEV groups")
        check(row.get("missingness") == "complete", "Evaluation contains unresolved outcomes")
        quality, cost = row.get("native_quality"), row.get("actual_input_tokens")
        check(numeric(quality) and 0 <= quality <= 1, "Native quality is not a finite [0,1] value")
        check(numeric(cost) and cost >= 0, "No measured evaluation input cost")
        linked_receipts(row, "Evaluation")
        budget, seed, repeat = (row.get(k) for k in ("budget", "action_seed", "reader_repeat"))
        check(budget in budgets and seed in expected_seeds and repeat in expected_repeats,
              "Evaluation budget/action-seed/Reader-repeat not registered")
        required_arms = ARMS if budget == primary_budget else {"T", "M"}
        check(arm in required_arms, "Unexpected arm at this budget; default extra-budget comparison is T/M")
        cell = (source, group, task, budget, seed, repeat)
        check(arm not in cells.setdefault(cell, set()), "Duplicate evaluation task/budget/seed/repeat/arm cell")
        cells[cell].add(arm)
        evaluated_tasks[source, group].add(task)
        if numeric(quality) and numeric(cost):
            measured[arm, source, group, task, budget].append((quality, cost))
    for (source, group), tasks in evaluated_tasks.items():
        for task in tasks:
            for budget in budgets:
                for seed in expected_seeds:
                    for repeat in expected_repeats:
                        expected = ARMS if budget == primary_budget else {"T", "M"}
                        check(cells.get((source, group, task, budget, seed, repeat)) == expected,
                              "Evaluation is not paired across required arms/budgets/seeds/repeats")
    eval_groups = Counter(source for source, _ in evaluated_tasks)
    registered_groups = Counter(source for (source, _), role in roles.items() if role == "dev")
    check(all(eval_groups[source] > 0 for source in SOURCES), "Evaluation does not cover all three sources")
    check(eval_groups == registered_groups, "Evaluation omitted registered DEV native groups")
    check(dict(evaluated_tasks) == registered_dev_tasks, "Evaluation task coverage differs from frozen DEV task_ids")
    planned_dev = frozen.get("dev_groups_per_source", {})
    for source in SOURCES:
        check(integer(planned_dev.get(source), 1) and planned_dev.get(source) == registered_groups[source],
              "Frozen DEV capacity does not match split_manifest")
        if integer(planned_dev.get(source), 1) and planned_dev[source] < 40:
            check(identity(frozen.get("dev_capacity_limitation")),
                  "Fewer than 40 DEV groups/source requires a frozen inventory limitation; do not inflate counts")

    audit = object_artifact("native_scoring_audit")
    check(audit.get("recomputed_from_saved_reader_responses") is True, "Native metrics were not recomputed from saved responses")
    check(audit.get("mismatch_count") == 0, "Saved and recomputed native metrics disagree")
    check(audit.get("records_verified") == len(evaluation), "Native scoring audit does not cover all evaluation rows")
    check(identity(audit.get("command")) and identity(audit.get("scorer_identity")), "Native scoring audit lacks reproducible provenance")
    artifact("report")

    task_means = {key: (sum(x[0] for x in values) / len(values), sum(x[1] for x in values) / len(values))
                  for key, values in measured.items() if values}
    group_values = defaultdict(list)
    for (arm, source, group, task, budget), value in task_means.items():
        group_values[arm, source, group, budget].append(value)
    source_values = defaultdict(list)
    for (arm, source, group, budget), values in group_values.items():
        source_values[arm, source, budget].append((sum(x[0] for x in values) / len(values),
                                                  sum(x[1] for x in values) / len(values)))
    macro_by_budget, cost_by_budget = {}, {}
    for budget in budgets:
        quality, cost = {}, {}
        for arm in ARMS if budget == primary_budget else {"T", "M"}:
            if all(source_values[arm, source, budget] for source in SOURCES):
                quality[arm] = sum(sum(x[0] for x in source_values[arm, source, budget]) /
                                   len(source_values[arm, source, budget]) for source in SOURCES) / 3
                cost[arm] = sum(sum(x[1] for x in source_values[arm, source, budget]) /
                                len(source_values[arm, source, budget]) for source in SOURCES) / 3
        macro_by_budget[str(budget)], cost_by_budget[str(budget)] = quality, cost

    # Version 1 deliberately performs DEV verification only. A claimed fresh
    # confirmation needs an independently audited extension, not a manifest flag.
    confirmation = evidence.get("confirmation_status")
    check(confirmation in {"NOT_CONFIRMED", "DEVELOPMENT_ONLY"},
          "This verifier validates development only; a confirmation flag cannot establish fresh confirmation")
    result["summary"] = {
        "completed_tier": evidence.get("completed_tier"),
        "physical_reader_attempts": attempts, "attempts_by_tier": dict(attempts_by_tier),
        "accepted_updates": {arm: sum(updates[arm, rnd] for rnd in required_rounds) for arm in TRAIN_ARMS},
        "accepted_updates_by_round": {f"{arm}/r{rnd}": updates[arm, rnd] for arm in TRAIN_ARMS for rnd in sorted(required_rounds)},
        "root_counts_by_round": {f"{arm}/r{rnd}": len(roots_by_round[arm, rnd]) for arm in TRAIN_ARMS for rnd in sorted(required_rounds)},
        "paired_evaluation_cells": len(cells), "evaluated_native_groups_by_source": dict(eval_groups),
        "macro_native_quality": macro_by_budget.get(str(primary_budget), {}),
        "macro_native_quality_by_budget": macro_by_budget, "macro_input_tokens_by_budget": cost_by_budget,
        "confirmation_status": "DEVELOPMENT_ONLY", "innovation_proven": False,
        "statistical_unit": "native group within source; task means average seeds/repeats before native-group means",
        "scope": "Artifact consistency only; no significance, causal improvement, or independent-confirmation claim.",
    }
    result["completed"] = not errors
    result["experiment_status"] = status if not errors else "EVIDENCE_INCOMPLETE"
    if not errors:
        artifacts.append({"path": str(manifest_path), "sha256": sha256(manifest_path), "kind": "evidence_manifest"})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = verify(args.output, json.loads(args.config.read_text(encoding="utf-8")))
    except (ValueError, TypeError, KeyError, OSError) as exc:
        result = {"completed": False, "experiment_status": "INVALID_EVIDENCE", "errors": [str(exc)], "artifacts": []}
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0 if result["completed"] else 2


if __name__ == "__main__":
    sys.exit(main())
