"""Exercise a complete QR resume boundary using two already-paid native TRAIN batches."""

from __future__ import annotations

import argparse
import copy
import json
import os
import tempfile
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import torch

from milai_lab.datasets.memory_control_report import read_json, write_json
from milai_lab.datasets.memory_control_store import connect
from milai_lab.methods.qrag_dual_control import QragDualControl
from milai_lab.runners.control_policy_iteration import group_roster, read_gzip
from milai_lab.runners.qrag_milai_env import outcome_label
from milai_lab.runners.qrag_milai_train import (
    checkpoint,
    learning_rate,
    planned_updates,
    update_batch,
)
from milai_lab.runners.qrag_resume import restore_resume, save_resume


def verify(root, device):
    pilot = root / "qr-s0"
    cfg = read_json(pilot / "run.json")
    data = Path(cfg["dataset"])
    db_path = data / "memory_control.sqlite3" if data.is_dir() else data
    receipt_dir = pilot / "receipts"
    batches = []
    with closing(connect(db_path)) as db:
        roster = iter(group_roster(db, cfg["seed"]))
        total = planned_updates(db, cfg["seed"], 32, 24000, staged=True)
        for step in range(2):
            batch = []
            for offset in range(cfg["batch"]):
                pos = step * cfg["batch"] + offset
                source, group, primary = next(roster)
                packets = {
                    p["task_id"]: p
                    for path in receipt_dir.glob(f"step{step}_episode{pos}_*.json.gz")
                    for p in [read_gzip(path)]
                }
                first = packets.pop(primary)
                peer = next(iter(packets.values()), None)
                label = outcome_label(source, first, peer)
                if first["native_group_id"] != group or len(packets) != int(
                    source == "musique_full"
                ):
                    raise ValueError("Pilot receipt members do not match the native TRAIN group")
                costs = first["costs"]
                batch.append(
                    (
                        first,
                        label,
                        costs["reader_input_tokens"] + costs["reader_output_tokens"],
                        first["feedback_exposure"] + (peer["feedback_exposure"] if peer else 0),
                        f"{source}/{group}",
                    )
                )
            batches.append(batch)
    scale = read_json(root / "frozen-host-cost-scale.json")["scale"]
    params = SimpleNamespace(
        **{k: cfg[k] for k in ("seed", "td_lambda", "utility_lambda", "alpha")}
    )
    started = time.perf_counter()
    # This equality test isolates serialization from nondeterministic GPU reductions.
    # The formal trainer retains its registered kernel settings.
    if device.startswith("cuda"):
        os.environ["CUBLAS_WORKSPACE_CONFIG"] = ":4096:8"
    torch.use_deterministic_algorithms(True)
    torch.manual_seed(params.seed)
    model = QragDualControl(Path(cfg["backbone"]), device=device, cost_scale=scale).eval()
    target = copy.deepcopy(model).requires_grad_(False).eval()
    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=cfg["lr"],
        betas=(0.9, 0.98),
        eps=1e-6,
        weight_decay=0.001,
        foreach=False,
    )

    def update(n):
        for g in optimizer.param_groups:
            g["lr"] = learning_rate(cfg["lr"], n + 1, total)
        return update_batch(
            model,
            target,
            optimizer,
            [
                (first["transitions"], label["reader_quality"], cost)
                for first, label, cost, _, _ in batches[n]
            ],
            params,
        )

    first, second = batches
    paid = sum(x[3] for x in first)
    contract = dict(
        dataset_run_id=cfg["dataset_run_id"],
        schedule_calls=24000,
        planned_updates=total,
        scope="offline pilot-trajectory replay; two complete stored optimizer batches",
        cost_scale=scale,
        batch_size=len(first),
        formal_batch_size=32,
    )
    with tempfile.TemporaryDirectory(dir=root / "staging") as scratch:
        folder = Path(scratch)
        actor = folder / f"checkpoint-{paid}"
        update(0)
        checkpoint(
            model,
            actor,
            SimpleNamespace(
                run_id=cfg["dataset_run_id"], observation_protocol="semantic_nav_delta_v2"
            ),
            params,
            paid,
            1,
            {x[4] for x in first},
            first[-1][0],
            len(first) - 1,
        )
        save_resume(folder, actor, model, target, optimizer, contract, calls=paid)
        cpu_state = torch.get_rng_state()
        cuda_state = torch.cuda.get_rng_state(model.device) if model.device.type == "cuda" else None

        def boundary_values():
            values = []
            for key in (
                "state_tower.projection.weight",
                "action_tower.projection.weight",
                "future_cost.2.weight",
            ):
                param = model.get_parameter(key)
                slot = optimizer.state[param]
                for tensor in (
                    param,
                    target.get_parameter(key),
                    slot["exp_avg"],
                    slot["exp_avg_sq"],
                    slot["step"],
                ):
                    values.append(tensor.detach().flatten()[:32].cpu().clone())
            return values

        at_boundary = boundary_values()
        reference_loss = update(1)
        probe = second[-1][0]["transitions"][0]["online"]
        with torch.inference_mode():
            reference_scores = model.net(probe, params.utility_lambda).cpu()
        restored = restore_resume(
            folder,
            actor,
            model,
            target,
            optimizer,
            contract,
            SimpleNamespace(path=lambda key: receipt_dir / f"{key}.json.gz"),
            calls=paid,
        )
        if (
            not restored
            or restored["through_roster_position"] != len(first) - 1
            or restored["calls"] != paid
        ):
            raise ValueError("Native receipt cursor differs from the completed optimizer batch")
        for a, b in zip(at_boundary, boundary_values(), strict=True):
            torch.testing.assert_close(a, b, rtol=0, atol=0)
        torch.testing.assert_close(cpu_state, torch.get_rng_state(), rtol=0, atol=0)
        if cuda_state is not None:
            torch.testing.assert_close(
                cuda_state, torch.cuda.get_rng_state(model.device), rtol=0, atol=0
            )
        replayed_loss = update(1)
        with torch.inference_mode():
            replayed = model.net(probe, params.utility_lambda).cpu()
        with (root / "r1/qr-replay-attempts.jsonl").open("a") as stream:
            print(
                json.dumps(
                    dict(
                        time_ns=time.time_ns(),
                        deterministic=torch.are_deterministic_algorithms_enabled(),
                        reference_loss=reference_loss,
                        restored_loss=replayed_loss,
                        max_net_difference=float((replayed - reference_scores).abs().max()),
                        decision_equal=replayed.argmax().item() == reference_scores.argmax().item(),
                        checked_boundary_slices=len(at_boundary),
                        device=device,
                    )
                ),
                file=stream,
            )
        torch.testing.assert_close(replayed, reference_scores, rtol=0, atol=0)
        if reference_loss != replayed_loss:
            raise ValueError("Next real TD update changed after restoring the full state")
        return dict(
            contract=contract,
            previous_exposure=paid,
            next_exposure=paid + sum(x[3] for x in second),
            through_roster_position=restored["through_roster_position"],
            next_loss=replayed_loss,
            deterministic_validation_kernels=True,
            compared_model_target_and_adam_slices=len(at_boundary),
            actual_formal_kernel_recipe_unchanged=True,
            identical_replayed_scores=len(replayed),
            new_reader_calls=0,
            device=device,
            elapsed_seconds=time.perf_counter() - started,
            archive_bytes=(folder / f"resume-{paid}.pt").stat().st_size,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--device", default="cuda")
    args = parser.parse_args()
    result = args.root / "r1/native-qr-resume-check.json"
    if not result.exists():
        write_json(result, verify(args.root, args.device))
