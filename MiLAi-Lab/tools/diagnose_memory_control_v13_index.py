"""Compare two public-text indexes on the same frozen development pages and queries."""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from statistics import fmean

import numpy as np

from diagnose_memory_control_v13_recall import admitted, native_quality, task_evidence
from milai_lab.datasets.memory_control_report import write_json
from milai_lab.datasets.memory_control_store import connect
from milai_lab.memory.retrieval import flat_bm25_rank
from milai_lab.methods.dataset_corpus_runtime import CorpusPool
from milai_lab.methods.memory_control_dataset import MemoryControlDataset
from milai_lab.scorers.memory_control_episode_metrics import input_result

WIDTHS = (8, 16, 32)


def expanded_documents(pool):
    """Change searchable spans only; keep the focus ID and its normal public prefix."""
    units = []
    for unit in pool.documents:
        view = pool.views[unit["id"]]
        if view.context_id is None:
            units.append(unit)
        else:
            expanded = replace(view, ranges=pool.views[view.context_id].ranges)
            units.append({"id": view.id, "index_text": pool.search_text(expanded)})
    return units


def index_measurements(ds, population):
    rows = []
    totals = defaultdict(Counter)
    with closing(connect(ds.path)) as db:
        for spec in population["tasks"]:
            tid, source, group = spec["task_id"], spec["dataset"], spec["native_group"]
            task = db.execute(
                "SELECT * FROM experiment_tasks WHERE id=? AND experiment_role='dev'", (tid,)
            ).fetchone()
            if task is None or (task["dataset"], task["native_group"]) != (source, group):
                raise ValueError("Task differs from the registered development roster")
            pool = CorpusPool(db, task["root_id"])
            units = expanded_documents(pool)
            original = pool.rank(task["query"], max(WIDTHS))
            ranked = flat_bm25_rank(units, task["query"], max(WIDTHS), tokenization="unicode_v1")
            expanded = [u["id"] for u in ranked]
            totals[source]["tasks"] += 1
            totals[source]["indexed_pages"] += len(units)
            totals[source]["changed_index_text_pages"] += sum(
                a["index_text"] != b["index_text"]
                for a, b in zip(pool.documents, units, strict=True)
            )
            totals[source]["original_index_characters"] += sum(
                len(u["index_text"]) for u in pool.documents
            )
            totals[source]["expanded_index_characters"] += sum(len(u["index_text"]) for u in units)
            totals[source]["unchanged_top32_order"] += original == expanded
            # The query and both rankings are fixed before evidence enters the calculation.
            evidence = task_evidence(db, task, pool)
            if not evidence.sets:
                totals[source]["without_usable_annotation"] += 1
                continue
            rows.append(
                {
                    **spec,
                    "whole_pool": admitted(pool, pool.focus_ids, evidence),
                    "original": [admitted(pool, original[:k], evidence) for k in WIDTHS],
                    "expanded": [admitted(pool, expanded[:k], evidence) for k in WIDTHS],
                }
            )
    return rows, totals


def coverage(rows, source, previous, repeats, seed):
    selected = [r for r in rows if r["dataset"] == source]
    if len(selected) != previous["annotated"] or not selected:
        raise ValueError("Reference annotation support differs from this development run")
    groups = defaultdict(list)
    for row in selected:
        groups[row["native_group"]].append(row)
    ceiling = sum(r["whole_pool"] for r in selected)
    result = {
        "annotated": len(selected),
        "groups": len(groups),
        "whole_pool_reachable": ceiling,
        "at_width": {},
    }
    draws = np.random.default_rng(seed).integers(0, len(groups), size=(repeats, len(groups)))
    for i, k in enumerate(WIDTHS):
        first = sum(r["original"][i] for r in selected)
        second = sum(r["expanded"][i] for r in selected)
        if first != previous[f"reachable_{k}"]:
            raise ValueError(
                f"The original index does not reproduce the measured {source}/{k} reference"
            )
        if any((r["original"][i] or r["expanded"][i]) and not r["whole_pool"] for r in selected):
            raise ValueError("Candidate coverage exceeds the identical whole-pool ceiling")
        grouped = np.array(
            [
                [sum(r["expanded"][i] - r["original"][i] for r in members), len(members)]
                for members in groups.values()
            ]
        )
        sample = grouped[draws].sum(axis=1)
        interval = np.quantile(100 * sample[:, 0] / sample[:, 1], [0.025, 0.975])
        result["at_width"][str(k)] = {
            "original": first,
            "expanded": second,
            "both": sum(r["original"][i] and r["expanded"][i] for r in selected),
            "original_only": sum(r["original"][i] and not r["expanded"][i] for r in selected),
            "expanded_only": sum(r["expanded"][i] and not r["original"][i] for r in selected),
            "difference_points": 100 * (second - first) / len(selected),
            "paired_group_interval_95": interval.tolist(),
        }
    return result


