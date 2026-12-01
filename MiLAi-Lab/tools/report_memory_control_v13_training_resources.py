"""Inventory recorded controller training resources without loading any model tensors."""

from __future__ import annotations


def training_resource_inventory(root):
    """Read the unique retained fitting jobs and training collection meters at this snapshot."""
    from report_memory_control_v13_curves import (
        collection_window_usage,
        fit_window_usage,
        qr_gpu_usage,
        read,
    )

    fits, collections, online = {}, {}, {}
    weights = root / "weights"
    seen = set()

    def registered_directories(candidates, filename):
        for directory in sorted(candidates):
            if not (directory / filename).is_file():
                continue
            stat = directory.stat()
            identity = stat.st_dev, stat.st_ino
            if identity not in seen:
                seen.add(identity)
                yield directory

    candidates = [*weights.glob("s1*"), *(weights / "round-models").glob("*")]
    for directory in registered_directories(candidates, "run.json"):
        info = read(directory / "run.json")
        contract = info["contract"]
        fits[str(directory.relative_to(root))] = dict(
            status=info["status"],
            objective=contract["supervision_mode"],
            fit_seed=contract["seed"],
            measured_loop_seconds=info.get("wall_seconds"),
            completed_updates=info.get("optimizer_updates"),
            root_exposures=info.get("roots"),
            peak_allocated_bytes=info.get("cuda_peak_bytes"),
            job_window=fit_window_usage(directory),
        )
    round_dirs = [
        *root.glob("warm-*"),
        *(root / "collection").glob("*"),
        *(root / "r1/collection").glob("*"),
    ]
    for directory in registered_directories(round_dirs, "round.json"):
        meters = [read(p) for p in sorted((directory / "compute").glob("*.json"))]
        values = collection_window_usage(directory)
        progress = directory / "progress.json"
        values["collection_state"] = (
            read(progress).get("state", "open") if progress.is_file() else None
        )
        for field in (
            "wall_seconds",
            "preallocation_phase_wait_seconds",
            "controller_forward_gpu_ms",
        ):
            recorded = [w[field] for w in meters if w.get(field) is not None]
            values[field] = sum(recorded) if recorded else None
            values[field + "_metered_invocations"] = len(recorded)
        collections[str(directory.relative_to(root))] = values
    for directory in registered_directories(root.glob("qr-*"), "run.json"):
        if read(directory / "run.json").get("batch_unit") != "clean native task trajectories":
            continue
        updates = sorted((directory / "updates").glob("*.json"), key=lambda p: int(p.stem))
        if updates:
            last = read(updates[-1])
            online[str(directory.relative_to(root))] = dict(
                boundary=str(updates[-1]),
                feedback_calls=last["feedback_calls"],
                recorded_wall_seconds=last.get("wall_seconds"),
                **qr_gpu_usage(last),
            )
    references = {}
    for source in sorted((root / "ref").glob("*/*/reference-result.json")):
        record = read(source)
        references[str(source.relative_to(root))] = {
            key: record.get(key)
            for key in (
                "one_gpu_training_job_hours",
                "one_gpu_retrieval_job_hours",
                "known_ref_gpu_job_hours_including_prior_work",
                "recorded_parked_seconds",
                "peak_gpu_allocated_bytes",
                "resource_unit",
            )
        }
    fit_windows = [v["job_window"] for v in fits.values()]
    fit_hours = [v["measured_hours"] for v in fit_windows if v["closed_invocations"]]
    collection_hours = [
        v["measured_hours"] for v in collections.values() if v["measured_hours"] is not None
    ]
    return dict(
        fits=fits,
        collections=collections,
        online_qr=online,
        published_reference_jobs=references,
        observed_fit_job_gpu_hours=sum(fit_hours) if fit_hours else None,
        all_fit_job_windows_covered=bool(fits)
        and all(v["status"] == "completed" and v["job_window"]["complete"] for v in fits.values()),
        observed_collection_controller_gpu_hours=sum(collection_hours)
        if collection_hours
        else None,
        all_collection_gpu_windows_covered=bool(collections)
        and all(v["complete"] for v in collections.values()),
        scope="Retained S1 and outcome fits, warm/round collections, and online QR boundaries. "
        "Shared fitted prefixes enter once. Reference results include their own prior-run scope. "
        "Job residence, forward milliseconds, waiting and loop wall times are distinct measures.",
    )
