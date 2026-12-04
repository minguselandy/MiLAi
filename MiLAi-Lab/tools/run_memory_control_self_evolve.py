#!/usr/bin/env python3
"""Persistent Codex task driver; concrete MiLAi training remains in its adapters.

This process never treats a model's claim of completion as experimental evidence.
It inherits normal Codex configuration and permissions. It neither supplies GPUs
nor changes the sandbox, credentials, model, dataset roles, or Reader contract.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import sys
import time
from contextlib import contextmanager


STAGES = ("inventory", "implementation", "transfer", "measurement", "startup", "full", "analysis", "done")
RESULT_STATUSES = ("IN_PROGRESS", "NEEDS_REVISION", "BLOCKED_ENVIRONMENT", "BLOCKED_PERMISSION", "COMPLETE_PROPOSED")
TERMINAL = ("DONE_VERIFIED", "EXHAUSTED_WITH_RESULT")


class CycleBudgetExhausted(RuntimeError):
    """An interrupted, unregistered attempt still consumes a cycle slot."""


RESULT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "stage": {"type": "string", "enum": list(STAGES)},
        "status": {"type": "string", "enum": list(RESULT_STATUSES)},
        "diagnosis_key": {"type": "string"},
        "observation": {"type": "string"},
        "hypothesis": {"type": "string"},
        "change": {"type": "string"},
        "predicted_effect": {"type": "string"},
        "revision_kind": {"type": "string", "enum": ["none", "implementation", "algorithm"]},
        "revision_id": {"type": "string"},
        "parent_hypothesis": {"type": "string"},
        "actual_evidence": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "path": {"type": "string"},
                    "kind": {"type": "string"},
                    "summary": {"type": "string"},
                },
                "required": ["path", "kind", "summary"],
            },
        },
    },
    "required": ["stage", "status", "diagnosis_key", "observation", "hypothesis", "change", "predicted_effect", "revision_kind", "revision_id", "parent_hypothesis", "actual_evidence"],
}


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def digest_file(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


@contextmanager
def run_lock(output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    with (output / "supervisor.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Another supervisor owns this run; inspect --mode status") from error
        yield


def process_identity(pid):
    """Return Linux process birth identity, avoiding PID reuse and zombie waits."""
    try:
        raw = Path(f"/proc/{int(pid)}/stat").read_text()
        fields = raw[raw.rfind(")") + 2:].split()
        if fields[0] == "Z":
            return None
        return {"pid": int(pid), "start_ticks": fields[19], "hostname": platform.node()}
    except (OSError, ValueError, IndexError):
        return None


def same_process(identity):
    return bool(identity) and process_identity(identity["pid"]) == identity


def resolve_from(path, base):
    path = Path(path).expanduser()
    return (path if path.is_absolute() else Path(base) / path).resolve()


def allowed_artifact(path, repo, output, config):
    """Only outputs under explicitly permitted roots can count as evidence."""
    resolved = resolve_from(path, output)
    roots = [Path(repo).resolve(), Path(output).resolve()]
    roots.extend(resolve_from(item, repo) for item in config.get("artifacts_allowed_roots", []))
    if not any(resolved == root or root in resolved.parents for root in roots):
        raise ValueError(f"Artifact outside permitted roots: {resolved}")
    if not resolved.is_file():
        raise ValueError(f"Artifact is absent or not a file: {resolved}")
    return resolved


def checked_run(argv, *, cwd=None, timeout=30):
    try:
        result = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False)
        return {"returncode": result.returncode, "stdout": result.stdout[-12000:], "stderr": result.stderr[-4000:]}
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"returncode": None, "stdout": "", "stderr": str(error)}


def preflight(config, repo, output):
    """Probe real prerequisites without importing the training framework here."""
    missing = []
    checks = {}
    repo, output = Path(repo).resolve(), Path(output).resolve()
    if not repo.is_dir():
        missing.append({"name": "repository", "detail": str(repo)})
    paths = config.get("paths", {})
    project = resolve_from(paths.get("project_root", "."), repo)
    for key in ("project_root", "dataset_root", "teacher_checkpoint", "task_prompt"):
        if key not in paths:
            missing.append({"name": key, "detail": "missing configuration"})
            continue
        base = project if key == "teacher_checkpoint" else repo
        resolved = resolve_from(paths[key], base)
        checks[key] = str(resolved)
        if not resolved.exists():
            missing.append({"name": key, "detail": str(resolved)})
    codex_name = config.get("codex_binary", "codex")
    codex = shutil.which(codex_name)
    checks["codex_binary"] = codex
    if not codex:
        missing.append({"name": "codex_binary", "detail": codex_name})
    else:
        login = checked_run([codex, "login", "status"])
        checks["codex_login"] = {"returncode": login["returncode"], "authenticated": login["returncode"] == 0}
        if login["returncode"] != 0:
            missing.append({"name": "codex_login", "detail": "CLI is not authenticated or login status could not be checked"})
    python = config.get("python_binary", sys.executable)
    packages = config.get("required_packages", ["torch", "transformers", "numpy"])
    probe = (
        "import importlib.util,json; names=" + repr(packages) + "; "
        "present={x:importlib.util.find_spec(x) is not None for x in names}; "
        "gpus=0; "
        "print(json.dumps({'packages':present}))"
    )
    package_result = checked_run([python, "-c", probe])
    try:
        package_checks = json.loads(package_result["stdout"])["packages"]
        checks["packages"] = package_checks
        for package, exists in package_checks.items():
            if not exists:
                missing.append({"name": "python_package", "detail": package})
    except (ValueError, KeyError, TypeError):
        missing.append({"name": "python_environment", "detail": "Python dependency probe failed"})
    required_gpus = int(config.get("required_gpu_count", 1))
    if required_gpus:
        gpu_result = checked_run([python, "-c", "import torch,json; print(json.dumps({'gpu_count':torch.cuda.device_count()}))"])
        try:
            count = int(json.loads(gpu_result["stdout"])["gpu_count"])
        except (ValueError, KeyError, TypeError):
            count = 0
        checks["gpu_count"] = count
        if count < required_gpus:
            missing.append({"name": "gpu_count", "detail": f"required={required_gpus}, observed={count}"})
    git = checked_run(["git", "rev-parse", "HEAD"], cwd=repo)
    checks["checkout_commit"] = git["stdout"].strip() if git["returncode"] == 0 else None
    if git["returncode"] != 0:
        missing.append({"name": "git_checkout", "detail": "No readable Git checkout at --repo"})
    if not config.get("completion_verifier"):
        missing.append({"name": "completion_verifier", "detail": "A real external experiment verifier is required"})
    result = {"checked_at": now(), "ok": not missing, "checks": checks, "missing": missing}
    atomic_json(output / "preflight.json", result)
    return result


def validate_result(result, repo, output, config):
    if set(result) != set(RESULT_SCHEMA["required"]):
        raise ValueError("Cycle result does not match the required result schema")
    if result["stage"] not in STAGES or result["status"] not in RESULT_STATUSES:
        raise ValueError("Unknown cycle stage/status")
    for field in ("diagnosis_key", "observation", "hypothesis", "change", "predicted_effect"):
        if not isinstance(result[field], str) or not result[field].strip():
            raise ValueError(f"Missing explanation: {field}")
    kind = result["revision_kind"]
    if kind not in ("none", "implementation", "algorithm"):
        raise ValueError("Unknown revision_kind")
    if not isinstance(result["revision_id"], str) or not isinstance(result["parent_hypothesis"], str):
        raise ValueError("Revision identity and parent hypothesis must be strings")
    if kind == "none" and result["revision_id"]:
        raise ValueError("A cycle without a revision must use an empty revision_id")
    if kind != "none" and not result["revision_id"].strip():
        raise ValueError("A real revision requires a stable nonempty revision_id")
    if kind == "algorithm":
        parent = " ".join(result["parent_hypothesis"].split()).casefold()
        hypothesis = " ".join(result["hypothesis"].split()).casefold()
        if not parent or hypothesis == parent:
            raise ValueError("Algorithm revision requires an explicit, changed parent hypothesis")
    if not isinstance(result["actual_evidence"], list):
        raise ValueError("actual_evidence must be an array")
    evidence = []
    for item in result["actual_evidence"]:
        if set(item) != {"path", "kind", "summary"} or not all(isinstance(value, str) and value.strip() for value in item.values()):
            raise ValueError("Malformed evidence entry")
        path = allowed_artifact(item["path"], repo, output, config)
        evidence.append({**item, "path": str(path), "sha256": digest_file(path)})
    if (result["status"] in ("COMPLETE_PROPOSED", "BLOCKED_PERMISSION") or kind == "algorithm") and not evidence:
        raise ValueError("Completion or permission blockage requires real artifacts")
    return evidence


def verify_completion(config, repo, output, config_path):
    argv = config.get("completion_verifier")
    if not isinstance(argv, list) or not argv or not all(isinstance(item, str) for item in argv):
        return {"completed": False, "error": "No external completion verifier configured"}
    values = {"repo": str(repo), "output": str(output), "config": str(config_path), "python": config.get("python_binary", sys.executable)}
    invocation = [item.format(**values) for item in argv]
    measured = checked_run(invocation, cwd=repo, timeout=float(config.get("verifier_timeout_seconds", 120)))
    if measured["returncode"] != 0:
        try:
            detail = json.loads(measured["stdout"])
        except ValueError:
            detail = measured["stdout"]
        return {"completed": False, "error": "External experiment verifier did not succeed", "invocation": invocation, "returncode": measured["returncode"], "verifier_result": detail, "stderr": measured["stderr"]}
    try:
        result = json.loads(measured["stdout"])
        if result.get("completed") is not True or result.get("study_id") != config["study_id"]:
            return {"completed": False, "error": "Verifier reports incomplete or wrong study", "verifier_result": result}
        if not isinstance(result.get("artifacts"), list) or not result["artifacts"]:
            raise ValueError("Verifier returned no artifacts")
        for item in result["artifacts"]:
            path = allowed_artifact(item["path"], repo, output, config)
            if not item.get("sha256") or digest_file(path) != item["sha256"]:
                raise ValueError(f"Artifact digest mismatch: {path}")
            if not item.get("kind"):
                raise ValueError("Verifier artifact kind is missing")
        if not result.get("experiment_status"):
            raise ValueError("Verifier experiment_status is missing")
        return result
    except (ValueError, KeyError, TypeError, OSError) as error:
        return {"completed": False, "error": str(error)}


class Supervisor:
    def __init__(self, config_path, repo, output):
        self.config_path = Path(config_path).resolve()
        self.config = read_json(self.config_path)
        self.repo = Path(repo).resolve()
        self.output = Path(output).resolve()
        self.output.mkdir(parents=True, exist_ok=True)
        self.limits = self.config.get("limits", {})
        self.state_path = self.output / "state.json"
        config_hash = digest_file(self.config_path)
        task_path = resolve_from(self.config["paths"]["task_prompt"], self.repo)
        task_hash = digest_file(task_path) if task_path.is_file() else None
        verifier_files = {}
        substitutions = {"repo": str(self.repo), "output": str(self.output), "config": str(self.config_path), "python": self.config.get("python_binary", sys.executable)}
        for item in self.config.get("completion_verifier", []):
            candidate = resolve_from(item.format(**substitutions), self.repo)
            if candidate.suffix == ".py" and candidate.is_file():
                verifier_files[str(candidate)] = digest_file(candidate)
        if self.state_path.exists():
            self.state = read_json(self.state_path)
            if self.state["config_sha256"] != config_hash or self.state["repo"] != str(self.repo):
                raise ValueError("Resume contract differs; create a child study/output instead of editing the active registration")
        else:
            self.state = {
                "study_id": self.config["study_id"], "config_sha256": config_hash,
                "task_prompt_path": str(task_path), "task_prompt_sha256": task_hash,
                "verifier_files": verifier_files,
                "repo": str(self.repo), "created_at": now(), "started_epoch": None,
                "status": "READY", "stage": "inventory", "cycles": 0,
                "forced_hypothesis_revisions": 0, "method_revision_ids": [], "method_revisions": {},
                "method_search_closed": False, "method_limit_violations": 0, "orphan_attempts": [],
                "diagnosis_counts": {}, "last_diagnosis": None,
                "pending": None, "history": [], "next_instruction": "Complete environment inventory and inspect the current implementation.",
            }
        # Migrate only the earlier driver counter, without turning it into method evidence.
        self.state.setdefault("forced_hypothesis_revisions", self.state.pop("revisions", 0))
        self.state.setdefault("method_revision_ids", [])
        self.state.setdefault("method_revisions", {})
        self.state.pop("analysis_only", None)
        self.state.setdefault("method_search_closed", len(self.state["method_revision_ids"]) >= int(self.limits.get("max_algorithm_revisions", 6)))
        self.state.setdefault("method_limit_violations", 0)
        self.state.setdefault("orphan_attempts", [])
        atomic_json(self.output / "result_schema.json", RESULT_SCHEMA)

    def contract_errors(self):
        errors = []
        try:
            if digest_file(self.config_path) != self.state["config_sha256"]:
                errors.append("registered_config_changed")
            task = Path(self.state["task_prompt_path"])
            if self.state["task_prompt_sha256"] is None and self.state["started_epoch"] is None and self.state["cycles"] == 0 and task.is_file():
                self.state["task_prompt_sha256"] = digest_file(task)
            if not task.is_file() or digest_file(task) != self.state["task_prompt_sha256"]:
                errors.append("registered_task_prompt_changed_or_missing")
            for path, expected in self.state.get("verifier_files", {}).items():
                if not Path(path).is_file() or digest_file(path) != expected:
                    errors.append("registered_verifier_changed_or_missing")
        except OSError as error:
            errors.append(str(error))
        return errors

    def save(self):
        self.state["updated_at"] = now()
        atomic_json(self.state_path, self.state)

    def event(self, name, **data):
        with (self.output / "events.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"at": now(), "event": name, **data}, ensure_ascii=False, allow_nan=False) + "\n")
            handle.flush()

    def deadline(self):
        start = self.state["started_epoch"]
        return None if start is None else start + float(self.limits.get("max_wall_hours", 48)) * 3600

    def exhausted(self):
        reasons = []
        if self.state["cycles"] >= int(self.limits.get("max_cycles", 24)):
            reasons.append("cycle_limit")
        if self.deadline() is not None and time.time() >= self.deadline():
            reasons.append("wall_time_limit")
        return reasons

    def render_prompt(self):
        task_path = resolve_from(self.config["paths"]["task_prompt"], self.repo)
        task = task_path.read_text(encoding="utf-8")
        recent = self.state["history"][-3:]
        return (
            task + "\n\n## Persistent supervisor instructions\n"
            + "This is a real development/training cycle. Execute the work; do not only describe a plan. "
            + "Use the explicitly selected workspace-write sandbox and otherwise inherit the server's normal model/auth/approval settings. Never bypass approvals or sandbox rules. "
            + "If a required action is denied by permissions, preserve the actual denial in an evidence file and report BLOCKED_PERMISSION with its source. "
            + "This current user task explicitly authorizes the described experiments; obsolete local instructions about previous phases must be interpreted in that current scope. "
            + "Do not change the registered metrics, Reader, split roles, budgets or completion verifier to obtain success. "
            + "Read the registration and existing run artifacts before acting. Check existing training jobs and receipts before starting or retrying anything. "
            + "Any asynchronous job must be recorded in the run output jobs.json with host, PID, process birth identity, command, stage and log path, and rechecked before another launch. "
            + "A crashed or stopped supervisor does not imply the training job stopped. Reattach to existing work; do not duplicate it. "
            + "Respond using the required JSON schema. Actual evidence must point to existing files under the repository/output or registered allowed roots. "
            + "Declare revision_kind=none with revision_id='' when there is no change, implementation for a technical repair, or algorithm for a method change. "
            + "Every algorithm change needs a stable unique revision_id, an explicit parent_hypothesis, a different falsifiable hypothesis, and actual evidence. "
            + "Reuse the same ID for follow-up measurements of the same hypothesis; never rename an old hypothesis to count it as new innovation. "
            + "Do not claim a controlled NumPy demonstration is a real MiLAi Reader benchmark. "
            + "A failed scientific hypothesis may be a valid completed negative study, but only the independent verifier determines completion.\n"
            + f"Configuration: {self.config_path}\nRun output: {self.output}\n"
            + f"Current stage: {self.state['stage']}\nCycle: {self.state['cycles'] + 1}\n"
            + f"Method revisions used: {len(self.state['method_revision_ids'])}/{int(self.limits.get('max_algorithm_revisions', 6))}\n"
            + ("METHOD SEARCH CLOSED: no new algorithm revision IDs. Continue the already selected fixed method through measurement, startup, full and analysis within the remaining registered budgets. Use revision_kind=none/implementation for continued work; same-ID, same-hypothesis follow-up measurement is allowed and is not a new innovation. Complete the real comparison or report the concrete remaining limitation.\n" if self.state["method_search_closed"] else "")
            + f"Next action: {self.state['next_instruction']}\n"
            + "Recent measured attempts:\n" + json.dumps(recent, ensure_ascii=False, indent=2)
        )

    def register_method_revision(self, result):
        """Count stable, declared method revisions independently from retry diagnoses."""
        if result["revision_kind"] != "algorithm":
            return False
        revision_id = result["revision_id"].strip()
        signature = {
            "parent_hypothesis": " ".join(result["parent_hypothesis"].split()),
            "hypothesis": " ".join(result["hypothesis"].split()),
        }
        old = self.state["method_revisions"].get(revision_id)
        if old is not None:
            if any(old[key] != value for key, value in signature.items()):
                raise ValueError("A revision_id cannot be reused for a different hypothesis")
            return False
        if any(record["hypothesis"].casefold() == signature["hypothesis"].casefold() for record in self.state["method_revisions"].values()):
            raise ValueError("An existing hypothesis cannot be renamed into a new algorithm revision")
        limit = int(self.limits.get("max_algorithm_revisions", 6))
        if len(self.state["method_revision_ids"]) >= limit:
            raise ValueError("Method search is closed; continue the selected fixed method instead of adding a new algorithm revision")
        self.state["method_revision_ids"].append(revision_id)
        self.state["method_revisions"][revision_id] = {**signature, "cycle": self.state["cycles"] + 1}
        return True

    def register_pending(self, attempt, process):
        identity = process_identity(process.pid)
        if identity is None and process.poll() is None:
            raise RuntimeError("Cannot establish process birth identity for safe recovery")
        self.state["pending"] = {
            "attempt": str(attempt), "identity": identity, "pid": process.pid,
            "started_epoch": time.time(), "owns_process_group": True,
        }
        self.state["status"] = "RUNNING"
        self.save()

    def codex_argv(self, attempt):
        argv = [self.config.get("codex_binary", "codex")]
        profile = self.config.get("codex_profile")
        if profile is not None:
            if not isinstance(profile, str) or not profile.strip():
                raise ValueError("codex_profile must name an existing server profile, or be omitted")
            argv.extend(["--profile", profile])
        argv.extend([
            "exec", "--sandbox", "workspace-write", "--add-dir", str(self.output),
            "--add-dir", str(resolve_from(self.config["paths"]["project_root"], self.repo)), "--json",
            "--output-schema", str(self.output / "result_schema.json"),
            "--output-last-message", str(attempt / "result.json"), "-",
        ])
        return argv

    def wait_pending(self, process=None):
        pending = self.state["pending"]
        if not pending:
            return None
        timeout = float(self.limits.get("cycle_timeout_minutes", 90)) * 60
        limit = pending["started_epoch"] + timeout
        if self.deadline() is not None:
            limit = min(limit, self.deadline())
        poll = max(0.05, float(self.config.get("poll_seconds", 2)))
        while same_process(pending["identity"]):
            if process is not None and process.poll() is not None:
                break
            if time.time() >= limit:
                # Only this registered, unchanged process group is ours to stop.
                if pending.get("owns_process_group") and same_process(pending["identity"]):
                    try:
                        if os.getpgid(pending["pid"]) == pending["pid"]:
                            os.killpg(pending["pid"], signal.SIGTERM)
                        else:
                            raise RuntimeError("Registered child no longer owns its process group; refusing to signal another group")
                    except ProcessLookupError:
                        pass
                    end = time.time() + 10
                    while same_process(pending["identity"]) and time.time() < end:
                        time.sleep(min(poll, 0.2))
                    if same_process(pending["identity"]):
                        try:
                            if os.getpgid(pending["pid"]) == pending["pid"]:
                                os.killpg(pending["pid"], signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                if process is not None:
                    process.wait(timeout=15)
                self.event("cycle_timeout", attempt=pending["attempt"])
                return "TIMEOUT"
            time.sleep(poll)
        if process is not None:
            return process.wait(timeout=10)
        return "RECOVERED_EXISTING_ATTEMPT"

    def allocate_attempt(self):
        """Retain uncertain pre-registration remnants, count them and move forward."""
        while True:
            if self.exhausted():
                raise CycleBudgetExhausted("No cycle slot remains after reconciling interrupted attempts")
            attempt = self.output / "attempts" / f"{self.state['cycles'] + 1:03d}"
            if not attempt.exists():
                break
            orphan = {
                "attempt": str(attempt), "detected_at": now(),
                "reason": "Attempt exists without pending registration; its execution status is unknown.",
                "retained_files": [str(path) for path in sorted(attempt.iterdir()) if path.is_file()] if attempt.is_dir() else [str(attempt)],
            }
            self.state["orphan_attempts"].append(orphan)
            self.state["cycles"] += 1
            self.state["history"].append({
                "stage": self.state["stage"], "status": "NEEDS_REVISION", "diagnosis_key": "UNREGISTERED_ATTEMPT",
                "observation": orphan["reason"], "hypothesis": "The supervisor may have stopped before recording a launched job.",
                "change": "Original files are retained; this attempt consumes a cycle slot.",
                "predicted_effect": "Inspect these files and all active jobs before any new training or Reader dispatch.",
                "revision_kind": "none", "revision_id": "", "parent_hypothesis": "", "actual_evidence": [],
                "attempt": str(attempt), "retained_files": orphan["retained_files"],
            })
            self.state["next_instruction"] = "First reconcile the retained UNREGISTERED_ATTEMPT and all active jobs. A prior Codex/Reader/training job may still exist. Reattach to existing work; do not duplicate dispatch. Then continue the registered work."
            self.event("unregistered_attempt_retained", **orphan)
            self.save()
        attempt.mkdir(parents=True, exist_ok=False)
        return attempt

    def spawn_cycle(self):
        attempt = self.allocate_attempt()
        prompt = attempt / "prompt.md"
        prompt.write_text(self.render_prompt(), encoding="utf-8")
        argv = self.codex_argv(attempt)
        atomic_json(attempt / "invocation.json", {"argv": argv, "cwd": str(self.repo), "created_at": now()})
        with prompt.open("rb") as source, (attempt / "events.jsonl").open("wb") as stdout, (attempt / "stderr.log").open("wb") as stderr:
            process = subprocess.Popen(argv, cwd=self.repo, stdin=source, stdout=stdout, stderr=stderr, start_new_session=True)
            self.register_pending(attempt, process)
            self.event("cycle_started", attempt=str(attempt), pid=process.pid)
            result = self.wait_pending(process)
        return attempt, result

    def record_attempt(self, attempt, exit_status):
        attempted_proposal = None
        over_limit = False
        try:
            result = read_json(attempt / "result.json")
            attempted_proposal = result
            if isinstance(result, dict) and result.get("revision_kind") == "algorithm" and str(result.get("revision_id", "")).strip() not in self.state["method_revision_ids"] and len(self.state["method_revision_ids"]) >= int(self.limits.get("max_algorithm_revisions", 6)):
                over_limit = True
                raise ValueError("Method version budget exhausted; continue the selected method without creating a new algorithm branch")
            evidence = validate_result(result, self.repo, self.output, self.config)
            if exit_status == "TIMEOUT":
                raise ValueError("Cycle exceeded its deadline; partial result cannot be accepted")
            if isinstance(exit_status, int) and exit_status != 0:
                raise ValueError(f"Codex exited with status {exit_status}")
            self.register_method_revision(result)
        except (OSError, ValueError, TypeError) as error:
            result = {
                "stage": self.state["stage"], "status": "NEEDS_REVISION", "diagnosis_key": "DRIVER_OR_RESULT_FAILURE",
                "observation": str(error), "hypothesis": "Inspect the recorded process logs and existing training jobs before retrying.",
                "change": "No accepted change is established.", "predicted_effect": "A valid, evidenced cycle can resume the registered work.",
                "revision_kind": "none", "revision_id": "", "parent_hypothesis": "", "actual_evidence": [],
            }
            evidence = []
        result = {**result, "attempt": str(attempt), "exit_status": exit_status, "validated_evidence": evidence}
        if attempted_proposal is not None and result["diagnosis_key"] == "DRIVER_OR_RESULT_FAILURE":
            result["rejected_proposal"] = attempted_proposal
        self.state["history"].append(result)
        self.state["cycles"] += 1
        self.state["pending"] = None
        self.state["stage"] = result["stage"] if result["stage"] != "done" else "analysis"
        self.state["status"] = "READY"
        key = result["diagnosis_key"]
        failing = result["status"] in ("NEEDS_REVISION", "BLOCKED_ENVIRONMENT")
        if failing:
            count = self.state["diagnosis_counts"].get(key, 0) + 1
            self.state["diagnosis_counts"][key] = count
            cap = max(1, int(self.limits.get("max_same_failure", 3)))
            if count % cap == 0:
                self.state["forced_hypothesis_revisions"] += 1
                self.state["next_instruction"] = (
                    f"Failure {key} occurred {count} times. Do not repeat the same intervention. "
                    "Use the actual logs and TRAIN/selection evidence to form a different falsifiable hypothesis, make one permitted change, and retest. "
                    "Do not alter held-out roles, Reader, metrics or limits. If the environment is truly unavailable, record the concrete missing resource."
                )
            else:
                self.state["next_instruction"] = f"Diagnose {key} using the recorded evidence, apply one justified permitted repair, and retest; verify active jobs first."
        else:
            self.state["next_instruction"] = "Continue to the next unfinished registered work package; check real artifacts and active jobs before execution."
        self.state["last_diagnosis"] = key
        if len(self.state["method_revision_ids"]) >= int(self.limits.get("max_algorithm_revisions", 6)):
            self.state["method_search_closed"] = True
            self.state["next_instruction"] += " Method search is closed. Continue the selected fixed method through the unfinished registered measurement, startup, full and analysis stages; no new algorithm branch."
        contract_errors = self.contract_errors()
        if contract_errors:
            self.state["status"] = "BLOCKED_CONTRACT"
            self.state["contract_errors"] = contract_errors
        elif over_limit:
            self.state["method_limit_violations"] += 1
            self.state["next_instruction"] = "The additional algorithm version was rejected. Use an already registered method to complete the remaining real training/comparison within current budgets, or document the concrete unfinished work. Do not propose another new algorithm ID."
            if self.state["method_limit_violations"] >= 3:
                self.state["status"] = "EXHAUSTED_WITH_RESULT"
                self.state["exhausted_limits"] = ["repeated_method_revision_limit_violation"]
        elif result["status"] == "COMPLETE_PROPOSED":
            verified = verify_completion(self.config, self.repo, self.output, self.config_path)
            atomic_json(attempt / "completion_verification.json", verified)
            if verified.get("completed") is True:
                self.state["status"], self.state["stage"] = "DONE_VERIFIED", "done"
                self.state["completion"] = verified
            else:
                self.state["next_instruction"] = "Completion was rejected by the external verifier. Read completion_verification.json and complete the missing experiment evidence without changing the verifier."
        elif result["status"] == "BLOCKED_PERMISSION":
            self.state["status"] = "BLOCKED_PERMISSION"
            self.state["permission_blocker"] = {"observation": result["observation"], "evidence": evidence}
        elif result["status"] == "BLOCKED_ENVIRONMENT":
            checked = preflight(self.config, self.repo, self.output)
            if not checked["ok"]:
                self.state["status"] = "BLOCKED_ENVIRONMENT"
                self.state["missing"] = checked["missing"]
            else:
                self.state["next_instruction"] = "Environment preflight passes. Investigate the reported blocker and attempt a concrete repair or an allowed alternative; a model self-report alone does not stop the study."
        self.event("cycle_recorded", cycle=self.state["cycles"], status=self.state["status"], diagnosis=key)
        self.save()

    def run(self):
        if self.state["status"] in TERMINAL:
            return self.state
        # Reconcile a previous Codex process/result before probing or starting a new one.
        if self.state["pending"]:
            pending = self.state["pending"]
            identity = pending.get("identity")
            if identity and identity.get("hostname") != platform.node():
                self.state["status"] = "BLOCKED_RECOVERY"
                self.state["recovery_error"] = "Pending process belongs to another host; inspect that host before attempting a new run"
                self.save()
                return self.state
            self.event("resume_pending", attempt=pending["attempt"])
            exit_status = self.wait_pending()
            self.record_attempt(Path(pending["attempt"]), exit_status)
            if self.state["status"] in TERMINAL or self.state["status"] in ("BLOCKED_ENVIRONMENT", "BLOCKED_CONTRACT", "BLOCKED_PERMISSION"):
                return self.state
        checked = preflight(self.config, self.repo, self.output)
        if not checked["ok"]:
            self.state["status"] = "BLOCKED_ENVIRONMENT"
            self.state["missing"] = checked["missing"]
            self.save()
            return self.state
        self.state.pop("missing", None)
        if self.state["started_epoch"] is None:
            self.state["started_epoch"] = time.time()
        self.state["status"] = "READY"
        self.save()
        while self.state["status"] not in TERMINAL:
            errors = self.contract_errors()
            if errors:
                self.state["status"] = "BLOCKED_CONTRACT"
                self.state["contract_errors"] = errors
                self.save()
                break
            limits = self.exhausted()
            if limits:
                self.state["status"] = "EXHAUSTED_WITH_RESULT"
                self.state["exhausted_limits"] = limits
                self.save()
                break
            try:
                attempt, exit_status = self.spawn_cycle()
            except CycleBudgetExhausted:
                self.state["status"] = "EXHAUSTED_WITH_RESULT"
                self.state["exhausted_limits"] = self.exhausted() or ["cycle_limit"]
                self.save()
                break
            except OSError as error:
                self.state["status"] = "BLOCKED_ENVIRONMENT"
                self.state["missing"] = [{"name": "codex_process", "detail": str(error)}]
                self.save()
                break
            self.record_attempt(attempt, exit_status)
            if self.state["status"] in ("BLOCKED_ENVIRONMENT", "BLOCKED_CONTRACT", "BLOCKED_PERMISSION"):
                break
        return self.state


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=("preflight", "run", "status"), default="preflight")
    args = parser.parse_args(argv)
    if args.mode == "status":
        path = args.output / "state.json"
        result = read_json(path) if path.exists() else {"status": "NOT_STARTED"}
    else:
        with run_lock(args.output):
            supervisor = Supervisor(args.config, args.repo, args.output)
            if args.mode == "preflight":
                result = preflight(supervisor.config, supervisor.repo, supervisor.output)
                # Preserve an active/finished run's state; preflight is observational.
                if supervisor.state["cycles"] == 0 and not supervisor.state["pending"]:
                    supervisor.state["status"] = "READY" if result["ok"] else "BLOCKED_ENVIRONMENT"
                    supervisor.state["missing"] = result["missing"]
                    supervisor.save()
            else:
                result = supervisor.run()
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    if args.mode == "preflight" and not result.get("ok"):
        return 2
    if args.mode == "run" and str(result.get("status", "")).startswith("BLOCKED_"):
        return 2
    if args.mode == "run" and result.get("status") == "EXHAUSTED_WITH_RESULT":
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
