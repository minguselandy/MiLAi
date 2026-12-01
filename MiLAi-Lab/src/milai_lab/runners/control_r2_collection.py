"""Acquire paired live contexts with the registered Host, frozen policy and native Reader."""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from contextlib import closing
from itertools import combinations

from milai_lab.datasets.memory_control_report import write_json
from milai_lab.datasets.memory_control_store import connect
from milai_lab.methods.control_state_text import candidate_preview, evidence_text
from milai_lab.methods.memory_control import FixedContextMemoryPolicy
from milai_lab.runners.control_policy_iteration import (
    Receipts,
    TerminalJob,
    companion_task,
    read_gzip,
    write_gzip,
)
from milai_lab.runners.control_r2_pool import (
    anchor_index,
    compatible_target,
    d0_paths,
    parent_checkpoint,
    publish,
    read,
)
from milai_lab.runners.qrag_milai_env import MAX_OPERATIONS, cold_root, outcome_label
from milai_lab.runners.v13_phase import phase_directory, phase_unit

FAMILIES = ("natural", "complementary", "sufficiency")
SOURCES = ("musique_full", "qasper", "personamem_v2")


def task_queue(db, role, source, seed, excluded, group_use):
    rows = db.execute(
        "SELECT id,native_group FROM experiment_tasks WHERE experiment_role=? "
        "AND clean_role=? AND dataset=? ORDER BY id",
        (role, "validation" if role == "dev" else "train", source),
    )
    by_group = defaultdict(list)
    for task_id, group in rows:
        if task_id not in excluded and f"{source}/{group}" not in excluded:
            by_group[group].append(task_id)
    rng = random.Random(seed)  # noqa: S311
    groups = sorted(by_group)
    rng.shuffle(groups)
    for ids in by_group.values():
        rng.shuffle(ids)
    cap = (3 if source == "personamem_v2" else 2) if role == "train" else 1
    while groups:
        tier = min(group_use[g] for g in groups)
        for g in groups:
            if group_use[g] == tier and by_group[g]:
                yield by_group[g].pop(), g
        groups = [g for g in groups if group_use[g] < cap and by_group[g]]


def proposal(dataset, db, task, family, rng, *, match_budget_first=False):
    """Selection uses legal paths and public view identities. No terminal quality is available."""
    policy = FixedContextMemoryPolicy(4)
    s, menu, _ = cold_root(dataset, db, task, 2048)
    initial = s.pool
    original_actions = {a.id: a for a in menu}
    previews = {
        c["item_index"]: candidate_preview(c, {})
        for c in s.online(menu)["observation"]["pending_candidates"]
    }

    def describe(session, actions):
        return dict(
            prefix=list(session.prefix),
            remaining=2048 - session.used_tokens,
            reads={
                a.id: session.pool.bound_view(session.focus, a) for a in actions if a.kind == "READ"
            },
            opened=dict(session.opened),
            evidence=evidence_text(session.online(actions)["observation"]["visible_evidence"]),
        )

    if family == "complementary":
        # Two sibling reads can supply redundant or complementary text for the same next read.
        reads = [a for a in menu if a.kind == "READ" and not a.parameters.get("expand_context")]
        rng.shuffle(reads)
        states = []
        for a in reads if match_budget_first else reads[:5]:
            sibling, offered, _ = cold_root(dataset, db, task, 2048, ("search", a.id), initial)
            states.append(describe(sibling, offered))
    else:
        states = [describe(s, menu)]
        for _ in range(MAX_OPERATIONS - 2):
            chosen = next(a for a in menu if a.id == policy.choose(s.state, menu))
            if chosen.kind != "READ":
                break
            if not s.take(chosen):
                raise ValueError("Frozen policy failed a legal read")
            s.menu(MAX_OPERATIONS)
            menu = s.actions(s.state)
            states.append(describe(s, menu))
    options = []
    for left, right in combinations(states, 2):
        for aid in sorted(left["reads"].keys() & right["reads"].keys()):
            vid = left["reads"][aid]
            if vid != right["reads"][aid]:
                raise ValueError("Candidate view changed across paths")
            if family == "complementary":
                words = set(
                    previews.get(original_actions[aid].parameters["index"], "").lower().split()
                    if aid in original_actions
                    else ()
                )
                fractions = []
                for state in (left, right):
                    exposed = set(state["evidence"].lower().split())
                    fractions.append(len(words & exposed) / max(1, len(words | exposed)))
                rank = (
                    abs(fractions[0] - fractions[1]),
                    -abs(left["remaining"] - right["remaining"]),
                )
                if match_budget_first:
                    rank = (rank[1], rank[0])
            elif family == "sufficiency":
                rank = (len(left["prefix"]), len(right["prefix"]))
            else:
                rank = (int(len(left["prefix"]) > 1), rng.random())
            options.append((rank, rng.random(), left, right, aid, vid))
    if not options:
        return None
    _, _, left, right, aid, vid = max(options, key=lambda x: x[:2])
    return dict(
        prefixes=[left["prefix"], right["prefix"]],
        remaining=[left["remaining"], right["remaining"]],
        candidate_view=vid,
        action=aid,
        candidate_focus=initial.views[vid].object_id,
        level="R3" if vid not in s.focus else "R2",
    )


