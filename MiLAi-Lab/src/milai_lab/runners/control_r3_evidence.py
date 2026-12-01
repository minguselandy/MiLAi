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
