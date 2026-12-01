"""Freeze the common TRAIN imitation population before fitting any R3 head."""

from __future__ import annotations

import json
import random
import sqlite3
import zlib
from collections import defaultdict
from contextlib import closing

import torch

from milai_lab.datasets.memory_control_store import connect
from milai_lab.methods.pretrained_control import PretrainedControl
from milai_lab.runners.control_policy_iteration import read_gzip, write_gzip
from milai_lab.runners.control_r2_pool import publish

TEACHER = "weights/round-models/a11-f11-PQ-A-6000/checkpoint"
SOURCES = ("musique_full", "qasper", "personamem_v2")


def evidence_db(project):
    return sqlite3.connect(
        (project / "gte/evidence.sqlite").resolve().as_uri() + "?mode=ro", uri=True
    )


def warm_row(db, key):
    (data,) = db.execute("SELECT data FROM roots WHERE id=?", (key,)).fetchone()
    row = json.loads(zlib.decompress(data))
    prefix = row["root_state_id"][1:]
    if (
        row["split_role"] != "train"
        or row["online"]["observation"].setdefault("action_history", prefix) != prefix
    ):
        raise ValueError("Imitation requires a real TRAIN history")
    return row


def warm_roster(project, dataset, seed):
    dest = project / "r3/warm-roster.json"
    if dest.exists():
        saved = json.loads(dest.read_text())
        if saved["seed"] != seed or saved["dataset_run"] != dataset.run_id:
            raise ValueError("Imitation roster belongs to another dataset or seed")
        return saved
    rng = random.Random(seed)  # noqa: S311
    with closing(evidence_db(project)) as db, closing(connect(dataset.path)) as native:
        train = {
            r[0]: (r[1], r[2])
            for r in native.execute(
                "SELECT id,dataset,native_group FROM experiment_tasks WHERE "
                "experiment_role='train' AND clean_role='train'"
            )
        }
        groups = defaultdict(lambda: defaultdict(list))
        for key, tid, source, group in db.execute(
            "SELECT id,task_id,source,native_group FROM roots ORDER BY id"
        ):
            if train.get(tid) == (source, group):
                groups[source][group].append(key)
        roster = []
        for source in SOURCES:
            buckets = groups[source]
            for ids in buckets.values():
                rng.shuffle(ids)
            counts = defaultdict(int)
            seen = set()
            while buckets and min(counts[k] for k in ("support", "pq_a")) < 1000:
                order = list(buckets)
                rng.shuffle(order)
                for group in order:
                    key = buckets[group].pop()
                    if not buckets[group]:
                        del buckets[group]
                    row = warm_row(db, key)
                    identity = tuple(row["root_state_id"])
                    if identity in seen:
                        continue
                    seen.add(identity)
                    kind = (
                        "support"
                        if row.get("demo") and counts["support"] <= counts["pq_a"]
                        else "pq_a"
                    )
                    if counts[kind] == 1000:
                        continue
                    roster.append(
                        dict(
                            key=key,
                            source=source,
                            group=group,
                            task=int(row["task_id"]),
                            prefix=identity[1:],
                            teacher=kind,
                        )
                    )
                    counts[kind] += 1
                    if min(counts[k] for k in ("support", "pq_a")) == 1000:
                        break
    result = dict(
        seed=seed,
        dataset_run=dataset.run_id,
        population=roster,
        rule="up to 1000 per source and teacher, shuffled round-robin over native groups",
        teacher_checkpoint=str(project / TEACHER),
        teacher_lambda=0.1,
    )
    publish(dest, result)
    return result


def make_labels(project, dataset, seed, device):
    roster = warm_roster(project, dataset, seed)
    teacher = PretrainedControl.load(project / TEACHER, device=device).eval()
    out = project / "r3/warm-labels"
    with closing(evidence_db(project)) as db, torch.inference_mode():
        for start in range(0, len(roster["population"]), 64):
            dest = out / f"{start:04d}.json.gz"
            rows = roster["population"][start : start + 64]
            if dest.exists():
                if list(read_gzip(dest)) != [str(r["key"]) for r in rows]:
                    raise ValueError("Changed warm labels")
                continue
            labels = {}
            for item in rows:
                row = warm_row(db, item["key"])
                online = row["online"]
                action = (
                    row["demo"]
                    if item["teacher"] == "support"
                    else online["actions"][
                        teacher.net_values(online, 0.1).mean(dim=1).argmax().item()
                    ]["id"]
                )
                if action not in {a["id"] for a in online["actions"]}:
                    raise ValueError("Teacher action is unavailable")
                labels[item["key"]] = action
            write_gzip(dest, labels)
            print("labels", start + len(labels), flush=True)
