"""Run and resume the finite R1 first stage on the existing V13 experiment storage."""

from __future__ import annotations

import argparse
import fcntl
import os
import subprocess
import sys
from pathlib import Path

from run_memory_control_v13_rounds import OBJECTIVES, exposure, json_file

TOOLS = Path(__file__).resolve().parent


def first_stage(args):
    root = args.root.resolve()
    seed = args.seed
    tag = f"a{seed}-f{seed}"
    assets = root / "staging"
    warm = root / f"warm-{seed}"
    uniform = root / "collection" / f"a{seed}-PQ-U-6000"
    active = uniform.with_name(f"a{seed}-PQ-A-6000")
    storage = root / "weights/round-models"
    s1 = args.s1 or (
        assets / "gte/s1/checkpoint"
        if seed == 11
        else root / "weights" / f"s1-f{seed}" / "checkpoint"
    )
    data = Path(json_file(root / "rosters/curve-2048.json")["dataset_path"]).parent
    report = root / "r1"
    report.mkdir(exist_ok=True)
    if not os.environ.get("CUDA_VISIBLE_DEVICES"):
        raise ValueError("Use the device assigned to the controller in this resource window")
    if exposure(warm) != 2000 or json_file(warm / "progress.json").get("state") != "complete":
        raise ValueError("Expected the closed shared warm")

    def window(unit, command):
        with (report / f"{unit}-stage.log").open("ab") as log:
            subprocess.run(  # noqa: S603 -- fixed local experiment entries
                [
                    sys.executable,
                    TOOLS / "schedule_memory_control_v13_initial.py",
                    "--root",
                    root,
                    "--ref-result",
                    args.ref_result,
                    "--window",
                    unit,
                    "--",
                    sys.executable,
                    "-u",
                    *map(str, command),
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )

    def collect(directory, mode, extra=()):
        progress = directory / "progress.json"
        if progress.is_file() and json_file(progress).get("state") == "complete":
            if exposure(directory) != 4000:
                raise ValueError(f"Closed {directory} differs from the fixed 4k increment")
            return
        window(
            "pq",
            [
                "-m",
                "milai_lab.runners.control_policy_iteration",
                "--dataset",
                data,
                "--output",
                directory,
                "--seed",
                seed,
                "--round",
                1,
                "--calls",
                4000,
                "--window",
                8,
                "--budget",
                2048,
                "--utility-lambda",
                0.05,
                "--sampler",
                mode,
                "--pool-seed",
                seed * 100 + 1,
                "--shared-warm",
                warm,
                *extra,
            ],
        )

    def fit(methods):
        flags = [word for method in methods for word in ("--refit-method", method)]
        window(
            "fit",
            [
                TOOLS / "run_memory_control_v13_rounds.py",
                "--root",
                root,
                "--weights",
                storage,
                "--s1",
                s1,
                "--curve",
                root / "rosters/curve-2048.json",
                "--dataset",
                data,
                "--until",
                6000,
                "--acquisition-seed",
                seed,
                "--fit-seed",
                seed,
                "--frozen-data",
                "--refit-only",
                *flags,
            ],
        )

    with (report / ".first-stage.lock").open("a") as driver:
        fcntl.flock(driver, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not (report / "native-qr-resume-check.json").is_file():
            try:
                window("qr", [TOOLS / "verify_qrag_milai_r1_resume.py", "--root", root])
            except subprocess.CalledProcessError:
                print(
                    "QR resume check needs attention; continuing independent GTE work", flush=True
                )
        collect(uniform, "uniform")
        fit(["DQ", "PQ-U", "TIE-U", "NET-U"])
        collect(
            active,
            "structured",
            [
                "--sampler-checkpoint",
                storage / f"{tag}-warm-paired/checkpoint",
                "--reuse-from",
                uniform,
            ],
        )
        fit(["PQ-A"])
        window("qr", [TOOLS / "verify_qrag_milai_r1_resume.py", "--root", root])
        qr = root / f"qr-{seed}"
        qr_weights = root / "weights" / qr.name / "checkpoint-6000"
        window(
            "qr",
            [
                TOOLS / "run_qrag_milai_after_warm.py",
                "--root",
                root,
                "--calls",
                6000,
                "--seed",
                seed,
            ],
        )
        window(
            "qr",
            [
                TOOLS / "verify_qrag_milai_checkpoint.py",
                "--run",
                qr,
                "--checkpoint",
                qr_weights,
                "--device",
                "cuda:0",
            ],
        )
        window(
            "evaluate",
            [TOOLS / "evaluate_memory_control_v13_r1.py", "--root", root, "--seed", seed],
        )
        for method in [*OBJECTIVES, "QR"]:
            out = report / f"dev72-{method}-6000.json"
            model = qr_weights if method == "QR" else storage / f"{tag}-{method}-6000/checkpoint"
            flags = ["--backend", "qr"] if method == "QR" else ["--require-matched-continuation"]
            if out.exists() and json_file(out)["checkpoint"] == str(model):
                continue
            window(
                "evaluate",
                [
                    TOOLS / "diagnose_memory_control_v13_evidence.py",
                    "--output",
                    root / "evidence-diagnostic",
                    "score",
                    "--checkpoint",
                    model,
                    "--device",
                    "cuda" if method == "QR" else "cpu",
                    "--utility-lambda",
                    0.05,
                    "--result",
                    out,
                    *flags,
                ],
            )

        scores = report / "dev72-6k-summary.json"
        diagnostics = [name for name in [*OBJECTIVES, "QR"]]
        subprocess.run(  # noqa: S603 -- local offline readout
            [
                sys.executable,
                TOOLS / "report_memory_control_v13_r1_errors.py",
                "--capture",
                root / "evidence-diagnostic",
                "--out",
                scores,
                *(
                    value
                    for name in diagnostics
                    for value in ("--score", name, report / f"dev72-{name}-6000.json")
                ),
            ],
            check=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--ref-result", type=Path, required=True)
    parser.add_argument("--s1", type=Path, help="Original S1 parent path used by this seed")
    parser.add_argument("--seed", type=int, default=11)
    first_stage(parser.parse_args())
