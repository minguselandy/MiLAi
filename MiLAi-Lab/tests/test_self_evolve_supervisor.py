"""Supervisor contract tests; test doubles are not MiLAi training evidence."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


MODULE_PATH = Path(__file__).resolve().parents[1] / "tools" / "run_memory_control_self_evolve.py"
SPEC = importlib.util.spec_from_file_location("self_evolve_supervisor", MODULE_PATH)
supervisor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(supervisor)


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.output = self.root / "output"
        self.output.mkdir()
        (self.repo / "TASK.md").write_text("A fixed experiment contract.")
        self.config = {
            "study_id": "test_only",
            "paths": {"task_prompt": "TASK.md", "project_root": ".", "dataset_root": "data", "teacher_checkpoint": "weights"},
            "limits": {"max_cycles": 24, "max_same_failure": 3, "max_algorithm_revisions": 6, "max_wall_hours": 48},
            "completion_verifier": ["{python}", "verifier.py"],
        }
        self.config_path = self.root / "config.json"
        supervisor.atomic_json(self.config_path, self.config)

    def tearDown(self):
        self.temporary.cleanup()

    def result(self, status="NEEDS_REVISION"):
        return {
            "stage": "transfer", "status": status, "diagnosis_key": "UNDERFIT",
            "observation": "The registered selection KL is high.",
            "hypothesis": "Check target correspondence before increasing updates.",
            "change": "A single permitted retest.", "predicted_effect": "Selection KL should fall.",
            "revision_kind": "none", "revision_id": "", "parent_hypothesis": "",
            "actual_evidence": [],
        }

    def test_three_failures_change_hypothesis_without_ending_study(self):
        driver = supervisor.Supervisor(self.config_path, self.repo, self.output)
        for number in range(3):
            attempt = self.output / str(number)
            supervisor.atomic_json(attempt / "result.json", self.result())
            driver.record_attempt(attempt, 0)
        self.assertEqual(driver.state["cycles"], 3)
        self.assertEqual(driver.state["forced_hypothesis_revisions"], 1)
        self.assertEqual(driver.state["method_revision_ids"], [])
        self.assertEqual(driver.state["status"], "READY")
        self.assertIn("different falsifiable hypothesis", driver.state["next_instruction"])

    def test_missing_environment_is_not_running(self):
        driver = supervisor.Supervisor(self.config_path, self.repo, self.output)
        with patch.object(supervisor, "preflight", return_value={"ok": False, "missing": [{"name": "gpu"}]}), patch.object(driver, "spawn_cycle") as spawn:
            result = driver.run()
        self.assertEqual(result["status"], "BLOCKED_ENVIRONMENT")
        self.assertEqual(result["cycles"], 0)
        spawn.assert_not_called()

    def test_completion_claim_requires_external_evidence(self):
        driver = supervisor.Supervisor(self.config_path, self.repo, self.output)
        artifact = self.output / "artifact.json"
        artifact.write_text("{}")
        result = self.result("COMPLETE_PROPOSED")
        result["stage"] = "done"
        result["actual_evidence"] = [{"path": str(artifact), "kind": "test-only", "summary": "Not a training checkpoint"}]
        attempt = self.output / "attempt"
        supervisor.atomic_json(attempt / "result.json", result)
        with patch.object(supervisor, "verify_completion", return_value={"completed": False, "errors": ["missing actual training"]}):
            driver.record_attempt(attempt, 0)
        self.assertEqual(driver.state["stage"], "analysis")
        self.assertEqual(driver.state["status"], "READY")
        self.assertIn("rejected", driver.state["next_instruction"])

    def test_artifact_symlink_cannot_escape_permitted_roots(self):
        outside = self.root / "outside.json"
        outside.write_text("{}")
        link = self.output / "escape.json"
        link.symlink_to(outside)
        with self.assertRaises(ValueError):
            supervisor.allowed_artifact(link, self.repo, self.output, self.config)

    def test_verifier_digest_is_checked_and_python_placeholder_resolves(self):
        artifact = self.output / "artifact.json"
        artifact.write_text("{}")
        verified = {"completed": True, "study_id": "test_only", "experiment_status": "controlled_test_only", "artifacts": [{"path": str(artifact), "sha256": "incorrect", "kind": "test"}]}
        with patch.object(supervisor, "checked_run", return_value={"returncode": 0, "stdout": json.dumps(verified), "stderr": ""}) as invocation:
            result = supervisor.verify_completion(self.config, self.repo, self.output, self.config_path)
        self.assertFalse(result["completed"])
        self.assertIn("digest mismatch", result["error"])
        self.assertEqual(invocation.call_args.args[0][0], sys.executable)
        verified["artifacts"][0]["sha256"] = supervisor.digest_file(artifact)
        with patch.object(supervisor, "checked_run", return_value={"returncode": 0, "stdout": json.dumps(verified), "stderr": ""}):
            self.assertTrue(supervisor.verify_completion(self.config, self.repo, self.output, self.config_path)["completed"])

    def test_nonzero_verifier_returns_its_diagnostics(self):
        with patch.object(supervisor, "checked_run", return_value={"returncode": 2, "stdout": '{"errors":["missing full study"]}', "stderr": ""}):
            result = supervisor.verify_completion(self.config, self.repo, self.output, self.config_path)
        self.assertFalse(result["completed"])
        self.assertEqual(result["verifier_result"]["errors"], ["missing full study"])

    def test_changed_prompt_does_not_pass_completion(self):
        driver = supervisor.Supervisor(self.config_path, self.repo, self.output)
        (self.repo / "TASK.md").write_text("Now lower the success standard.")
        attempt = self.output / "attempt"
        supervisor.atomic_json(attempt / "result.json", self.result())
        driver.record_attempt(attempt, 0)
        self.assertEqual(driver.state["status"], "BLOCKED_CONTRACT")
        self.assertIn("registered_task_prompt_changed_or_missing", driver.state["contract_errors"])

    def test_resume_keeps_limits_and_does_not_start_second_process(self):
        driver = supervisor.Supervisor(self.config_path, self.repo, self.output)
        attempt = self.output / "attempt"
        supervisor.atomic_json(attempt / "result.json", self.result())
        driver.state["pending"] = {"attempt": str(attempt), "identity": None, "pid": 99999999, "started_epoch": 0, "owns_process_group": True}
        driver.save()
        restored = supervisor.Supervisor(self.config_path, self.repo, self.output)
        with patch.object(supervisor, "preflight", return_value={"ok": False, "missing": [{"name": "gpu"}]}), patch.object(restored, "spawn_cycle") as spawn:
            state = restored.run()
        self.assertEqual(state["cycles"], 1)
        self.assertIsNone(state["pending"])
        self.assertEqual(state["status"], "BLOCKED_ENVIRONMENT")
        spawn.assert_not_called()

    def test_single_instance_lock(self):
        with supervisor.run_lock(self.output):
            with self.assertRaises(RuntimeError):
                with supervisor.run_lock(self.output):
                    self.fail("Duplicate writer acquired the run lock")

    def test_actual_subprocess_timeout_stops_only_owned_group(self):
        driver = supervisor.Supervisor(self.config_path, self.repo, self.output)
        driver.limits["cycle_timeout_minutes"] = 0.001
        driver.config["poll_seconds"] = 0.02
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
        independent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
        try:
            driver.register_pending(self.output / "timeout_attempt", process)
            status = driver.wait_pending(process)
            self.assertEqual(status, "TIMEOUT")
            self.assertIsNotNone(process.poll())
            self.assertIsNone(independent.poll())
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            independent.kill()
            independent.wait()

    def algorithm_result(self, revision_id, hypothesis):
        artifact = self.output / f"{revision_id}.json"
        artifact.write_text('{"test_only":true}')
        result = self.result("IN_PROGRESS")
        result.update(revision_kind="algorithm", revision_id=revision_id,
                      parent_hypothesis="The fixed baseline hypothesis.", hypothesis=hypothesis,
                      actual_evidence=[{"path": str(artifact), "kind": "test-only", "summary": "Supervisor test fixture"}])
        return result

    def test_method_revision_ids_persist_without_double_counting(self):
        driver = supervisor.Supervisor(self.config_path, self.repo, self.output)
        result = self.algorithm_result("method-1", "Pooling should remove independent wire noise.")
        for number in range(2):
            attempt = self.output / f"revision-{number}"
            supervisor.atomic_json(attempt / "result.json", result)
            driver.record_attempt(attempt, 0)
        restored = supervisor.Supervisor(self.config_path, self.repo, self.output)
        self.assertEqual(restored.state["method_revision_ids"], ["method-1"])
        self.assertEqual(restored.state["forced_hypothesis_revisions"], 0)

    def test_closed_method_search_allows_full_training_and_rejects_new_versions(self):
        driver = supervisor.Supervisor(self.config_path, self.repo, self.output)
        driver.limits["max_algorithm_revisions"] = 1
        attempt = self.output / "method-one"
        supervisor.atomic_json(attempt / "result.json", self.algorithm_result("method-1", "A changed falsifiable hypothesis."))
        driver.record_attempt(attempt, 0)
        self.assertTrue(driver.state["method_search_closed"])
        self.assertEqual(driver.state["stage"], "transfer")
        self.assertEqual(driver.state["status"], "READY")
        self.assertIn("Continue the already selected fixed method", driver.render_prompt())
        continued = self.result("IN_PROGRESS")
        continued["stage"] = "full"
        attempt = self.output / "full"
        supervisor.atomic_json(attempt / "result.json", continued)
        driver.record_attempt(attempt, 0)
        self.assertEqual(driver.state["status"], "READY")
        self.assertEqual(driver.state["stage"], "full")
        attempt = self.output / "method-one-followup"
        supervisor.atomic_json(attempt / "result.json", self.algorithm_result("method-1", "A changed falsifiable hypothesis."))
        driver.record_attempt(attempt, 0)
        self.assertEqual(driver.state["method_revision_ids"], ["method-1"])
        self.assertEqual(driver.state["status"], "READY")
        for number in range(3):
            attempt = self.output / f"method-two-{number}"
            supervisor.atomic_json(attempt / "result.json", self.algorithm_result("method-2", "A second changed hypothesis."))
            driver.record_attempt(attempt, 0)
            if number < 2:
                self.assertEqual(driver.state["status"], "READY")
                self.assertIn("complete the remaining real training", driver.state["next_instruction"])
        self.assertEqual(driver.state["status"], "EXHAUSTED_WITH_RESULT")
        self.assertEqual(driver.state["method_revision_ids"], ["method-1"])
        self.assertEqual(driver.state["method_limit_violations"], 3)

    def test_unregistered_attempt_is_retained_counted_and_next_id_allocated(self):
        driver = supervisor.Supervisor(self.config_path, self.repo, self.output)
        orphan = self.output / "attempts" / "001"
        orphan.mkdir(parents=True)
        old_log = orphan / "stderr.log"
        old_log.write_text("Preserve this interrupted-attempt evidence.")
        allocated = driver.allocate_attempt()
        self.assertEqual(allocated.name, "002")
        self.assertEqual(driver.state["cycles"], 1)
        self.assertEqual(driver.state["orphan_attempts"][0]["attempt"], str(orphan))
        self.assertEqual(old_log.read_text(), "Preserve this interrupted-attempt evidence.")
        self.assertIn("Reattach to existing work", driver.render_prompt())
        restored = supervisor.Supervisor(self.config_path, self.repo, self.output)
        self.assertEqual(restored.state["cycles"], 1)

    def test_unregistered_attempts_cannot_reset_cycle_budget(self):
        driver = supervisor.Supervisor(self.config_path, self.repo, self.output)
        driver.limits["max_cycles"] = 2
        for number in (1, 2):
            (self.output / "attempts" / f"{number:03d}").mkdir(parents=True)
        with self.assertRaises(supervisor.CycleBudgetExhausted):
            driver.allocate_attempt()
        self.assertEqual(driver.state["cycles"], 2)
        self.assertEqual(len(driver.state["orphan_attempts"]), 2)
        self.assertFalse((self.output / "attempts" / "003").exists())

    def test_hypothesis_identity_cannot_be_relabelled(self):
        driver = supervisor.Supervisor(self.config_path, self.repo, self.output)
        first = self.algorithm_result("method-1", "One fixed hypothesis.")
        driver.register_method_revision(first)
        renamed = self.algorithm_result("method-2", "One fixed hypothesis.")
        with self.assertRaises(ValueError):
            driver.register_method_revision(renamed)
        changed = self.algorithm_result("method-1", "A different hypothesis.")
        with self.assertRaises(ValueError):
            driver.register_method_revision(changed)

    def test_algorithm_revision_requires_changed_parent_hypothesis(self):
        result = self.algorithm_result("method-1", "Identical parent hypothesis.")
        result["parent_hypothesis"] = "Identical parent hypothesis."
        with self.assertRaises(ValueError):
            supervisor.validate_result(result, self.repo, self.output, self.config)

    def test_profile_is_explicit_and_no_model_or_approval_override(self):
        driver = supervisor.Supervisor(self.config_path, self.repo, self.output)
        driver.config["codex_profile"] = "existing-server-profile"
        argv = driver.codex_argv(self.output / "attempt")
        self.assertEqual(argv[:3], ["codex", "--profile", "existing-server-profile"])
        self.assertIn("workspace-write", argv)
        for forbidden in ("--model", "--dangerously-bypass-approvals-and-sandbox", "--ignore-rules", "--trust", "--ask-for-approval"):
            self.assertNotIn(forbidden, argv)

    def test_pending_on_another_host_blocks_duplicate_launch(self):
        driver = supervisor.Supervisor(self.config_path, self.repo, self.output)
        driver.state["pending"] = {"attempt": str(self.output / "remote"), "identity": {"hostname": "different-training-host", "pid": 123, "start_ticks": "7"}}
        with patch.object(driver, "spawn_cycle") as spawn:
            state = driver.run()
        self.assertEqual(state["status"], "BLOCKED_RECOVERY")
        self.assertIsNotNone(state["pending"])
        spawn.assert_not_called()

    def test_resume_uses_original_wall_deadline(self):
        driver = supervisor.Supervisor(self.config_path, self.repo, self.output)
        driver.state["started_epoch"] = time.time() - 48 * 3600 - 1
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
        try:
            driver.register_pending(self.output / "deadline_attempt", process)
            restored = supervisor.Supervisor(self.config_path, self.repo, self.output)
            started = time.monotonic()
            self.assertEqual(restored.wait_pending(process), "TIMEOUT")
            self.assertLess(time.monotonic() - started, 5)
            self.assertEqual(restored.state["started_epoch"], driver.state["started_epoch"])
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


if __name__ == "__main__":
    unittest.main()
