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


def focus_hybrid_diagnostic(data, registration, output):
    import torch

    from milai_lab.methods.control_candidate_retrieval import HybridFocusRetrieval, phrase_order
    from milai_lab.runners.control_r2_pool import publish

    spec = json.loads(registration.read_text())
    roster = json.loads(Path(spec["roster"]).read_text())
    if (
        roster["role"] != "dev"
        or roster["v13_role"] not in {"curve", "tune"}
        or spec["widths"] != list(WIDTHS)
        or spec["reader_requests"] != 0
    ):
        raise ValueError("Expected a bounded three-source development retrieval diagnostic")
    publish(
        output.parent / (output.stem + "-protocol.json"),
        dict(registration=spec, task_roster=roster["tasks"], dataset_run=roster["dataset_run_id"]),
    )
    if output.exists():
        concluded = json.loads(output.read_text())
        if concluded.get("registration") != str(registration) or concluded.get(
            "registered_tasks"
        ) != len(roster["tasks"]):
            raise ValueError("Closed retrieval result differs from its declared roster")
        return concluded
    torch.set_num_threads(spec["cpu_threads"])
    dataset = MemoryControlDataset(data)
    if dataset.run_id != roster["dataset_run_id"]:
        raise ValueError("Unregistered native release")
    start, cpu = time.perf_counter(), time.process_time()
    hybrid = HybridFocusRetrieval(Path(spec["backbone"]), "cpu")
    ds_start = time.perf_counter() - start
    rows = []
    folder = output.parent / (output.stem + "-tasks")
    with closing(connect(dataset.path)) as db:
        for entry in roster["tasks"]:
            tid = entry["task_id"]
            target = folder / f"{tid}.json"
            if not target.is_file():
                task = db.execute(
                    "SELECT * FROM experiment_tasks WHERE id=? AND experiment_role='dev'", (tid,)
                ).fetchone()
                if not task or (task["dataset"], task["native_group"]) != (
                    entry["dataset"],
                    entry["native_group"],
                ):
                    raise ValueError("Native role mismatch")
                pool = CorpusPool(db, task["root_id"])
                query = task["query"]
                started = time.perf_counter()
                original = pool.rank(query, 32)
                base_ms = 1000 * (time.perf_counter() - started)
                started = time.perf_counter()
                lexical = phrase_order(pool, query)
                phrase_ms = 1000 * (time.perf_counter() - started)
                started = time.perf_counter()
                fused = hybrid.rank(pool, query, 32, lexical=lexical)
                dense_ms = 1000 * (time.perf_counter() - started)
                rankings = {"original": original, "phrase": lexical[:32], "hybrid": fused}
                if any(
                    len(v) != len(set(v)) or len(v) != min(32, len(pool.focus_ids))
                    for v in rankings.values()
                ):
                    raise ValueError("Candidate identity or quota changed")
                # Every ranking is fixed before the evaluation-only annotation is opened.
                evidence = task_evidence(db, task, pool)
                reach = (
                    {
                        m: [admitted(pool, ids[:w], evidence) for w in WIDTHS]
                        for m, ids in rankings.items()
                    }
                    if evidence.sets
                    else {}
                )
                publish(
                    target,
                    dict(
                        **entry,
                        focus_count=len(pool.focus_ids),
                        rankings=rankings,
                        coverage=reach,
                        whole_pool=admitted(pool, pool.focus_ids, evidence)
                        if evidence.sets
                        else None,
                        base_ms=base_ms,
                        phrase_ms=phrase_ms,
                        dense_fusion_ms=dense_ms,
                        annotation=evidence.marks,
                    ),
                )
            rows.append(json.loads(target.read_text()))
    sources = sorted({r["dataset"] for r in rows})
    result = {}
    for method in ("phrase", "hybrid"):
        by_source = {}
        for src in sources:
            group_rows = defaultdict(list)
            for row in rows:
                if row["dataset"] == src and row["coverage"]:
                    group_rows[row["native_group"]].append(row)
            selected = [r for group in group_rows.values() for r in group]
            by_source[src] = {}
            for i, w in enumerate(WIDTHS):
                differences = np.array(
                    [
                        [
                            sum(
                                int(r["coverage"][method][i]) - int(r["coverage"]["original"][i])
                                for r in group
                            ),
                            len(group),
                        ]
                        for group in group_rows.values()
                    ]
                )
                draws = np.random.default_rng(1201).integers(
                    len(differences), size=(5000, len(differences))
                )
                sample = differences[draws].sum(1)
                by_source[src][str(w)] = dict(
                    annotated=len(selected),
                    groups=len(group_rows),
                    original=sum(r["coverage"]["original"][i] for r in selected),
                    candidate=sum(r["coverage"][method][i] for r in selected),
                    paired_difference=float(differences[:, 0].sum() / len(selected)),
                    paired_group_interval95=np.quantile(
                        sample[:, 0] / sample[:, 1], [0.025, 0.975]
                    ).tolist(),
                )
        result[method] = dict(
            sources=by_source,
            macro_top8_difference=fmean(v["8"]["paired_difference"] for v in by_source.values()),
        )
    return dict(
        registration=str(registration),
        registered_tasks=len(rows),
        results=result,
        backend="local_gte_cls_cosine",
        cached_public_focus_texts=len(hybrid.vectors),
        cpu_threads=torch.get_num_threads(),
        setup_wall_s=ds_start,
        wall_s=time.perf_counter() - start,
        cpu_s=time.process_time() - cpu,
        compute_this_invocation=dict(hybrid.counters),
        ranked_pages=sum(r["focus_count"] for r in rows),
        new_reader_calls=0,
        sha_validation=False,
    )


