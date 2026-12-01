"""Resolve each reported terminal score to its actual response, native metrics and ledger debit."""

from __future__ import annotations

from collections import Counter
from math import isclose
from statistics import mean

import numpy as np

from milai_lab.runners.control_policy_iteration import read_gzip
from milai_lab.runners.control_r3_rollouts import ENVIRONMENT
from milai_lab.scorers.memory_control_episode_metrics import QUALITY_AXES
from milai_lab.scorers.memory_control_native import musique_pair


def check_terminal(value, source, directory, *, prefix=None, first=None):
    metrics, inputs = [], []
    for i, member in enumerate(value["members"]):
        path = directory / (member["receipt"] + ".json.gz")
        episode = read_gzip(path)
        response = episode["reader_result"]["response"]
        if (
            not episode["reader_wire"]
            or response["id"] != member["response"]
            or episode["reader_wire"]["model"] != response["model"]
            or episode["action_trace"] != member["trace"]
            or episode["task_id"] != member["task"]
            or episode["actual_requests"] != 1
            or episode["ledger_after"] != episode["ledger_before"] + 1
        ):
            raise ValueError(f"Terminal receipt mismatch at {path}")
        costs = episode["costs"]
        if costs["reader_usage_source"] == "provider":
            if response["usage"]["prompt_tokens"] != costs["reader_input_tokens"]:
                raise ValueError("Input cost differs from returned usage")
        if costs["reader_input_tokens"] != member["input"]:
            raise ValueError("Member input is not its billed physical prompt cost")
        inputs.append(member["input"])
        metrics.append(episode["grade"]["native_metrics"])
        history = episode["transitions"][0]["online"]["observation"]["action_history"]
        if history != (prefix if i == 0 and prefix is not None else ["search"]):
            raise ValueError("Branch spent an incorrect prefix budget")
        if i == 0 and first and episode["action_trace"][0] != first:
            raise ValueError("First action was not executed")
    if len(metrics) != (2 if source == "musique_full" else 1):
        raise ValueError("Incomplete native task or companion")
    q = (musique_pair(metrics) if len(metrics) == 2 else metrics[0])[QUALITY_AXES[source]]
    if not (
        q == value["quality"]
        and mean(inputs) == value["input"]
        and isclose(q - 0.05 * mean(inputs) / 2048, value["utility"], abs_tol=1e-12)
    ):
        raise ValueError("Actual terminal utility disagrees with reported value")


def check_roots(roots, folder):
    counters = Counter()
    for row in roots:
        acts = row["view"]["bindings"]
        p = np.exp(row["logp"])
        anchor = row["anchor"]
        if (
            row["role"] != "train"
            or row["continuation"] != f"pi{row['round'] - 1}"
            or row["environment"] != ENVIRONMENT
            or row["legal_mask"] != [True] * len(acts)
            or acts != row["online"]["actions"]
            or acts[anchor]["kind"] != "HANDOFF"
            or acts[anchor]["parameters"]
            or not np.isclose(p.sum(), 1, atol=1e-6)
        ):
            raise ValueError("Incorrect collection policy, menu or anchor")
        others = np.arange(len(p)) != anchor
        if others.any():
            mu = 0.5 / others.sum() + 0.5 * p[others] / p[others].sum()
            if len(row["draws"]) != 4 or not np.allclose(np.array(row["proposal"])[others], mu):
                raise ValueError("Registered proposal differs from the full frozen policy")
        elif row["draws"] or row["proposal"] is not None:
            raise ValueError("Forced terminal was sampled")
        counts = Counter(map(str, row["draws"]))
        if (
            (others.any() and row["proposal"][anchor] != 0)
            or counts != row["multiplicity"]
            or set(row["outcomes"]) != {str(anchor), *counts}
        ):
            raise ValueError("Sampled multiplicities or measured action set differs")
        for idx, outcome in row["outcomes"].items():
            check_terminal(
                outcome,
                row["source"],
                folder / "receipts",
                prefix=row["prefix"],
                first=acts[int(idx)]["id"],
            )
            counters["terminal_evaluations"] += 1
            counters["member_trajectories"] += len(outcome["members"])
        counters["roots"] += 1
        counters["iid_draws"] += len(row["draws"])
    return dict(counters)


