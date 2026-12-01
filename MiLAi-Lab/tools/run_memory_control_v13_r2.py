"""Run the registered stages of the conditional memory value study."""

from __future__ import annotations

import argparse
import fcntl
import os
import shlex
import subprocess
import sys
import time
from contextlib import ExitStack, closing
from pathlib import Path


def fit_pair(args):
    from milai_lab.runners.v13_phase import phase_directory, phase_unit, state

    devices = os.environ.get("CUDA_VISIBLE_DEVICES", "").split(",")
    if (
        len(devices) != 2
        or len(set(devices)) != 2
        or not all(devices)
        or args.peer_arm == args.arm
        or args.profile
        or args.device != "cuda"
        or args.no_set
    ):
        raise ValueError("Fit pairs require two explicit GPU bindings and two distinct full arms")
    phase = phase_directory(args.root / "r2")
    with phase_unit(phase, "fit") as fd, ExitStack() as processes:
        if fd is None or state(phase)["allow"] != ["fit"]:
            raise ValueError("A paired fit needs the project's exclusive fit-only window")
        if not (args.root / "r2/fits/profile-replayed-f11/complete.json").exists():
            env = dict(os.environ, CUDA_VISIBLE_DEVICES=devices[0], MILAI_R2_FIT_UNIT_FD=str(fd))
            subprocess.run(  # noqa: S603 -- fixed local training entry point
                [
                    sys.executable,
                    "-u",
                    __file__,
                    "fit",
                    "--root",
                    str(args.root),
                    "--dataset",
                    str(args.dataset),
                    "--profile",
                ],
                check=True,
                env=env,
                pass_fds=(fd,),
            )
        workers = []
        for arm, gpu in zip((args.arm, args.peer_arm), devices, strict=True):
            env = dict(os.environ, CUDA_VISIBLE_DEVICES=gpu, MILAI_R2_FIT_UNIT_FD=str(fd))
            cmd = [
                sys.executable,
                "-u",
                __file__,
                "fit",
                "--root",
                str(args.root),
                "--dataset",
                str(args.dataset),
                "--arm",
                arm,
                "--seed",
                str(args.seed),
            ]
            workers.append(processes.enter_context(subprocess.Popen(cmd, env=env, pass_fds=(fd,))))  # noqa: S603
        statuses = [w.wait() for w in workers]
        if any(statuses):
            raise RuntimeError(f"Fit-group worker exit codes {statuses}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stage",
        choices=(
            "prepare",
            "collect-pilot",
            "collect-main",
            "fit",
            "calibrate-cost",
            "evaluate",
            "report",
        ),
    )
    parser.add_argument("--root", type=Path, default=Path("/cra/milai-experiments/v13-qrag"))
    parser.add_argument(
        "--dataset", type=Path, default=Path("/cra/milai-datasets/memory_control_v1_2")
    )
    parser.add_argument("--arm", choices=("abs_s", "adv_s", "adv_x"), default="abs_s")
    parser.add_argument("--seed", choices=(11, 29, 47), type=int, default=11)
    parser.add_argument("--device", default="cuda")
    parser.add_argument("--profile", action="store_true")
    parser.add_argument("--measure-calibration-workload", action="store_true")
    parser.add_argument(
        "--study",
        choices=("primary", "tune", "controls", "retrieval", "brackets"),
        default="primary",
    )
    parser.add_argument("--peer-arm", choices=("abs_s", "adv_s", "adv_x"))
    parser.add_argument("--no-set", action="store_true")
    parser.add_argument("--close-accounts", action="store_true")
    parser.add_argument("--supplement-missing", action="store_true")
    parser.add_argument("--archive-intermediate", action="store_true")
    args = parser.parse_args()
    if args.stage in {"calibrate-cost", "evaluate"}:
        # Same CPU execution settings for all six primary arms and any retrieval transfer.
        os.environ.update(OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="4", OMP_NUM_THREADS="4")
    from milai_lab.datasets.memory_control_report import write_json
    from milai_lab.datasets.memory_control_store import connect
    from milai_lab.methods.memory_control_dataset import MemoryControlDataset
    from milai_lab.runners.control_r2_collection import collect
    from milai_lab.runners.control_r2_pool import d0_paths, parent_checkpoint, prepare_pool, publish

    project = args.root.resolve()
    if args.stage in {"calibrate-cost", "evaluate"}:
        import torch

        torch.set_num_threads(4)
        publish(
            project / "r2/natural-cpu.json",
            dict(torch_threads=4, openblas_threads=1, mkl_threads=4),
        )
    if args.archive_intermediate:
        if args.stage != "prepare":
            parser.error("--archive-intermediate requires prepare")
        from milai_lab.runners.control_r2_storage import compact_primary

        compact_primary(project)
        return
    if args.peer_arm:
        if args.stage != "fit":
            parser.error("--peer-arm requires fit")
        fit_pair(args)
        return
    dataset = MemoryControlDataset(args.dataset)
    from milai_lab.runners.control_r2_fit import ARMS, SOURCE_WEIGHT
    from report_memory_control_v13_r2 import GRID

    publish(
        project / "r2/protocol.json",
        dict(
            experiment="memory_control_v13_r2",
            source_base_commit="3c1318a2fc7e9bae7f855a09ccbcb2ae13573aa5",
            dataset_run=dataset.run_id,
            existing_dataset=str(args.dataset),
            parent_checkpoints={
                str(seed): str(parent_checkpoint(project, seed)) for seed in (11, 29, 47)
            },
            source_weights=SOURCE_WEIGHT,
            arms=list(ARMS),
            first_seed=11,
            repeat_seeds=[29, 47],
            continuation="pi0-fixedcontext-4",
            input_protocol="r2_shared_legal_state_v1",
            init="zero_only_final_quality_row",
            head_count=4,
            anchor="current_delivery",
            host_cost_scale=1912,
            model_input_limit=2048,
            reader_material_limit=2048,
            scored_candidates=8,
            max_operations=6,
            epochs=6,
            checkpoint_epochs=[2, 4, 6],
            evaluation_epoch=6,
            effective_root_batch=32,
            max_objects=8,
            max_padded_tokens=4096,
            precision="bf16_autocast_fp32_optimizer",
            optimizer="fused_AdamW",
            lr=0.00001,
            warmup_fraction=0.05,
            clip=1.0,
            weight_decay=0.01,
            lambda_grid=GRID,
            cost_target="source_macro_mean_B1_full_reader_input",
            tolerance=0.05,
            macro_sources=sorted(SOURCE_WEIGHT),
            gradient_calibration_batches=16,
            cross_gradient_share=0.25,
            relative_gradient_calibration_role="train",
            p1_requests=960,
            p2_requests=3204,
            p3_requests=5000,
            default_cycle_limit=9164,
            independent_confirmation_limit=14700,
            sha_validation=False,
        ),
    )
    run = project / "r2/commands" / f"{args.stage}-{time.time_ns()}.json"
    write_json(
        run,
        dict(
            cwd=os.getcwd(),
            command=shlex.join([sys.executable, *sys.argv]),
            dataset_run=dataset.run_id,
            root=str(project),
            devices=os.environ.get("CUDA_VISIBLE_DEVICES"),
            sha_validation=False,
        ),
    )
    if args.stage == "prepare":
        with (project / "r2/.prepare-fit.lock").open("a") as owner:
            fcntl.flock(owner, fcntl.LOCK_EX)
            with closing(connect(dataset.path)) as db:
                prepare_pool(project, dataset, db, d0_paths(project), project / "r2/d0")
            from milai_lab.runners.control_policy_iteration import read_gzip
            from milai_lab.runners.control_r2_inputs import audit_inputs, cache_inputs

            audit_inputs(project)
            cache_inputs(
                project,
                [Path(v["pack"]) for v in read_gzip(project / "r2/d0/roots.json.gz").values()],
                "d0",
            )
    elif args.stage == "fit":
        from milai_lab.runners.control_r2_fit import fit

        fit(
            project,
            dataset,
            args.arm,
            args.seed,
            args.device,
            profile=args.profile,
            no_set=args.no_set,
        )
    elif args.stage.startswith("collect-"):
        from milai_lab.runners.control_r2_accounting import account_stage

        if args.stage == "collect-main":
            account_stage(project, "collect-pilot")
        collect(project, dataset, args.stage)
        account_stage(project, args.stage)
    else:
        from report_memory_control_v13_r2 import calibrate_cost, evaluate, report_natural, suite

        if args.close_accounts:
            if args.stage != "report":
                parser.error("--close-accounts requires the report stage")
            from report_memory_control_v13_r2 import close_accounts

            close_accounts(project)
            return
        if args.measure_calibration_workload:
            if args.stage != "calibrate-cost" or args.study != "primary":
                parser.error("The resource replay applies to the frozen primary cost calibration")
            from report_memory_control_v13_r2 import measure_calibration_workload

            measure_calibration_workload(project, dataset, args.device)
            return
        cohort, tag, configs, exclude = suite(project, args.study, args.seed)
        if args.supplement_missing:
            if args.stage != "evaluate" or args.study != "tune":
                parser.error("Target a closed TUNE evaluation to supplement an interrupted first")
            from report_memory_control_v13_r2 import supplement_missing

            supplement_missing(project, dataset, tag, cohort)
            return
        if args.stage == "calibrate-cost":
            calibrate_cost(project, dataset, args.device, configs, tag)
        elif args.stage == "evaluate":
            evaluate(project, args.device, cohort, tag, exclude)
        else:
            report_natural(project, cohort, tag)


if __name__ == "__main__":
    main()
