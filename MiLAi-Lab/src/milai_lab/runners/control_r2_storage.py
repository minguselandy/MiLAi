"""Close R2 epoch snapshots as verified, directly restorable lossless deltas on /cra."""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from milai_lab.harness.weight_delta_archive import CHUNK, archive_weight, restore_weight
from milai_lab.runners.control_r2_pool import parent_checkpoint, publish, read
from milai_lab.runners.pretrained_fit_closeout import fit_owner
from milai_lab.runners.v13_phase import phase_directory, phase_unit


def _sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _verified_delta(raw, base, output, final, workspace):
    # Keep raw intact until both the final payload and restoration metadata can be published.
    started, cpu = time.perf_counter(), time.process_time()
    with TemporaryDirectory(prefix=".delta-", dir=output) as temp:
        tmp = Path(temp)
        record = archive_weight(
            raw,
            base,
            tmp / "control.xor.gz",
            byte_planes=True,
            compression_level=3,
            restore_workspace=workspace,
            remove_original=False,
        )
        record.pop("metadata")
        record.update(
            original_path=str((final / "control.pt").absolute()),
            delta=str((final / "control.xor.gz").absolute()),
            compression_level=3,
            encode_and_verify_wall_s=time.perf_counter() - started,
            encode_and_verify_cpu_s=time.process_time() - cpu,
        )
        with (tmp / "control.xor.json").open("w") as f:
            json.dump(record, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp / "control.xor.gz", output / "control.xor.gz")
        os.replace(tmp / "control.xor.json", output / "control.xor.json")
        _sync_dir(output)
    return record


def save_epoch(model, directory, base, root, *, compact):
    if not compact:
        model.save(directory)
        return
    workspace = root / "staging/r2-publication"
    workspace.mkdir(parents=True, exist_ok=True)
    with (
        TemporaryDirectory(prefix=".native-", dir=workspace) as tmp,
        TemporaryDirectory(prefix=".epoch-", dir=directory.parent) as output,
    ):
        native = Path(tmp) / "checkpoint"
        model.save(native)
        pending = Path(output) / "checkpoint"
        pending.mkdir()
        shutil.copy2(native / "controller.json", pending / "controller.json")
        _verified_delta(native / "control.pt", base, pending, directory, workspace)
        pending.rename(directory)
        _sync_dir(directory.parent)


def compact_primary(root):
    """Only closed seed11 intermediate weights are eligible; the R1 base is read-only."""
    workspace = root / "staging/r2-publication"
    workspace.mkdir(parents=True, exist_ok=True)
    out = root / "r2"
    base = parent_checkpoint(root, 11) / "control.pt"
    results = []
    with phase_unit(phase_directory(out), "fit"):
        for arm in ("abs_s", "adv_s", "adv_x"):
            fit = out / "fits" / (arm + "-f11")
            if read(fit / "complete.json")["status"] != "completed":
                raise ValueError("Expected a closed R2 fit")
            with fit_owner(fit, fit):
                for epoch in (2, 4):
                    cp = fit / f"epoch-{epoch}"
                    raw = cp / "control.pt"
                    meta = cp / "control.xor.json"
                    if not meta.is_file():
                        record = _verified_delta(raw, base, cp, cp, workspace)
                    else:
                        record = read(meta)
                        if (
                            Path(record["base"]) != base
                            or Path(record["delta"]) != cp / "control.xor.gz"
                            or (cp / "control.xor.gz").stat().st_size != record["delta_bytes"]
                        ):
                            raise ValueError("Invalid retained archive")
                        if raw.exists():
                            # Reconcile interruption after publication and before reclaiming raw.
                            with TemporaryDirectory(dir=workspace) as temp:
                                restored = restore_weight(meta, Path(temp) / "control.pt")
                                with restored.open("rb") as a, raw.open("rb") as b:
                                    for x, y in zip(
                                        iter(lambda: a.read(CHUNK), b""),
                                        iter(lambda: b.read(CHUNK), b""),
                                        strict=True,
                                    ):
                                        if x != y:
                                            raise ValueError(
                                                "Existing archive cannot replace original"
                                            )
                    if raw.exists():
                        st = raw.stat()
                        if (st.st_size, st.st_mtime_ns) != (
                            record["logical_bytes"],
                            record["mtime_ns"],
                        ):
                            raise ValueError("Checkpoint changed after byte verification")
                        raw.unlink()
                        _sync_dir(cp)
                    results.append(record)
    publish(
        out / "primary-intermediate-storage.json",
        dict(
            archives=results,
            logical_bytes=sum(x["logical_bytes"] for x in results),
            durable_payload_bytes=sum(x["delta_bytes"] for x in results),
            sha_validation=False,
        ),
    )
