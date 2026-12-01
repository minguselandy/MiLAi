"""Persist deterministic controller inputs next to their immutable terminal pack references."""

from __future__ import annotations

import gzip
import json
import random
import time
from collections import Counter, defaultdict
from pathlib import Path

from transformers import AutoTokenizer

from milai_lab.methods.control_numeric import numeric_rows, preflight_tokens
from milai_lab.methods.control_state_text import control_sequences
from milai_lab.runners.control_policy_iteration import read_gzip, write_gzip
from milai_lab.runners.control_r2_pool import anchor_index, parent_checkpoint, publish, read
from milai_lab.runners.pretrained_control_train import restore_terminal_history


def cached_row(tokenizer, path, *, no_set=False, trace=None):
    row = restore_terminal_history(read_gzip(path))
    online = row["online"]
    actions = online["actions"]
    ids = [a["id"] for a in actions]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate menu action")
    sequences, owners, levels = control_sequences(
        tokenizer, online, 2048, no_set=no_set, trace=trace
    )
    _, features = numeric_rows(online)
    measured = {o["first_action_id"]: o for o in row["outcomes"]}
    costs = [preflight_tokens(a, r) for a, r in zip(actions, features, strict=True)]
    for aid, o in measured.items():
        if (
            o["immediate_cost"] is not None
            and abs(costs[ids.index(aid)] - o["immediate_cost"]) > 1e-5
        ):
            raise ValueError(f"Host preflight disagrees with observed immediate cost in {path}")
    candidate = row.get("candidate_action_id")
    return dict(
        root=row["root_state_id"],
        path=str(path),
        source=row["source"],
        task=row["task_id"],
        group=row["native_group_id"],
        role=row["split_role"],
        unit=row.get("unit_id"),
        pair_action=ids.index(candidate) if candidate else None,
        candidate_view=row.get("candidate_view"),
        sequences=sequences,
        owners=owners,
        levels=levels,
        features=features,
        anchor=anchor_index(actions),
        ids=ids,
        read=[a["kind"] == "READ" for a in actions],
        quality=[measured.get(a, {}).get("reader_quality") for a in ids],
        cost=[measured.get(a, {}).get("future_cost") for a in ids],
        immediate=costs,
    )


def cache_inputs(root, paths, tag, *, no_set=False):
    out = root / "r2"
    backbone = Path(read(parent_checkpoint(root, 11) / "controller.json")["backbone"])
    tokenizer = AutoTokenizer.from_pretrained(str(backbone), local_files_only=True)
    folder = out / ("noset-cache" if no_set else "cache")
    folder.mkdir(exist_ok=True)
    tag += "-replayed-history"
    dest = folder / (tag + ".jsonl.gz")
    spec = dict(
        protocol="r2_shared_legal_state_v1",
        limit=2048,
        no_set=no_set,
        tokenizer=str(backbone),
        tokenizer_class=type(tokenizer).__name__,
        vocabulary=len(tokenizer),
        packs=[str(p) for p in paths],
    )
    publish(folder / (tag + "-inputs.json"), spec)
    sources = [*paths, backbone / "tokenizer.json", backbone / "tokenizer_config.json"]
    publish(
        folder / (tag + "-source-versions.json"),
        [(str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in sources],
    )
    if dest.exists():
        return dest
    started, cpu = time.perf_counter(), time.process_time()
    part = dest.with_suffix(".part")
    with gzip.open(part, "wt", compresslevel=2) as stream:
        for path in paths:
            row = cached_row(tokenizer, path, no_set=no_set)
            stream.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")
    part.replace(dest)
    publish(
        folder / (tag + "-preparation.json"),
        dict(
            roots=len(paths),
            wall_s=time.perf_counter() - started,
            cpu_s=time.process_time() - cpu,
            encoded_bytes=dest.stat().st_size,
        ),
    )
    return dest


def audit_inputs(root):
    out = root / "r2"
    backbone = read(parent_checkpoint(root, 11) / "controller.json")["backbone"]
    tokenizer = AutoTokenizer.from_pretrained(backbone, local_files_only=True)
    groups = defaultdict(list)
    for r in read_gzip(out / "d0/roots.json.gz").values():
        groups[r["source"]].append(r)
    samples = []
    for source, roots in sorted(groups.items()):
        for r in random.Random(11).sample(roots, 16):  # noqa: S311
            samples.append(
                (
                    r["root"],
                    source,
                    restore_terminal_history(read_gzip(Path(r["pack"])))["online"],
                    "train",
                    None,
                )
            )
    cases = read(root / "r1/policy-a11-f11-12000/observed-context-reversals.json")["by_method"]
    seen = set()
    for method, v in cases.items():
        for c in v["cases"]:
            file = (
                root / f"r1/aligned-evidence/a11-{method}-12000/pairs" / f"{c['task_id']}.json.gz"
            )
            pair = read_gzip(file)
            for s in pair["states"]:
                key = (pair["task_id"], s["prefix"], pair["candidate"])
                if key in seen:
                    continue
                seen.add(key)
                samples.append(
                    (list(key), pair["dataset"], s["online"], "r1_reversal", pair["candidate"])
                )
    records, stats = [], Counter()
    for key, source, online, role, candidate in samples:
        trace = []
        tokens, _, _ = control_sequences(tokenizer, online, 2048, trace=trace)
        for ids, t in zip(tokens, trace, strict=True):
            if candidate and candidate not in t["action_ids"]:
                continue
            for name in ("Delivered", "Acquired only", "Proposed object"):
                v = t["fields"][name]
                stats[f"{role}/{name}/sequences"] += 1
                stats[f"{role}/{name}/truncated"] += int(v["retained_prefix"] < v["available"])
            records.append(dict(key=key, source=source, role=role, token_ids=ids, **t))
    write_gzip(out / "visibility/replayed/retained.json.gz", {"records": records})
    publish(
        out / "visibility/replayed/summary.json",
        dict(counts=dict(stats), r1_unique_states=len(seen), train_states=48, sha_validation=False),
    )