class IndependentReceipts(Receipts):
    """A repeated terminal is sent on the identical wire, even for an identical previous reply."""

    def match(self, job, record, *, peer):
        return None


def measure_unit(dataset, db, unit, directory, meter, *, repeat=False):
    task = db.execute(
        "SELECT * FROM experiment_tasks WHERE id=? AND experiment_role=?",
        (unit["task_id"], unit["role"]),
    ).fetchone()
    other = companion_task(db, task, role=unit["role"])
    policy = FixedContextMemoryPolicy(4)
    rows = []
    for side, prefix in enumerate(unit["prefixes"]):
        uid = str(task["id"]) + "_" + "-".join(prefix)
        session, menu, _ = cold_root(dataset, db, task, 2048, prefix)
        pool = session.pool
        online = session.online(menu)
        anchor = online["actions"][anchor_index(online["actions"])]["id"]
        actions = (anchor, unit["action"])
        labels = []
        for branch, aid in enumerate(actions):
            s, menu, setup = cold_root(dataset, db, task, 2048, prefix, pool)
            if s.online(menu) != online:
                raise ValueError("Public state changed on replay")
            first = next(a for a in menu if a.id == aid)
            if branch and s.pool.bound_view(s.focus, first) != unit["candidate_view"]:
                raise ValueError("Read target changed on replay")
            key = f"{unit['unit_id']}-{side}-{branch}"
            jobs = [TerminalJob(task, s, policy, 11, key, first, setup)]
            if other:
                peer, _, setup = cold_root(dataset, db, other, 2048)
                jobs.append(TerminalJob(other, peer, policy, 11, key + "-peer", setup=setup))
            prepared = [meter.prepare(job) for job in jobs]
            if repeat:
                for job, (record, _) in zip(jobs, prepared, strict=True):
                    prior = read_gzip(directory / "receipts" / (job.key + ".json.gz"))
                    if record["reader_wire"] != prior["reader_wire"]:
                        raise ValueError("Independent repeat changed wire")
            results = meter.measure_batch(jobs, prepared)
            label = outcome_label(task["dataset"], results[0], results[1] if other else None)
            labels.append(dict(label, first_action_id=aid))
        rows.append(
            dict(
                root_state_id=uid,
                task_id=task["id"],
                source=task["dataset"],
                native_group_id=task["native_group"],
                split_role=unit["role"],
                online=online,
                unit_id=unit["unit_id"],
                proposal_family=unit["family"],
                anchor_action_id=anchor,
                candidate_action_id=unit["action"],
                candidate_view=unit["candidate_view"],
                acquired_views=list(session.opened.values()),
                delivered_indices=list(session.ops.opened),
                remaining_material_tokens=2048 - session.used_tokens,
                comparisons=[[unit["action"], anchor]],
                equivalent_levels=[],
                continuation_mode="full_episode",
                continuation_policy_id="pi0-fixedcontext-4",
                collection_round=unit["round"],
                acquisition_method="conditional",
                outcomes=labels,
            )
        )
    for i, row in enumerate(rows):
        sub = "repeats" if repeat else "packs"
        write_gzip(directory / sub / (unit["unit_id"] + f"-{i}.json.gz"), row)
    adv = [
        r["outcomes"][1]["reader_quality"] - r["outcomes"][0]["reader_quality"]
        if all(o["quality_observed"] for o in r["outcomes"])
        else None
        for r in rows
    ]
    return dict(
        unit_id=unit["unit_id"],
        roots=[r["root_state_id"] for r in rows],
        local_quality_advantage=adv,
        complete=all(v is not None for v in adv),
        difference=adv[0] - adv[1] if all(v is not None for v in adv) else None,
    )