def build_focus_index(data, registration, output):
    """Precompute query-independent embeddings. Exact public text is the only lookup key."""
    import gzip
    import tempfile

    import torch

    from milai_lab.methods.control_candidate_retrieval import HybridFocusRetrieval
    from milai_lab.runners.control_r2_pool import publish, read

    spec = read(registration)
    if read(registration.parent / "screen.json")["results"]["hybrid"]["macro_top8_difference"] <= 0:
        raise ValueError("No measured eight-view coverage gain for this index")
    torch.set_num_threads(spec["cpu_threads"])
    ds = MemoryControlDataset(data)
    encoder = HybridFocusRetrieval(Path(spec["backbone"]), "cpu")
    output_root = output.parent
    stages = [Path(spec["roster"]), Path(spec["roster"]).parent / "calibration-2048.json"]
    roster = []
    curve_count = len(read(stages[0])["tasks"])
    for p in stages:
        pop = read(p)
        if pop["role"] != "dev" or pop["dataset_run_id"] != ds.run_id:
            raise ValueError("Only registered public development corpora are eligible")
        roster.extend(pop["tasks"])
    publish(
        output_root / "index-source.json",
        dict(
            dataset_run=ds.run_id,
            model=encoder.model_identity(),
            rosters=list(map(str, stages)),
            source_tasks=roster,
            query_or_label_vectors=False,
        ),
    )
    final = output_root / "public-index"
    if final.is_dir():
        encoder.load_public_index(final, ds.run_id)
        return read(final / "manifest.json")
    parts = output_root / "index-work"
    parts.mkdir(exist_ok=True)
    start, cpu = time.perf_counter(), time.process_time()
    validated = changed = 0
    with closing(connect(ds.path)) as db:
        for i, row in enumerate(roster):
            task = db.execute(
                "SELECT * FROM experiment_tasks WHERE id=? AND experiment_role='dev'",
                (row["task_id"],),
            ).fetchone()
            if task is None or (task["dataset"], task["native_group"]) != (
                row["dataset"],
                row["native_group"],
            ):
                raise ValueError("Wrong public corpus role")
            pool = CorpusPool(db, task["root_id"])
            shard = parts / f"{i:04}"
            new = list(
                dict.fromkeys(
                    u["index_text"]
                    for u in pool.documents
                    if u["index_text"] not in encoder.vectors
                )
            )
            if shard.exists():
                meta = read(shard / "task.json")
                if meta["task"] != row or meta["texts"] != len(new):
                    raise ValueError("Resumed document cache changed membership")
                if new:
                    with gzip.open(shard / "texts.json.gz", "rt") as stream:
                        if json.load(stream) != new:
                            raise ValueError("Visible short text changed while building index")
                    vectors = np.load(shard / "vectors.npy", allow_pickle=False)
                    encoder.vectors.update(zip(new, vectors, strict=True))
            else:
                with tempfile.TemporaryDirectory(dir=parts) as temp:
                    pending = Path(temp) / "data"
                    pending.mkdir()
                    tick = time.perf_counter()
                    before = encoder.counters.copy()
                    if new:
                        vectors = encoder.encode(new, cache=True)
                        np.save(pending / "vectors.npy", vectors, allow_pickle=False)
                        with gzip.open(pending / "texts.json.gz", "wt", compresslevel=2) as stream:
                            json.dump(new, stream, ensure_ascii=False)
                    publish(
                        pending / "task.json",
                        dict(
                            task=row,
                            texts=len(new),
                            wall_s=time.perf_counter() - tick,
                            compute=dict(encoder.counters - before),
                        ),
                    )
                    pending.rename(shard)
            if i < curve_count:
                expected = read(output_root / "screen-tasks" / f"{row['task_id']}.json")[
                    "rankings"
                ]["hybrid"]
                actual = encoder.rank(pool, task["query"], 32)
                validated += 1
                changed += actual != expected
            write_json(
                parts / "progress.json",
                dict(
                    tasks=i + 1,
                    unique_texts=len(encoder.vectors),
                    checked_screen_rankings=validated,
                    changed=changed,
                ),
            )
    if changed:
        raise ValueError(
            f"{changed} frozen screening rankings changed on public index reconstruction"
        )
    with tempfile.TemporaryDirectory(dir=output_root) as temp:
        pending = Path(temp) / "public-index"
        pending.mkdir()
        texts = list(encoder.vectors)
        np.save(
            pending / "vectors.npy",
            np.stack([encoder.vectors[t] for t in texts]),
            allow_pickle=False,
        )
        with gzip.open(pending / "texts.json.gz", "wt", compresslevel=2) as stream:
            json.dump(texts, stream, ensure_ascii=False)
        manifest = dict(
            model=encoder.model_identity(),
            dataset_run=ds.run_id,
            texts=len(texts),
            dim=encoder.encoder.config.hidden_size,
            verified_top32_rankings=validated,
            changed=changed,
            preparation_wall_this_invocation_s=time.perf_counter() - start,
            preparation_cpu_this_invocation_s=time.process_time() - cpu,
            shard_receipts=str(parts),
            new_reader_requests=0,
            sha_validation=False,
        )
        publish(pending / "manifest.json", manifest)
        pending.rename(final)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--registration", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--focus-hybrid", action="store_true")
    parser.add_argument("--build-public-index", action="store_true")
    args = parser.parse_args()
    if args.focus_hybrid or args.build_public_index:
        import fcntl

        if args.focus_hybrid and args.build_public_index:
            parser.error("Choose either the retrieval diagnostic or the public index build")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.with_suffix(".lock").open("a") as owner:
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            run = build_focus_index if args.build_public_index else focus_hybrid_diagnostic
            write_json(args.output, run(args.data, args.registration, args.output))
    else:
        write_json(args.output, diagnose(args.data, args.registration))
