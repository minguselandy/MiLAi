"""Offline evidence-coverage stratification for completed natural Reader results."""

from __future__ import annotations

from collections import Counter, defaultdict
from statistics import mean

from milai_lab.methods.dataset_corpus_runtime import CorpusPool
from milai_lab.runners.control_policy_iteration import read_gzip
from milai_lab.runners.control_r2_pool import publish, read
from milai_lab.runners.control_r3_warm import SOURCES


def coverage(project, db, task_evidence, admitted):
    folder = project / "r3/stage-b"
    population = read(folder / "registration.json")["dev"]
    result = defaultdict(list)
    counts = Counter()
    for i, unit in enumerate(population):
        rows = {
            name: read_gzip(folder / "dev" / f"{name}-{i}.json.gz")["measured"]
            for name in ("B0", "B1", "M")
        }
        hits = []
        for j, mem in enumerate(rows["M"]["members"]):
            choices = [v["members"][j]["costs"]["scored_focus_view_ids"] for v in rows.values()]
            if choices[1:] != choices[:-1]:
                raise ValueError("Frozen DEV arms received different ranked views")
            task = db.execute(
                "SELECT * FROM experiment_tasks WHERE id=? AND experiment_role='dev'",
                (mem["task"],),
            ).fetchone()
            pool = CorpusPool(db, task["root_id"])
            evidence = task_evidence(db, task, pool)
            if (
                unit["source"] == "musique_full"
                and not mem["grade"]["native_metrics"]["gold_answerable"]
            ):
                continue
            hits.append(admitted(pool, choices[0], evidence) if evidence.sets else None)
        status = (
            "unmapped"
            if any(x is None for x in hits)
            else "complete"
            if all(hits)
            else "incomplete"
        )
        counts[status] += 1
        result[unit["source"]].append(
            dict(
                task=unit["task"],
                group=unit["group"],
                coverage=status,
                quality={m: v["quality"] for m, v in rows.items()},
            )
        )
    summary = {}
    for s in SOURCES:
        rows = [r for r in result[s] if r["coverage"] == "complete"]
        summary[s] = dict(
            all_units=len(result[s]),
            complete_units=len(rows),
            native_quality_pp={
                m: 100 * mean(r["quality"][m] for r in rows) if rows else None
                for m in ("B0", "B1", "M")
            },
        )
    publish(
        folder / "recall-diagnostic.json",
        dict(
            marks=dict(counts),
            sources=summary,
            units=result,
            musique_rule="Answerable member defines menu coverage. Quality includes both members.",
        ),
    )