def paid_quality(deployments, population, rows):
    members = defaultdict(list)
    for t in population["tasks"]:
        members[t["dataset"], t["native_group"]].append(t["task_id"])
    results = {}
    for name, summary in deployments.items():
        path = Path(summary["path"])
        if json.loads((path / "run.json").read_text())["status"] != "COMPLETED":
            raise ValueError(
                "Conditional quality requires an already closed development deployment"
            )
        protocol = json.loads((path / "protocol.json").read_text())
        other = protocol["population"]
        if any(
            other[k] != population[k]
            for k in ("role", "v13_role", "dataset_run_id", "tasks", "material_budget")
        ):
            raise ValueError("Paid deployment differs from the frozen DEV population")
        if protocol["arm"].get("deployment_scored_objects", 8) != WIDTHS[0]:
            raise ValueError("Conditional quality requires the original eight-candidate protocol")
        _, packets = input_result(path)
        strata = defaultdict(lambda: defaultdict(list))
        for row in rows:
            source, group, tid = row["dataset"], row["native_group"], row["task_id"]
            value = native_quality(source, packets[tid], members[source, group], packets)
            bucket = "reachable_8" if row["original"][0] else "outside_8"
            strata[source][bucket].append(value)
        results[name] = {}
        for source, split in strata.items():
            results[name][source] = {}
            for bucket, values in split.items():
                known = [v for v in values if v is not None]
                results[name][source][bucket] = {
                    "eligible_native_units": len(values),
                    "observed_native_units": len(known),
                    "quality_points": 100 * fmean(known) if known else None,
                }
    return results


def diagnose(data, registration, repeats=5000, seed=20261128):
    start = time.time_ns()
    cpu = time.process_time()
    rule = json.loads(registration.read_text())
    population = json.loads(Path(rule["roster"]).read_text())
    if population["role"] != "dev" or population["v13_role"] != "curve":
        raise ValueError("Index comparison is a development-curve diagnostic")
    ds = MemoryControlDataset(data)
    if ds.run_id != population["dataset_run_id"]:
        raise ValueError("Use the dataset bound to the development population")
    reference = json.loads(Path(rule["original_counts"]).read_text())
    rows, totals = index_measurements(ds, population)
    by_source = {
        s: coverage(rows, s, ref, repeats, seed)
        for s, ref in reference["candidate_admission"].items()
    }
    deployments = json.loads(Path(rule["deployments"]).read_text())["deployments"]
    quality = paid_quality(deployments, population, rows)
    return {
        "registration": str(registration),
        "dataset_run_id": ds.run_id,
        "registered_tasks": len(population["tasks"]),
        "widths": WIDTHS,
        "coverage": by_source,
        "index_work": totals,
        "annotated_tasks": rows,
        "original_paid_quality_by_original_reachability": quality,
        "bootstrap_repeats": repeats,
        "bootstrap_seed": seed,
        "started_ns": start,
        "finished_ns": time.time_ns(),
        "process_cpu_seconds": time.process_time() - cpu,
        "new_reader_calls": 0,
        "sha_validation": False,
        "scope": (
            "Complete annotated sets before operation and material caps. "
            "Native QA uses only original eight-candidate deployments. "
            "The alternative index is measured for retrieval coverage."
        ),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--registration", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    write_json(args.output, diagnose(args.data, args.registration))
