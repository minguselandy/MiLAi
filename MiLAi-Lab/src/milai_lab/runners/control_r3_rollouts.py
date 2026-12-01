"""Frozen, first-action-controlled episodes on independent forks of the real Host."""

from __future__ import annotations

import copy
import random
import time
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from statistics import mean

import numpy as np
import torch

from milai_lab.methods.control_observation import control_input
from milai_lab.methods.memory_token_policy import visible_observation
from milai_lab.methods.policy_iteration_objective import non_anchor_proposal
from milai_lab.runners.control_policy_iteration import (
    TerminalJob,
    companion_task,
    read_gzip,
    write_gzip,
)
from milai_lab.runners.control_r2_collection import IndependentReceipts
from milai_lab.runners.control_r3_host import HostRoot, public_json
from milai_lab.scorers.memory_control_episode_metrics import QUALITY_AXES
from milai_lab.scorers.memory_control_native import musique_pair

ENVIRONMENT = "r2-public-focus-rrf60/top32/menu8/2048/6/mtpi-v1"


def stream_seed(*parts):
    return int(np.random.SeedSequence(parts).generate_state(1)[0])


class Actor:
    def __init__(self, head, encoder, task, seed):
        self.head, self.encoder, self.task = head, encoder, task
        self.rng = torch.Generator().manual_seed(seed)
        self.trace = []

    @torch.no_grad()
    def distribution(self, online):
        v = visible_observation(self.encoder.tokenizer, online)
        pairs = self.encoder.encode(self.task, v)
        return v, self.head(v, pairs).log_softmax(0).detach().cpu()

    def choose(self, state, actions):
        view, logp = self.distribution(control_input(state, actions))
        i = torch.multinomial(logp.double().exp(), 1, generator=self.rng).item()
        self.trace.append(
            dict(ids=[a["id"] for a in view.bindings], logp=logp.tolist(), selected=i)
        )
        return actions[i].id


