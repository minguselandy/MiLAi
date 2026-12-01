"""A provenance-preserving view of terminal packs from different pi0 collection rounds."""

from __future__ import annotations

import itertools
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from milai_lab.methods.control_cost_scale import load_host_cost_scale, require_same_host_cost_scale
from milai_lab.methods.pretrained_control import current_delivery_index as anchor_index
from milai_lab.runners.control_policy_iteration import read_gzip, write_gzip
from milai_lab.runners.pretrained_control_train import (
    validate_host_scale_protocol,
    validate_terminal_pack,
)

TARGET_FIELDS = (
    "dataset_run",
    "observation",
    "environment",
    "material_budget",
    "continuation_policy_id",
    "continuation_mode",
    "reader",
    "cost_unit",
)


def read(path):
    return json.loads(path.read_text())


def publish(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(value, indent=2, allow_nan=False) + "\n"
    if path.exists():
        if read(path) != json.loads(serialized):
            raise ValueError(f"Existing declaration differs at {path}")
        return
    tmp = path.with_suffix(".part")
    tmp.write_text(serialized)
    tmp.replace(path)


def d0_paths(root):
    return [root / "warm-11", root / "collection/a11-PQ-U-6000"]


def parent_checkpoint(root, seed):
    return root / "weights/round-models" / f"a11-f{seed}-DQ-6000/checkpoint"


def compatible_target(root, directories, dataset, seed=11):
    from milai_lab.runners.memory_control_outcome_run import comparison_protocol

    scale, source = load_host_cost_scale(root / "frozen-host-cost-scale.json")
    parent = parent_checkpoint(root, seed)
    fit = read(parent.parent / "run.json")
    if fit["status"] != "completed" or fit["contract"]["cost_scale"] != scale or scale != 1912:
        raise ValueError("Unexpected parent or Host cost scale")
    require_same_host_cost_scale(fit["contract"]["scale_source"], source)
    expected = dict(
        dataset_run=dataset.run_id,
        observation=dataset.observation_protocol,
        environment=dict(retrieval=32, scored=8, max_operations=6, gamma=1.0),
        material_budget=2048,
        continuation_policy_id="pi0-fixedcontext-4",
        continuation_mode="full_episode",
        reader=comparison_protocol(dataset, {"mode": "full_episode"}),
        cost_unit="incremental material tokens plus actual Reader input and output tokens",
    )
    provenance = []
    for directory in directories:
        protocol = read(directory / "round.json")
        if any(protocol[k] != expected[k] for k in TARGET_FIELDS):
            raise ValueError(f"Incompatible target in {directory}")
        validate_host_scale_protocol(source, protocol)
        if source["continuation_policy"] != protocol["continuation_policy_id"]:
            raise ValueError(f"Host scale continuation differs at {directory}")
        provenance.append(
            dict(
                directory=str(directory),
                collection_round=protocol["round"],
                sampler=protocol["sampler"],
                round_record=str(directory / "round.json"),
            )
        )
    return dict(
        schema="compatible_pool_target.v1",
        **expected,
        scale=scale,
        split_role="train",
        parent=str(parent),
        sources=provenance,
    )


def reconcile_outcome(row, outcome, paths):
    from milai_lab.runners.qrag_milai_env import outcome_label

    if not outcome["quality_observed"] and not outcome["future_cost_observed"]:
        return False
    if len(outcome["reader_receipt_ids"]) != 1:
        raise ValueError("Expected one focal terminal record")
    own = read_gzip(paths[0])
    peer = read_gzip(paths[1]) if len(paths) == 2 else None
    if own["task_id"] != row["task_id"] or own["native_group_id"] != row["native_group_id"]:
        raise ValueError("Terminal differs from the source root")
    if peer and (
        peer["native_group_id"] != own["native_group_id"] or peer["task_id"] == own["task_id"]
    ):
        raise ValueError("Native companion binding changed")
    truth = outcome_label(row["source"], own, peer)
    for key in (
        "reader_quality",
        "quality_observed",
        "immediate_cost",
        "future_cost",
        "future_cost_observed",
        "termination_reason",
        "reader_receipt_ids",
        "companion_receipt_id",
    ):
        if truth[key] != outcome[key]:
            raise ValueError(f"Stored {key} differs from terminal records at {paths[0]}")
    for key in ("reader_quality", "future_cost", "immediate_cost"):
        value = truth[key]
        if value is not None and (
            not math.isfinite(value) or value < 0 or (key == "reader_quality" and value > 1)
        ):
            raise ValueError(f"Invalid observed {key}")
    return True


def prepare_pool(root, dataset, db, directories, destination):
    target = compatible_target(root, directories, dataset)
    support, states, matches = Counter(), {}, defaultdict(list)
    reconciled = 0
    by_source = defaultdict(Counter)
    for source in target["sources"]:
        directory = Path(source["directory"])
        for path in sorted((directory / "packs").glob("*.json.gz")):
            row = read_gzip(path)
            validate_terminal_pack(row)
            task = db.execute(
                "SELECT dataset,native_group,experiment_role,clean_role FROM "
                "experiment_tasks WHERE id=?",
                (row["task_id"],),
            ).fetchone()
            if task is None or tuple(task) != (
                row["source"],
                row["native_group_id"],
                "train",
                "train",
            ):
                raise ValueError(f"Role or group mismatch: {path}")
            if row["continuation_policy_id"] != target["continuation_policy_id"] or (
                row["collection_round"] != source["collection_round"]
            ):
                raise ValueError(f"Row protocol mismatch: {path}")
            actions = row["online"]["actions"]
            ids = [a["id"] for a in actions]
            anchor = ids[anchor_index(actions)]
            observed = {}
            for o in row["outcomes"]:
                aid = o["first_action_id"]
                if aid not in ids or aid in observed:
                    raise ValueError(f"Invalid action in {path}")
                refs = [*o["reader_receipt_ids"]]
                if o.get("companion_receipt_id"):
                    refs.append(o["companion_receipt_id"])
                paths = [directory / "receipts" / (r + ".json.gz") for r in refs]
                if any(not p.is_file() for p in paths):
                    raise ValueError(f"Missing paid receipt: {path}")
                reconciled += reconcile_outcome(row, o, paths)
                observed[aid] = dict(
                    quality=o["reader_quality"],
                    quality_mask=o["quality_observed"],
                    future_cost=o["future_cost"],
                    cost_mask=o["future_cost_observed"],
                    immediate_cost=o["immediate_cost"],
                    receipt_paths=list(map(str, paths)),
                )
            key = row["root_state_id"]
            if key in states:
                # Identical real state, earliest primary, keep later outcomes as repeat references.
                prior = read_gzip(Path(states[key]["pack"]))
                if (prior["online"], prior["task_id"]) != (row["online"], row["task_id"]):
                    raise ValueError("State identity collision")
                states[key]["additional_packs"].append(str(path))
                continue
            states[key] = dict(
                source=row["source"],
                native_group=row["native_group_id"],
                task_id=row["task_id"],
                root=key,
                actions=actions,
                anchor=anchor,
                observed=observed,
                pack=str(path),
                additional_packs=[],
                collection_round=row["collection_round"],
                continuation=row["continuation_policy_id"],
            )
            repeat_path = directory / "repeats" / path.name
            if repeat_path.is_file():
                repeat = read_gzip(repeat_path)
                validate_terminal_pack(repeat)
                if any(
                    repeat.get(k) != row.get(k)
                    for k in (
                        "root_state_id",
                        "unit_id",
                        "task_id",
                        "native_group_id",
                        "online",
                        "candidate_view",
                        "collection_round",
                        "continuation_policy_id",
                        "split_role",
                    )
                ):
                    raise ValueError("Repeated outcome did not preserve its real legal state")
                for out in repeat["outcomes"]:
                    refs = [*out["reader_receipt_ids"]]
                    if out.get("companion_receipt_id"):
                        refs.append(out["companion_receipt_id"])
                    reconcile_outcome(
                        repeat,
                        out,
                        [directory / "repeat-receipts" / (r + ".json.gz") for r in refs],
                    )
                states[key]["additional_packs"].append(str(repeat_path))
            counts = by_source[row["source"]]
            counts["roots"] += 1
            counts["anchor_quality_observed"] += bool(observed.get(anchor, {}).get("quality_mask"))
            counts["quality_observations"] += sum(o["quality_mask"] for o in observed.values())
            counts["cost_observations"] += sum(o["cost_mask"] for o in observed.values())
            for a in actions:
                if a["kind"] == "READ":
                    ok = all(observed.get(k, {}).get("quality_mask") for k in (anchor, a["id"]))
                    matches[row["task_id"], a["id"]].append((key, bool(ok)))
                    support["quality_pairs"] += int(bool(ok))
                    ra, rh = observed.get(a["id"], {}), observed.get(anchor, {})
                    if (
                        ra.get("cost_mask")
                        and rh.get("cost_mask")
                        and all(record.get("immediate_cost") is not None for record in (ra, rh))
                    ):
                        incremental = (
                            ra["future_cost"]
                            + ra["immediate_cost"]
                            - rh["future_cost"]
                            - rh["immediate_cost"]
                        )
                        counts["observed_cost_pairs"] += 1
                        counts["negative_incremental_cost"] += incremental < 0
                    if ok:
                        delta = observed[a["id"]]["quality"] - observed[anchor]["quality"]
                        counts[
                            "positive" if delta > 0 else "negative" if delta < 0 else "tied"
                        ] += 1
                    else:
                        counts["offered_read_without_measured_pair"] += 1
            support["roots"] += 1
            support["cost_observed"] += sum(o["cost_mask"] for o in observed.values())
            support["quality_observed"] += sum(o["quality_mask"] for o in observed.values())
    across = []
    for (tid, aid), same in matches.items():
        for a, b in itertools.combinations(same, 2):
            across.append(
                dict(task=tid, action=aid, roots=[a[0], b[0]], four_observed=a[1] and b[1])
            )
            support["cross_state_offered"] += 1
            support["cross_state_four_observed"] += int(a[1] and b[1])
    write_gzip(destination / "cross-state-support.json.gz", dict(pairs=across))
    publish(destination / "terminal-reconciliation.json", dict(outcomes=reconciled))
    write_gzip(destination / "roots.json.gz", states)
    publish(destination / "support-by-source.json", dict(by_source))
    publish(destination / "target.json", target)
    publish(destination / "support.json", dict(support))
    return states


def audit_replays(root, dataset):
    """Compare actual Host continuations and complete Reader wires with paid terminal records."""
    import random
    from contextlib import closing

    from milai_lab.datasets.memory_control_store import connect
    from milai_lab.methods.memory_control import FixedContextMemoryPolicy
    from milai_lab.runners.control_policy_iteration import companion_task
    from milai_lab.runners.pretrained_control_train import restore_terminal_history
    from milai_lab.runners.qrag_milai_env import cold_root, collect_terminal

    origins = read(root / "r2/train-pool/target.json")["sources"]
    states = read_gzip(root / "r2/train-pool/roots.json.gz")
    groups = defaultdict(list)
    for row in states.values():
        path = Path(row["pack"])
        groups[path.parent.parent, row["source"]].append(path)
    policy = FixedContextMemoryPolicy(4)
    manifest = []
    companion_origins = set()

    def check(record, simulated):
        for k in ("reader_wire", "action_trace", "termination_reason", "immediate_cost"):
            if simulated[k] != record[k]:
                raise ValueError(f"Changed replay field {k} for {record['receipt_id']}")
        for k in ("reader_material_tokens", "incremental_material_tokens"):
            if record["costs"][k] != simulated["costs"][k]:
                raise ValueError(f"Changed material usage for {record['receipt_id']}")

    with closing(connect(dataset.path)) as db:
        for (directory, source), packs in sorted(groups.items()):
            selected = random.Random(20261201).sample(sorted(packs), min(16, len(packs)))  # noqa: S311
            for path in selected:
                row = restore_terminal_history(read_gzip(path))
                task = db.execute(
                    "SELECT * FROM experiment_tasks WHERE id=? AND experiment_role='train'",
                    (row["task_id"],),
                ).fetchone()
                history = row["online"]["observation"]["action_history"]
                pool = None
                for outcome in row["outcomes"]:
                    aid = outcome["first_action_id"]
                    session, actions, _ = cold_root(dataset, db, task, 2048, history, pool)
                    pool = session.pool
                    online = json.loads(json.dumps(session.online(actions)))
                    if online != row["online"]:
                        raise ValueError(
                            f"Current observation differs from paid root {row['root_state_id']}"
                        )
                    first = next(a for a in actions if a.id == aid)
                    rid = outcome["reader_receipt_ids"][0]
                    record = read_gzip(directory / "receipts" / (rid + ".json.gz"))
                    sim = collect_terminal(session, policy, record["reader_wire"]["seed"], first)
                    check(record, sim)
                    manifest.append(
                        dict(
                            root=row["root_state_id"],
                            source=source,
                            directory=str(directory),
                            receipt=rid,
                        )
                    )
                    peer = outcome.get("companion_receipt_id")
                    if peer and (directory, peer) not in companion_origins:
                        companion = companion_task(db, task)
                        peer_session, _, _ = cold_root(dataset, db, companion, 2048)
                        rec = read_gzip(directory / "receipts" / (peer + ".json.gz"))
                        check(
                            rec, collect_terminal(peer_session, policy, rec["reader_wire"]["seed"])
                        )
                        companion_origins.add((directory, peer))
    publish(
        root / "r2/continuation-replay-audit.json",
        dict(
            policy="FixedContextMemoryPolicy",
            reads=4,
            root_quota_per_source_and_round=16,
            source_rounds=origins,
            focal_replays=len(manifest),
            distinct_companion_receipts=len(companion_origins),
            checks=manifest,
            reader_requests=0,
        ),
    )