def collect(root, dataset, stage):
    pilot = stage == "collect-pilot"
    out = root / "r2"
    d0 = read_gzip(out / "d0/roots.json.gz")
    protocols = compatible_target(root, d0_paths(root), dataset)
    if protocols != read(out / "d0/target.json"):
        raise ValueError("D0 preparation differs")
    excluded_tasks = {v["task_id"] for v in d0.values()}
    dev_exclusions = set()
    for seed in (11, 29, 47):
        fit = read(parent_checkpoint(root, seed).parent / "run.json")["contract"]
        dev_exclusions.update(fit["fitted_groups"])
    for cohort in ("calibration", "curve", "tune"):
        dev_exclusions.update(
            f"{t['dataset']}/{t['native_group']}"
            for t in read(root / f"rosters/{cohort}-2048.json")["tasks"]
        )
    previous = [] if pilot else read(out / "collect-pilot/complete.json")["units"]
    if not pilot and not any(u["complete"] and u["role"] == "train" for u in previous):
        raise ValueError("No complete P1 TRAIN units")
    base = out / stage
    previous = [u for u in previous if u["role"] == "train"]
    excluded_tasks.update(u["task_id"] for u in previous)
    units = []
    with closing(connect(dataset.path)) as db, phase_unit(phase_directory(out), "pq"):
        for role in ("train", "dev") if pilot else ("train",):
            dest = base / role
            config = dict(
                read(d0_paths(root)[0] / "round.json"),
                round=2 if pilot else 3,
                sampler="conditional",
                split_role=role,
            )
            if not pilot:
                config["complementary_priority"] = (
                    "all_offered_siblings_closest_budget_then_text_overlap_difference"
                )
            publish(dest / "round.json", config)
            old = [p / "receipts" for p in d0_paths(root)] if role == "train" else []
            meter = Receipts(dest / "receipts", dataset, db, old)
            independent = IndependentReceipts(dest / "repeat-receipts", dataset, db)
            for nsource, source in enumerate(SOURCES):
                counts = (
                    (13, 13, 6)
                    if pilot and role == "train"
                    else (6, 7, 3)
                    if pilot
                    else (51, 51, 26)
                )
                families = [f for f, n in zip(FAMILIES, counts, strict=True) for _ in range(n)]
                seed = 120101 + nsource + 7 * int(pilot) + 19 * int(role == "dev")
                random.Random(seed).shuffle(families)  # noqa: S311
                usage = Counter(u["native_group"] for u in previous if u["source"] == source)
                excluded = excluded_tasks if role == "train" else dev_exclusions
                queue = task_queue(db, role, source, seed, excluded, usage)
                cohort = []
                for slot, family in enumerate(families):
                    name = f"{role}-{source}-{slot if pilot else slot + 32:03}"
                    path = dest / "units" / (name + ".json")
                    # Regenerate the deterministic, outcome-blind roster on restart.
                    for tid, proposed_group in queue:
                        task = db.execute(
                            "SELECT * FROM experiment_tasks WHERE id=?", (tid,)
                        ).fetchone()
                        if task["native_group"] != proposed_group:
                            raise ValueError("Group roster changed")
                        group = task["native_group"]
                        pair = proposal(
                            dataset,
                            db,
                            task,
                            family,
                            random.Random(seed + tid),  # noqa: S311
                            match_budget_first=not pilot,
                        )
                        if pair:
                            break
                    else:
                        break
                    usage[group] += 1
                    unit = dict(
                        unit_id=name,
                        task_id=tid,
                        native_group=group,
                        source=source,
                        role=role,
                        family=family,
                        round=config["round"],
                        **pair,
                    )
                    publish(path, unit)
                    result_path = dest / "targets" / (name + ".json")
                    if not result_path.exists():
                        publish(result_path, measure_unit(dataset, db, unit, dest, meter))
                    cohort.append(
                        dict(unit, **{k: v for k, v in read(result_path).items() if k != "unit_id"})
                    )
                    write_json(
                        base / "progress.json",
                        dict(
                            role=role,
                            source=source,
                            slot=slot,
                            actual_requests_in_role=meter.new_requests,
                            task_id=tid,
                        ),
                    )
                units.extend(cohort)
                # P1 repeats are balanced across roles, with equal per-source totals.
                count = 2 if pilot else 8
                complete = [u for u in cohort if u["complete"]]
                for unit in random.Random(seed + 1024).sample(complete, min(count, len(complete))):  # noqa: S311
                    path = dest / "repeat-targets" / (unit["unit_id"] + ".json")
                    if not path.exists():
                        publish(
                            path, measure_unit(dataset, db, unit, dest, independent, repeat=True)
                        )
    publish(base / "complete.json", dict(stage=stage, units=units, sha_validation=False))
