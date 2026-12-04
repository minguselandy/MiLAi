"""Verifier fixtures ONLY: these are not training, Reader calls, or experiment results.

Temporary files intentionally emulate the evidence schema to test consistency
checks. A passing fixture cannot be published as a completed natural experiment.
"""

import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


MODULE_PATH = Path(__file__).resolve().parents[1] / "tools" / "verify_self_evolve_completion.py"
SPEC = importlib.util.spec_from_file_location("completion_verifier", MODULE_PATH)
verifier = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verifier)


class CompletionFixtureTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="milai-verifier-fixture-only-")
        self.output = Path(self.temporary.name)
        self.config = {"study_id": "unit_fixture_not_an_experiment", "limits": {"reader_call_cap": 32500},
                       "training": {"rounds": 3, "full_roots_per_round": 192,
                                    "startup_reader_call_cap": 7500, "full_reader_call_cap": 25000}}
        self.evidence = {
            "schema_version": 1, "study_id": self.config["study_id"],
            "data_kind": "natural_reader_experiment", "completed_tier": "full",
            "experiment_status": "COMPLETED_NEGATIVE", "confirmation_status": "NOT_CONFIRMED",
            "checkpoints": [],
        }
        self.documents = {}
        self.make_fixture()

    def tearDown(self):
        self.temporary.cleanup()

    def save(self, name, data, *, lines=False):
        self.documents[name] = (copy.deepcopy(data), lines)
        path = self.output / (name + (".jsonl" if lines else ".json"))
        content = "".join(json.dumps(row) + "\n" for row in data) if lines else json.dumps(data)
        path.write_text(content, encoding="utf-8")
        self.evidence[name] = {"path": path.name, "sha256": verifier.sha256(path)}

    def edit(self, name, callback):
        data, lines = copy.deepcopy(self.documents[name])
        callback(data)
        self.save(name, data, lines=lines)

    def result(self):
        (self.output / "experiment_evidence.json").write_text(json.dumps(self.evidence), encoding="utf-8")
        return verifier.verify(self.output, self.config)

    def assert_rejected(self, text):
        result = self.result()
        self.assertFalse(result["completed"], result)
        self.assertTrue(any(text in item for item in result["errors"]), result["errors"])
        return result

    def make_fixture(self):
        sources = sorted(verifier.SOURCES)
        self.save("protocol", {
            "study_id": self.config["study_id"], "reader_call_cap": 32500,
            "reader_frozen": True, "native_scorer_frozen": True,
            "full_roots_per_round": 192, "full_fit_roots_per_source": 51,
            "full_select_roots_per_source": 13, "primary_budget": 2048,
            "evaluation_budgets": [1024, 1536, 2048], "action_seeds": [11, 22],
            "reader_repeats": [0, 1], "dev_groups_per_source": {s: 2 for s in sources},
            "dev_capacity_limitation": "Unit fixture only: two groups, not a natural experiment inventory.",
        })
        split, roots, receipts, logs, summaries, evaluation = [], [], [], [], [], []
        for source in sources:
            for role, count in (("train_fit", 51), ("projection_select", 13), ("dev", 2)):
                for index in range(count):
                    entry = {"source": source, "native_group": f"{role}-{index}", "role": role}
                    if role == "dev":
                        entry["task_ids"] = [f"question-{task}" for task in range(2 if index == 0 else 1)]
                    if source == "musique_full":
                        focals = entry["task_ids"] if role == "dev" else [f"question-{role}-{index}"]
                        entry["reader_bundles"] = {
                            focal: [focal, ("question-1" if focal == "question-0" else "question-0")
                                    if role == "dev" else focal + "-peer"]
                            for focal in focals
                        }
                    split.append(entry)
        for rnd in (1, 2, 3):
            for source in sources:
                for role, count in (("train_fit", 51), ("projection_select", 13)):
                    for index in range(count):
                        root_id = f"root-{source}-{role}-{index}-r{rnd}"
                        focal = f"question-{role}-{index}"
                        members = [focal, focal + "-peer"] if source == "musique_full" else [focal]
                        receipt_ids = []
                        for member_index, member in enumerate(members):
                            receipt_id = f"fixture-receipt-{root_id}-member-{member_index}"
                            receipt_ids.append(receipt_id)
                            receipts.append({"receipt_id": receipt_id, "provider_response_id": "fixture-provider-" + receipt_id,
                                             "data_kind": "natural_reader_experiment", "tier": "full",
                                             "round": rnd, "source": source, "native_group": f"{role}-{index}",
                                             "task_id": member, "reader_bundle_id": f"fixture-bundle-{root_id}",
                                             "physical_attempts": 1, "status": "returned", "input_tokens": 10})
                        for arm in ("D", "M"):
                            roots.append({"data_kind": "natural_reader_experiment", "tier": "full", "arm": arm,
                                          "round": rnd, "root_id": root_id, "source": source,
                                          "native_group": f"{role}-{index}", "task_id": f"question-{role}-{index}",
                                          "role": role, "receipt_ids": receipt_ids})
            for arm in ("D", "M"):
                for step in range(1, 11):
                    logs.append({"data_kind": "natural_reader_experiment", "tier": "full", "arm": arm,
                                 "round": rnd, "role": "train_fit", "accepted": True,
                                 "gradient_norm": 0.1, "parameter_delta_l2": 0.001, "optimizer_step": step,
                                 "native_groups": [{"source": sources[0], "native_group": "train_fit-0"}]})
                summaries.append({"tier": "full", "arm": arm, "round": rnd, "epochs_completed": 10,
                                  "accepted_updates": 10, "selected_optimizer_step": 10,
                                  "selection_role": "projection_select", "fit_root_count": 153,
                                  "select_root_count": 39, "select_target_kl": 0.005})
        for source in sources:
            for group_index in (0, 1):
                # The high-quality group has TWO tasks and the low-quality group
                # has ONE. Correct group-weighted quality is 0.5, row-weighted is 2/3.
                for task_index in range(2 if group_index == 0 else 1):
                    for budget in (1024, 1536, 2048):
                        for seed in (11, 22):
                            for repeat in (0, 1):
                                task_id = f"question-{task_index}"
                                rid = f"fixture-eval-{source}-{group_index}-{task_id}-{budget}-{seed}-{repeat}"
                                members = [task_id, f"question-{1 - task_index}"] if source == "musique_full" else [task_id]
                                eval_receipt_ids = []
                                for member_index, member in enumerate(members):
                                    member_rid = rid + f"-member-{member_index}"
                                    eval_receipt_ids.append(member_rid)
                                    receipts.append({"receipt_id": member_rid, "provider_response_id": "provider-" + member_rid,
                                                     "data_kind": "natural_reader_experiment", "tier": "full",
                                                     "source": source, "native_group": f"dev-{group_index}", "task_id": member,
                                                     "reader_bundle_id": "fixture-bundle-" + rid,
                                                     "physical_attempts": 1, "status": "returned", "input_tokens": 10})
                                for arm in ("T", "S0", "D", "M") if budget == 2048 else ("T", "M"):
                                    evaluation.append({"data_kind": "natural_reader_experiment", "tier": "full",
                                                       "arm": arm, "source": source, "native_group": f"dev-{group_index}",
                                                       "task_id": task_id, "budget": budget, "action_seed": seed,
                                                       "reader_repeat": repeat, "missingness": "complete",
                                                       "native_quality": float(group_index == 0),
                                                       "actual_input_tokens": 10, "receipt_ids": eval_receipt_ids})
        for name, data in (("split_manifest", split), ("root_manifest", roots), ("receipts", receipts),
                           ("training_log", logs), ("round_training_summary", summaries), ("evaluation", evaluation)):
            self.save(name, data, lines=True)
        for arm in ("D", "M"):
            for stage in ("initial", "final"):
                path = self.output / f"fixture-{arm}-{stage}.bin"
                path.write_bytes(b"FIXTURE ONLY: common S0" if stage == "initial" else f"FIXTURE ONLY: {arm} final".encode())
                self.evidence["checkpoints"].append({"arm": arm, "stage": stage, "tier": "full",
                                                      "path": path.name, "sha256": verifier.sha256(path)})
        self.save("native_scoring_audit", {"recomputed_from_saved_reader_responses": True, "mismatch_count": 0,
                                          "records_verified": len(evaluation), "command": "fixture-command-not-run",
                                          "scorer_identity": "fixture-scorer-not-a-real-audit"})
        self.save("report", {"note": "Unit fixture only; never a training report."})

    def test_negative_full_fixture_completes_development_without_fresh_confirmation(self):
        result = self.result()
        self.assertTrue(result["completed"], result["errors"])
        self.assertEqual(result["experiment_status"], "COMPLETED_NEGATIVE")
        self.assertEqual(result["summary"]["confirmation_status"], "DEVELOPMENT_ONLY")
        self.assertFalse(result["summary"]["innovation_proven"])

    def test_macro_averages_tasks_then_groups_then_sources(self):
        result = self.result()
        self.assertTrue(result["completed"], result["errors"])
        for value in result["summary"]["macro_native_quality"].values():
            self.assertAlmostEqual(value, 0.5)
        self.assertEqual(result["summary"]["paired_evaluation_cells"], 108)

    def test_mu_actual_two_member_bundle_passes_without_promoting_companion_to_eval_root(self):
        result = self.result()
        self.assertTrue(result["completed"], result["errors"])
        split, _ = self.documents["split_manifest"]
        registered = next(row for row in split if row["source"] == "musique_full" and row["native_group"] == "dev-1")
        self.assertEqual(registered["task_ids"], ["question-0"])
        self.assertEqual(set(registered["reader_bundles"]["question-0"]), {"question-0", "question-1"})
        evaluation, _ = self.documents["evaluation"]
        selected = [row for row in evaluation if row["source"] == "musique_full" and row["native_group"] == "dev-1"]
        self.assertEqual({row["task_id"] for row in selected}, {"question-0"})
        self.assertTrue(all(len(row["receipt_ids"]) == 2 for row in selected))

    def test_mu_evaluation_missing_companion_is_rejected(self):
        def remove_companion(rows):
            row = next(row for row in rows if row["source"] == "musique_full")
            row["receipt_ids"] = row["receipt_ids"][:1]
        self.edit("evaluation", remove_companion)
        self.assert_rejected("receipt task members differ from the frozen Reader bundle")

    def test_mu_same_group_unregistered_cross_pair_member_is_rejected(self):
        def change_member(rows):
            row = next(row for row in rows if row.get("source") == "musique_full" and row["task_id"].endswith("-peer"))
            row["task_id"] = "different-pair-member-in-same-native-group"
        self.edit("receipts", change_member)
        self.assert_rejected("receipt task members differ from the frozen Reader bundle")

    def add_mu_root_repeat(self, complete=True):
        roots, _ = copy.deepcopy(self.documents["root_manifest"])
        root = next(row for row in roots if row["source"] == "musique_full")
        receipts, _ = copy.deepcopy(self.documents["receipts"])
        by_id = {row["receipt_id"]: row for row in receipts}
        additional_ids = []
        for rid in root["receipt_ids"] if complete else root["receipt_ids"][:1]:
            extra = copy.deepcopy(by_id[rid])
            extra["receipt_id"] += "-second-repeat"
            extra["provider_response_id"] += "-second-repeat"
            extra["reader_bundle_id"] += "-second-repeat"
            additional_ids.append(extra["receipt_id"])
            receipts.append(extra)
        root["receipt_ids"] = root["receipt_ids"] + additional_ids
        self.save("receipts", receipts, lines=True)
        self.save("root_manifest", roots, lines=True)

    def test_mu_training_root_can_reference_multiple_complete_bundles(self):
        self.add_mu_root_repeat(complete=True)
        result = self.result()
        self.assertTrue(result["completed"], result["errors"])

    def test_mu_training_root_cannot_hide_orphan_member_behind_another_complete_bundle(self):
        self.add_mu_root_repeat(complete=False)
        self.assert_rejected("Mu physical Reader bundle must contain exactly both registered task members")

    def test_startup_cannot_be_labeled_completed(self):
        self.evidence["completed_tier"] = "startup"
        self.assert_rejected("completed_tier=full")

    def test_startup_counts_cannot_be_reused_as_full(self):
        self.edit("root_manifest", lambda rows: rows.__setitem__(slice(None), rows[:96]))
        self.assert_rejected("fewer than 192")

    def test_duplicate_native_groups_cannot_inflate_root_count(self):
        self.edit("root_manifest", lambda rows: rows[2].update(native_group=rows[0]["native_group"]))
        self.assert_rejected("Multiple roots from one native group")

    def test_root_native_roles_and_source_allocation_are_checked(self):
        self.edit("root_manifest", lambda rows: rows[0].update(role="projection_select"))
        self.assert_rejected("Root role disagrees")

    def test_root_requires_real_receipt_link_in_schema(self):
        self.edit("root_manifest", lambda rows: rows[0].update(receipt_ids=[]))
        self.assert_rejected("lacks physical receipt links")

    def test_receipts_cannot_be_reused_across_unrelated_native_groups(self):
        self.edit("root_manifest", lambda rows: rows[2].update(receipt_ids=rows[0]["receipt_ids"]))
        self.assert_rejected("identity mismatch")

    def test_old_frozen_round_feedback_cannot_complete_new_round(self):
        self.edit("receipts", lambda rows: rows[0].update(round=3))
        self.assert_rejected("different frozen round")

    def test_each_full_round_needs_sufficient_accepted_updates(self):
        self.edit("training_log", lambda rows: rows.__setitem__(slice(None), [r for r in rows if not (r["arm"] == "M" and r["round"] == 3 and r["optimizer_step"] > 1)]))
        self.assert_rejected("M round 3: fewer than 10")

    def test_selected_checkpoint_cannot_claim_discarded_later_updates(self):
        self.edit("round_training_summary", lambda rows: rows[0].update(selected_optimizer_step=1))
        self.assert_rejected("does not retain at least 10")

    def test_large_step_number_does_not_mean_many_retained_updates(self):
        self.edit("training_log", lambda rows: [row.update(optimizer_step=row["optimizer_step"] * 10) for row in rows])
        self.assert_rejected("does not retain at least 10")

    def test_three_round_names_do_not_replace_sufficient_epochs(self):
        self.edit("round_training_summary", lambda rows: rows[0].update(epochs_completed=1))
        self.assert_rejected("at least 10 epochs")

    def test_full_restarts_from_same_frozen_s0(self):
        spec = next(s for s in self.evidence["checkpoints"] if s["arm"] == "M" and s["stage"] == "initial")
        path = self.output / spec["path"]
        path.write_bytes(b"FIXTURE different startup terminal checkpoint")
        spec["sha256"] = verifier.sha256(path)
        self.assert_rejected("same frozen S0")

    def test_budget_seed_repeat_pairing_cannot_mix_cells(self):
        self.edit("evaluation", lambda rows: rows[0].update(budget=2048))
        self.assert_rejected("not paired")

    def test_missing_registered_eval_groups_is_incomplete(self):
        self.edit("evaluation", lambda rows: rows.__setitem__(slice(None), [r for r in rows if r["native_group"] != "dev-1"]))
        self.assert_rejected("omitted registered DEV")

    def test_omitting_one_task_of_a_group_is_not_complete_coverage(self):
        self.edit("evaluation", lambda rows: rows.__setitem__(slice(None), [r for r in rows if r["task_id"] != "question-1"]))
        self.assert_rejected("differs from frozen DEV task_ids")

    def test_synthetic_evidence_never_completes_natural_study(self):
        self.evidence["data_kind"] = "synthetic_controlled_microbenchmark_only"
        self.assert_rejected("Non-natural manifest")

    def test_synthetic_training_row_never_completes(self):
        self.edit("training_log", lambda rows: rows[0].update(synthetic=True))
        self.assert_rejected("Synthetic/test-only training update")

    def test_fresh_confirmation_claim_is_not_a_flag(self):
        self.evidence["confirmation_status"] = "FRESH_CONFIRMED"
        self.assert_rejected("confirmation flag")

    def test_startup_budget_is_enforced_even_below_total_budget(self):
        def add_failed(rows):
            rows.extend({"receipt_id": f"fixture-failure-{i}", "data_kind": "natural_reader_experiment",
                         "tier": "startup", "physical_attempts": 1, "status": "failed"} for i in range(7501))
        self.edit("receipts", add_failed)
        self.assert_rejected("startup Reader call cap exceeded")

    def test_unknown_dispatch_is_not_silently_excluded(self):
        self.edit("receipts", lambda rows: rows[0].update(status="unknown"))
        self.assert_rejected("Unresolved/unknown")

    def test_holdout_group_cannot_enter_gradient_log(self):
        self.edit("training_log", lambda rows: rows[0].update(native_groups=[{"source": "qasper", "native_group": "projection_select-0"}]))
        self.assert_rejected("non-fit or unknown group")

    def test_artifact_digest_mismatch_is_detected(self):
        (self.output / self.evidence["root_manifest"]["path"]).write_text("{}\n", encoding="utf-8")
        self.assert_rejected("Artifact hash mismatch")


if __name__ == "__main__":
    unittest.main()