def check_repeats(roots, directory):
    primaries = {r["root_id"]: r for r in roots if not r["independent"]}
    wires = 0
    max_logp = max_mu = 0.0
    for row in roots:
        obs = row["online"]["observation"]
        if (
            obs["action_history"] != row["prefix"]
            or obs["budget"]["remaining_control_steps"] != row["steps_remaining"]
            or obs["budget"]["remaining_reader_material_tokens"] != row["material_remaining"]
        ):
            raise ValueError("Saved prefix history or remaining resources differ")
        if not row["independent"]:
            continue
        primary = primaries[row["root_id"].removesuffix("-independent")]
        fields = (
            "source",
            "group",
            "task",
            "prefix",
            "view",
            "continuation",
            "environment",
            "draws",
            "origin",
        )
        if any(row[k] != primary[k] for k in fields):
            raise ValueError("Repeated root changed its sampled decisions")
        # Independent recomputation can batch the same frozen pairs differently.
        # Draws, bindings, traces and terminal wires must still agree exactly.
        max_logp = max(
            max_logp, max(abs(a - b) for a, b in zip(row["logp"], primary["logp"], strict=True))
        )
        if row["proposal"] is not None:
            max_mu = max(
                max_mu,
                max(abs(a - b) for a, b in zip(row["proposal"], primary["proposal"], strict=True)),
            )
        if max_logp > 2e-5 or max_mu > 2e-5:
            raise ValueError("Frozen probabilities changed outside the fit replay tolerance")
        for idx, outcome in row["outcomes"].items():
            for first, second in zip(
                primary["outcomes"][idx]["members"], outcome["members"], strict=True
            ):
                if first["response"] == second["response"]:
                    raise ValueError("Reader repeat reused a physical response")
                wires_for_pair = [
                    read_gzip(directory / (m["receipt"] + ".json.gz"))["reader_wire"]
                    for m in (first, second)
                ]
                if wires_for_pair[0] != wires_for_pair[1]:
                    raise ValueError("Reader repeat changed the actual wire")
                wires += 1
    return dict(
        independent_matching_wires=wires, max_abs_logp_error=max_logp, max_abs_proposal_error=max_mu
    )


def check_native_groups(project, db):
    from milai_lab.runners.control_r2_pool import read

    folder = project / "r3/stage-b"
    warm = read(project / "r3/warm-roster.json")["population"]
    spec = read(folder / "registration.json")
    train = [*warm, *(r for i in (1, 2) for r in read(folder / f"r{i}-roster.json"))]
    train_groups = {(r["source"], r["group"]) for r in train}
    dev_groups = {(r["source"], r["group"]) for r in spec["dev"]}
    kl_groups = {(r["source"], r["group"]) for r in spec["kl_observations"]}
    if train_groups & dev_groups or train_groups & kl_groups or dev_groups & kl_groups:
        raise ValueError("Fitting, KL controls and natural evaluation share a native group")
    seen = set()
    for rows, role in ((train, "train"), (spec["dev"] + spec["kl_observations"], "dev")):
        for row in rows:
            key = row["task"], row["source"], row["group"], role
            if key in seen:
                continue
            true = db.execute(
                "SELECT dataset,native_group,experiment_role,clean_role "
                "FROM experiment_tasks WHERE id=?",
                (row["task"],),
            ).fetchone()
            if tuple(true) != (
                row["source"],
                row["group"],
                role,
                "train" if role == "train" else "validation",
            ):
                raise ValueError("Task and native group do not belong to the registered split")
            seen.add(key)
    return dict(
        fit_native_groups=len(train_groups),
        kl_native_groups=len(kl_groups),
        dev_native_groups=len(dev_groups),
        unique_task_role_bindings=len(seen),
        overlapping_native_groups=0,
    )