class MeasuredHost:
    def __init__(self, project, dataset, db, hybrid, encoder, limit=1200, study="stage-b"):
        self.out = project / "r3" / study
        self.out.mkdir(parents=True, exist_ok=True)
        self.db, self.dataset, self.hybrid, self.encoder = db, dataset, hybrid, encoder
        self.meter = IndependentReceipts(self.out / "receipts", dataset, db)
        self.limit = limit
        self.material_limit = 2048
        self.cache = {}

    def root(self, tid, role):
        key = tid, role, self.material_limit
        if key not in self.cache:
            task = self.db.execute(
                "SELECT * FROM experiment_tasks WHERE id=? AND experiment_role=?", (tid, role)
            ).fetchone()
            if task is None or (role == "train" and task["clean_role"] != "train"):
                raise ValueError("Task outside registered native role")
            if len(self.cache) >= 6:
                self.cache.pop(next(iter(self.cache)))
            self.cache[key] = (
                HostRoot.cached_train(
                    self.out.parent / "training-retrieval", self.dataset, self.db, task, self.hybrid
                )
                if role == "train"
                else HostRoot.cold(self.dataset, self.db, task, self.hybrid, self.material_limit)
            )
        return self.cache[key]

    def jobs(self, root, prefix, action_id, reference, key, action_seed, *, teacher=None):
        result = []
        peer = companion_task(self.db, root.task, role=root.task["experiment_role"])
        for member, participant in enumerate([root.task] + ([peer] if peer else [])):
            host = self.root(participant["id"], participant["experiment_role"]) if member else root
            session, menu = host.fork(("search",) if member else prefix)
            intervention = (
                next(a for a in menu if a.id == action_id)
                if not member and action_id is not None
                else None
            )
            actor = (
                teacher
                if teacher is not None
                else Actor(
                    reference, self.encoder, participant["id"], stream_seed(action_seed, member)
                )
            )
            setup = dict(host.setup, scored_focus_view_ids=list(host.focus))
            result.append(
                TerminalJob(
                    participant,
                    session,
                    actor,
                    11,
                    key + ("-peer" if member else ""),
                    intervention,
                    setup,
                    capture_transitions=True,
                )
            )
        return result

    def measure(self, jobs, *, repeat_from=None):
        prepared = []
        for job in jobs:
            if self.encoder:
                self.encoder.cache.clear()  # Independent task cold start at each episode.
                counters = dict(self.encoder.counts)
            start = time.perf_counter()
            record, pending = self.meter.prepare(job)
            if pending:
                record["costs"]["prepare_wall_ms"] = 1000 * (time.perf_counter() - start)
                if self.encoder:
                    record["costs"]["pair_counts"] = {
                        k: n - counters.get(k, 0) for k, n in self.encoder.counts.items()
                    }
                record["policy_choices"] = getattr(job.policy, "trace", [])
            if repeat_from:
                original = read_gzip(
                    self.meter.path(job.key.replace(repeat_from[0], repeat_from[1], 1))
                )
                if (
                    original["reader_wire"] != record["reader_wire"]
                    or original["action_trace"] != record["action_trace"]
                ):
                    raise ValueError("Independent Reader repeat diverged before the terminal wire")
            prepared.append((record, pending))
        if (
            self.meter.calls + sum(pending and bool(r["reader_wire"]) for r, pending in prepared)
            > self.limit
        ):
            raise ValueError("Stage Reader reserve exhausted")
        episodes = self.meter.measure_batch(jobs, prepared)
        records = []
        for job, ep in zip(jobs, episodes, strict=True):
            # A returned transport error is recoverable. Each attempt keeps its debit,
            # wire, and own receipt. An interrupted unknown exposure is never blindly resent.
            receipt_key = job.key
            if ep["status"] == "reader_error" and ep.get("reader_wire"):
                retry_job = replace(job, key=job.key + "-retry1")
                dest = self.meter.path(retry_job.key)
                if dest.is_file():
                    retry = read_gzip(dest)
                    if retry["reader_wire"] != ep["reader_wire"]:
                        raise ValueError("Retry changed a terminal wire")
                else:
                    if self.meter.calls >= self.limit:
                        raise ValueError("No reserve left for a recorded failed request")
                    retry = copy.deepcopy(ep)
                    retry.pop("reader_result", None)
                    retry["status"] = "ready"
                    retry["retry_of"] = job.key
                    retry = self.meter.measure_batch([retry_job], [(retry, True)])[0]
                ep, receipt_key = retry, retry_job.key
            costs = ep["costs"]
            response = (ep.get("reader_result") or {}).get("response", {})
            records.append(
                dict(
                    receipt=receipt_key,
                    response=response.get("id"),
                    status=ep["status"],
                    physical=ep["actual_requests"],
                    task=job.task["id"],
                    trace=ep["action_trace"],
                    wire_receipt=str(self.meter.path(receipt_key)),
                    grade=ep.get("grade"),
                    input=costs.get("reader_input_tokens"),
                    output=costs.get("reader_output_tokens"),
                    costs=costs,
                )
            )
        complete = all(
            r["grade"] is not None and r["response"] and r["input"] is not None for r in records
        )
        if not complete:
            return dict(missingness="unresolved", utility=None, members=records)
        source = jobs[0].task["dataset"]
        metrics = [r["grade"]["native_metrics"] for r in records]
        native = musique_pair(metrics) if source == "musique_full" else metrics[0]
        quality = native[QUALITY_AXES[source]]
        tokens = mean(r["input"] for r in records)
        return dict(
            missingness="complete",
            quality=quality,
            input=tokens,
            utility=quality - 0.05 * tokens / 2048,
            members=records,
        )

    def sample_root(self, reg, reference, checkpoint, round_id, *, repeat=False):
        prefix = list(reg["prefix"])
        key = f"r{round_id}-{reg['id']}"
        original_key = key
        if repeat:
            key += "-independent"
        path = self.out / "roots" / (key + ".json.gz")
        if path.exists():
            row = read_gzip(path)
            if (row["continuation"], row["environment"], row["task"], row["prefix"]) != (
                checkpoint,
                ENVIRONMENT,
                reg["task"],
                prefix,
            ):
                raise ValueError("Root recovery contract differs")
            if (row["source"], row["group"], row["action_seed"]) != (
                reg["source"],
                reg["group"],
                reg["seed"],
            ):
                raise ValueError("Changed native group or sampling seed on resume")
            return row
        root = self.root(reg["task"], "train")
        s, menu = root.fork(prefix)
        online = s.online(menu)
        sampler = Actor(reference, self.encoder, reg["task"], reg["seed"])
        view, logp = sampler.distribution(online)
        mu = non_anchor_proposal(logp, view.anchor) if len(menu) > 1 else None
        draws = (
            torch.multinomial(mu, 4, replacement=True, generator=sampler.rng).tolist()
            if mu is not None
            else []
        )
        row = dict(
            root_id=key,
            round=round_id,
            source=root.task["dataset"],
            group=root.task["native_group"],
            role="train",
            task=reg["task"],
            prefix=prefix,
            origin=reg["origin"],
            independent=repeat,
            continuation=checkpoint,
            environment=ENVIRONMENT,
            view=asdict(view),
            online=online,
            legal_mask=[True] * len(menu),
            anchor=view.anchor,
            logp=logp.tolist(),
            proposal=mu.tolist() if mu is not None else None,
            forced_terminal=mu is None,
            draws=draws,
            multiplicity=dict(Counter(draws)),
            action_seed=reg["seed"],
            material_remaining=2048 - s.used_tokens,
            steps_remaining=6 - len(prefix),
            outcomes={},
        )
        ids = [a.id for a in menu]
        for a in dict.fromkeys([view.anchor, *draws]):
            jobs = self.jobs(
                root, prefix, ids[a], reference, key + f"-a{a}", stream_seed(reg["seed"], a, 71)
            )
            if public_json(
                jobs[0].session.online(jobs[0].session.actions(jobs[0].session.state))
            ) != public_json(online):
                raise ValueError("Fork changed root observation")
            row["outcomes"][a] = self.measure(
                jobs, repeat_from=(key, original_key) if repeat else None
            )
        write_gzip(path, row)
        return row


def native_queue(db, role, source, seed):
    rows = db.execute(
        "SELECT id,native_group FROM experiment_tasks WHERE dataset=? AND experiment_role=? "
        "AND clean_role=? ORDER BY id",
        (source, role, "train" if role == "train" else "validation"),
    )
    by_group = defaultdict(list)
    for tid, group in rows:
        by_group[group].append(tid)
    rng = random.Random(seed)  # noqa: S311
    for ids in by_group.values():
        rng.shuffle(ids)
    while by_group:
        groups = list(by_group)
        rng.shuffle(groups)
        for group in groups:
            yield by_group[group].pop(), group
            if not by_group[group]:
                del by_group[group]
