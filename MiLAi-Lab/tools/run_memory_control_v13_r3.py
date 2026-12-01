"""Run R3 on local model files and the frozen native Host."""

from __future__ import annotations

import argparse
import fcntl
import importlib.util
import os
import platform
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import torch

from milai_lab.datasets.memory_control_store import connect
from milai_lab.methods.memory_control_dataset import MemoryControlDataset
from milai_lab.methods.memory_token_policy import FrozenPairs
from milai_lab.runners.control_r2_pool import publish
from milai_lab.runners.control_r3_audit import stage_a
from milai_lab.runners.control_r3_fit import fit_warm
from milai_lab.runners.control_r3_host import hybrid_index
from milai_lab.runners.control_r3_resources import measure_invocation
from milai_lab.runners.control_r3_rollouts import MeasuredHost
from milai_lab.runners.control_r3_study import run_stage_b
from milai_lab.runners.control_r3_warm import make_labels
from milai_lab.runners.legal_suffix_curriculum import discover


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stage",
        choices=(
            "audit",
            "warm-labels",
            "qr-support",
            "warm-fit",
            "course",
            "replay",
            "score-course",
            "first-source",
            "pilot",
            "verify-resume",
            "report",
        ),
    )
    parser.add_argument("--root", type=Path, default=Path("/cra/milai-experiments/v13-qrag"))
    parser.add_argument(
        "--dataset", type=Path, default=Path("/cra/milai-datasets/memory_control_v1_2")
    )
    parser.add_argument("--device", default="cuda")
    parser.add_argument("--source", choices=("musique_full", "qasper", "personamem_v2"))
    parser.add_argument("--natural-only", action="store_true")
    parser.add_argument("--qr-updates", type=int, default=1)
    parser.add_argument("--qr-batch", type=int, default=3)
    parser.add_argument("--save-qr", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    base = root / "r3"
    base.mkdir(parents=True, exist_ok=True)
    if args.stage == "report":
        from diagnose_memory_control_v13_recall import admitted, task_evidence
        from milai_lab.runners.control_r3_coverage import coverage
        from milai_lab.runners.control_r3_evidence import check_native_groups
        from milai_lab.runners.control_r3_report import report

        ds = MemoryControlDataset(args.dataset)
        with closing(connect(ds.path)) as db:
            coverage(root, db, task_evidence, admitted)
            publish(base / "stage-b/native-group-audit.json", check_native_groups(root, db))
        report(root)
        # The R2 training environment and plotting environment are independently installed.
        plot_python = os.environ.get("MILAI_PLOT_PYTHON") or (
            sys.executable if importlib.util.find_spec("matplotlib") else "/usr/bin/python3"
        )
        subprocess.run(  # noqa: S603 -- local plotting entry, with separate path arguments
            [
                plot_python,
                str(Path(__file__).with_name("plot_memory_control_v13_r3.py")),
                str(base / "stage-b/results.json"),
            ],
            check=True,
            env={**os.environ, "MPLCONFIGDIR": str(base / "plot-cache")},
        )
        from render_memory_control_v13_r3_results import render

        destination = (
            Path(__file__).resolve().parents[1] / "docs/MILAI_MEMORY_CONTROL_V13_R3_RESULTS.md"
        )
        output = render(root)
        destination.write_text(output, encoding="utf-8")
        (base / "RESULTS.md").write_text(output, encoding="utf-8")
        return
    ds = MemoryControlDataset(args.dataset)
    lock_name = (
        "pilot" if args.stage in ("score-course", "first-source", "verify-resume") else args.stage
    )
    with (
        (base / (lock_name + ".lock")).open("a") as lock,
        closing(connect(ds.path)) as db,
        measure_invocation(base, args),
    ):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.stage == "qr-support":
            from diagnose_memory_control_v13_recall import task_evidence
            from milai_lab.runners.control_r3_support import train_support

            train_support(
                root,
                ds,
                db,
                args.device,
                task_evidence,
                updates=args.qr_updates,
                batch=args.qr_batch,
                persist=args.save_qr,
            )
            return
        if args.stage == "warm-labels":
            make_labels(root, ds, 11, args.device)
            return
        if args.stage == "course":
            discover(root, ds, db, hybrid_index(root, ds), 11)
            return
        enc = FrozenPairs(root / "models/gte-multilingual-reranker-base", args.device)
        if args.stage == "replay":
            from milai_lab.runners.control_r3_fit import verify_warm_features
            from milai_lab.runners.control_r3_replay import replay_choices

            verify_warm_features(root, ds, enc, 11)
            replay_choices(root, enc)
        elif args.stage == "audit":
            stage_a(root, ds, db, enc)
        elif args.stage == "warm-fit":
            fit_warm(root, ds, enc, 11)
        else:
            host = MeasuredHost(root, ds, db, hybrid_index(root, ds), enc)
            publish(
                host.out / "runtime.json",
                dict(
                    python=sys.executable,
                    version=platform.python_version(),
                    torch_version=torch.__version__,
                    device=str(enc.device),
                    gpu=torch.cuda.get_device_name(enc.device)
                    if enc.device.type == "cuda"
                    else None,
                    frozen_parameters=sum(p.numel() for p in enc.encoder.parameters()),
                ),
            )
            if args.stage == "verify-resume":
                from milai_lab.runners.control_r3_study import verify_completed_resume

                verify_completed_resume(root, host, 11)
            elif args.stage == "first-source":
                if not args.source:
                    raise ValueError("Select the registered source to collect")
                from milai_lab.runners.control_r3_study import first_source

                first_source(root, host, args.source, 11, args.natural_only)
            elif args.stage == "score-course":
                if not args.source or not (base / "stage-a.json.gz").is_file():
                    raise ValueError("Course scoring requires Stage A and a registered source")
                from milai_lab.runners.control_r3_fit import load_head
                from milai_lab.runners.control_r3_study import course, registration

                registration(root, host, 11)
                course(root, host, load_head(base / "pi0", enc), (args.source,))
            else:
                run_stage_b(root, host, 11)


if __name__ == "__main__":
    main()
