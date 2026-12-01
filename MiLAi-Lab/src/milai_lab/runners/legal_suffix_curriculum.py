"""Find TRAIN suffixes whose original successful terminal can be replayed on the hybrid menu."""

from __future__ import annotations

import random
from collections import defaultdict
from pathlib import Path

from milai_lab.methods.memory_control import FixedContextMemoryPolicy
from milai_lab.runners.control_policy_iteration import read_gzip, write_gzip
from milai_lab.runners.control_r3_host import HostRoot
from milai_lab.runners.control_r3_warm import SOURCES
from milai_lab.runners.qrag_milai_env import collect_terminal


def candidates(project, source, seed):
    by_group = defaultdict(list)
    for r in read_gzip(project / "r2/d0/roots.json.gz").values():
        if r["source"] != source:
            continue
        pack = read_gzip(Path(r["pack"]))
        if pack["split_role"] != "train":
            raise ValueError("Course paths require TRAIN")
        prefix = r["root"].split("_", 1)[1].split("-")
        for o in pack["outcomes"]:
            aid = o["first_action_id"]
            path = prefix + o["action_trace"]
            if o["reader_quality"] is None or o["reader_quality"] < 0.5 or len(path) < 4:
                continue
            receipt = r["observed"].get(aid, {}).get("receipt_paths", [])
            if receipt and path[-1] == "handoff" and all(a != "handoff" for a in path[:-1]):
                by_group[r["native_group"]].append(
                    (r["task_id"], path, o["reader_quality"], receipt[0])
                )
    rng = random.Random(seed)  # noqa: S311
    groups = list(by_group)
    rng.shuffle(groups)
    for rows in by_group.values():
        rng.shuffle(rows)
    while groups:
        for group in groups:
            yield group, by_group[group].pop()
        groups = [g for g in groups if by_group[g]]


def transfer_path(root, old_focus, path):
    session, menu = root.fork()
    converted = ["search"]
    for old_id in path[1:-1]:
        # Resolve the historical action through its old Host menu, then match its actual view.
        old_session, old_menu = old_focus.fork(path[: len(converted)])
        old_action = next(a for a in old_menu if a.id == old_id)
        vid = old_session.pool.bound_view(old_session.focus, old_action)
        match = next(
            (
                a
                for a in menu
                if a.kind == "READ"
                and root.pool.bound_view(session.focus, a) == vid
                and bool(a.parameters.get("expand_context"))
                == bool(old_action.parameters.get("expand_context"))
            ),
            None,
        )
        if match is None or not session.take(match):
            return None, None
        converted.append(match.id)
        session.menu(6)
        menu = session.actions(session.state)
    handoff = next(a for a in menu if a.kind == "HANDOFF" and not a.parameters)
    return converted, collect_terminal(session, FixedContextMemoryPolicy(4), 11, handoff)


def discover(project, dataset, db, hybrid, seed, count=12):
    dest = project / "r3/course.json.gz"
    if dest.exists():
        return read_gzip(dest)
    output = {}
    for source in SOURCES:
        path = project / f"r3/course-{source}.json.gz"
        if path.exists():
            output[source] = read_gzip(path)
            continue
        accepted, alternatives, log = [], [], []
        used, seen = set(), set()
        for group, (tid, history, quality, receipt) in candidates(project, source, seed):
            if group in used or (tid, tuple(history)) in seen:
                continue
            seen.add((tid, tuple(history)))
            task = db.execute(
                (
                    "SELECT * FROM experiment_tasks WHERE id=? AND "
                    "experiment_role='train' AND clean_role='train'"
                ),
                (tid,),
            ).fetchone()
            if task is None or task["native_group"] != group:
                raise ValueError("Historical path has inconsistent native role")
            prev = read_gzip(Path(receipt))
            if not prev.get("grade") or prev["task_id"] != tid:
                raise ValueError("Missing scored historical terminal")
            root = HostRoot.cold(dataset, db, task, hybrid)
            original = HostRoot(
                dataset, db, task, root.pool, tuple(root.pool.rank(task["query"], 32)[:8]), {}
            )
            prefix, terminal = transfer_path(root, original, history)
            same = bool(terminal and terminal["reader_wire"] == prev["reader_wire"])
            log.append(
                dict(
                    task=tid,
                    group=group,
                    path=history,
                    receipt=receipt,
                    legal=bool(prefix),
                    exact_wire=same,
                )
            )
            if prefix and len(prefix) >= 3:
                item = dict(
                    task=tid,
                    group=group,
                    path=prefix,
                    old_path=history,
                    quality=quality,
                    receipt=receipt,
                    same_wire=same,
                    discovery="historical_full_episode",
                )
                if same:
                    accepted.append(item)
                    used.add(group)
                elif not any(x["group"] == group for x in alternatives):
                    alternatives.append(item)
            if len(accepted) >= count:
                break
            # Limited offline search, followed by prospectively scored TRAIN path discovery.
            if len(log) >= 96 and len(accepted) + len(alternatives) >= count:
                break
        output[source] = dict(paths=accepted, candidates=alternatives, attempts=log)
        write_gzip(path, output[source])
        print(
            "course",
            source,
            len(accepted),
            "exact",
            len(alternatives),
            "alternatives",
            len(log),
            flush=True,
        )
    write_gzip(dest, output)
    return output
