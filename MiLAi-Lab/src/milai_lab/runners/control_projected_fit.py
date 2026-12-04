"""Fit a real MiLAi memory-token head to measured local policy targets.

This adapter consumes TRAIN panels from the existing legal Host collector. It
does not call the Reader, manufacture rewards, repair teacher transfer, or claim
that target fitting establishes natural-task improvement. Selection groups are
disjoint native TRAIN groups; final DEV/confirmation outcomes are not accepted.
"""

from __future__ import annotations

import copy
import json
import math
import os
import random
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import torch

from milai_lab.methods.terminal_policy_projection import project_local_policy
from milai_lab.runners.control_r3_fit import load_view, weights


IDENTITY_FIELDS = (
    "reference_policy_id", "continuation_policy_id", "environment", "reader_window_id"
)


@dataclass
class _Example:
    row: dict
    view: Any
    features: torch.Tensor
    reference_logp: torch.Tensor
    target: torch.Tensor
    selected: torch.Tensor
    utility: torch.Tensor
    projection: dict
    weight: float = 1.0


def _json_value(value):
    return json.loads(json.dumps(value, allow_nan=False))


def _prepare(reference, encoder, rows, expected, partition, beta, kl_cap):
    result, groups, root_ids, contracts = [], set(), set(), []
    for original in rows:
        row = dict(original)
        if row.get("role") != "train" or row.get("independent", False):
            raise ValueError("Only primary TRAIN roots are fitting/selection units")
        for key, value in expected.items():
            if row.get(key) != value:
                raise ValueError(f"{partition} root has incompatible {key}")
        if not row.get("root_id") or "source" not in row or "group" not in row:
            raise ValueError("A root needs root_id, source and native group")
        if row["root_id"] in root_ids:
            raise ValueError("Repeated root IDs must not count as independent training units")
        root_ids.add(row["root_id"])
        groups.add((str(row["source"]), str(row["group"])))
        view = load_view(row["view"])
        size = len(view.bindings)
        if size == 0 or len(row["logp"]) != size:
            raise ValueError("The full legal menu and reference probabilities differ in size")
        if "legal_mask" in row and row["legal_mask"] != [True] * size:
            raise ValueError("The adapter expects a compact, entirely legal action menu")
        with torch.no_grad():
            # Clone outside an encoder's inference_mode so the head can save inputs
            # for backward even when the frozen encoder returns inference tensors.
            features = encoder.encode(row["task"], view).detach().clone()
            actual = reference(view, features).double().log_softmax(0).detach()
        recorded = actual.new_tensor(row["logp"])
        if not torch.isfinite(recorded).all() or not torch.allclose(
            actual, recorded, atol=2e-5, rtol=1e-5
        ):
            raise ValueError("Recorded probabilities do not belong to the frozen reference")
        if abs(float(torch.logsumexp(actual, 0))) > 2e-5:
            raise ValueError("Reference probabilities are not a full-menu distribution")
        probability = actual.exp()
        probability = probability / probability.sum()
        if bool((probability <= 0).any()):
            raise FloatingPointError("Reference mass underflow; do not drop legal actions")
        utilities = {}
        for key, outcome in row.get("outcomes", {}).items():
            if isinstance(key, bool) or not isinstance(key, (str, int)) or (
                isinstance(key, str) and not key.isdecimal()
            ):
                raise ValueError("Outcome keys must be legal integer action positions")
            action = int(key)
            if action in utilities or not 0 <= action < size:
                raise ValueError("Duplicate or illegal outcome action")
            value = outcome.get("utility")
            if outcome.get("missingness") != "complete" or value is None:
                raise ValueError("Unresolved measured panels cannot be silently relabeled")
            if not math.isfinite(float(value)):
                raise ValueError("Measured utilities must be finite")
            utilities[action] = float(value)
        if not utilities:
            raise ValueError("A measured fitting root needs at least one complete outcome")
        projection = project_local_policy(
            probability.cpu().tolist(), utilities, beta=beta, kl_cap=kl_cap
        )
        target = actual.new_tensor(projection["target"])
        mask = torch.zeros(size, dtype=torch.bool, device=actual.device)
        mask[list(utilities)] = True
        values = actual.new_zeros(size)
        for action, value in utilities.items():
            values[action] = value
        result.append(_Example(row, view, features, probability.log(), target, mask, values, projection))
        contracts.append(_json_value({
            "root_id": row["root_id"], "source": row["source"], "group": row["group"],
            "task": row["task"], "view": row["view"], "logp": row["logp"],
            "outcomes": row["outcomes"], "identities": {key: row[key] for key in expected},
        }))
    if not result:
        raise ValueError(f"{partition} must contain measured native TRAIN groups")
    for example, weight in zip(result, weights([x.row for x in result]), strict=True):
        example.weight = weight
    return result, groups, root_ids, contracts


@torch.no_grad()
def _metrics(model, examples):
    mode = model.training
    model.eval()
    totals = {key: 0.0 for key in (
        "target_kl", "reference_kl", "outside_l1", "student_panel_gain",
        "target_panel_gain", "direction_alignment"
    )}
    max_reference_kl = max_outside_l1 = 0.0
    for example in examples:
        logp = model(example.view, example.features).double().log_softmax(0)
        probability, target, ref_logp = logp.exp(), example.target, example.reference_logp
        ref = ref_logp.exp()
        positive = target > 0
        target_kl = (target[positive] * (target[positive].log() - logp[positive])).sum()
        reference_kl = (probability * (logp - ref_logp)).sum()
        outside = (probability[~example.selected] - ref[~example.selected]).abs().sum()
        values = {
            "target_kl": max(0.0, target_kl.item()),
            "reference_kl": max(0.0, reference_kl.item()),
            "outside_l1": outside.item(),
            # Unmeasured-action utility is unknown. This is explicitly a panel
            # contribution, not a full-policy improvement estimate.
            "student_panel_gain": ((probability - ref) * example.utility).sum().item(),
            "target_panel_gain": ((target - ref) * example.utility).sum().item(),
            "direction_alignment": ((probability - ref) * (target - ref)).sum().item(),
        }
        for key, value in values.items():
            totals[key] += example.weight * value
        max_reference_kl = max(max_reference_kl, values["reference_kl"])
        max_outside_l1 = max(max_outside_l1, values["outside_l1"])
    denominator = sum(x.weight for x in examples)
    totals = {key: value / denominator for key, value in totals.items()}
    totals.update(max_reference_kl=max_reference_kl, max_outside_l1=max_outside_l1)
    model.train(mode)
    return totals


def _copy_state(model):
    return {key: value.detach().clone() for key, value in model.state_dict().items()}


def _write_checkpoint(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".partial", dir=path.parent)
    os.close(handle)
    try:
        torch.save(payload, temporary)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def fit_projected(
    reference,
    encoder,
    train_rows: Sequence[Mapping],
    select_rows: Sequence[Mapping],
    seed: int,
    *,
    expected: Mapping[str, str],
    epochs: int = 40,
    lr: float = 2.5e-5,
    beta: float = 0.05,
    kl_cap: float = 0.02,
    batch_size: int = 64,
    max_updates: int = 400,
    patience: int = 5,
    min_epochs: int = 10,
    fit_tolerance: float = 1e-3,
    backtracking: Sequence[float] = (1.0, 0.5, 0.25, 0.125, 0.0625),
    checkpoint_path: str | Path | None = None,
    resume: bool = True,
):
    """Return ``(selected_head, report)`` after real, bounded AdamW fitting.

    Rows use the R3 panel schema plus all fields in ``expected``. The mandatory
    frozen identities are reference_policy_id, continuation_policy_id,
    environment and reader_window_id. Additional identities (Reader revision,
    encoder/view/reward contracts) may and should be supplied by the run owner.
    Both inputs have native role TRAIN but disjoint (source, native_group).

    The actual neural KL guard is a source/group weighted *mean*, checked
    separately on fit and selection roots after every proposed step. Per-root
    maxima and unmeasured-action drift remain reported; no per-state guarantee
    is claimed. Adam moments are restored on complete rejection. An accepted
    fractional proposal is the same AdamW update with a smaller learning rate.

    With checkpoint_path, complete epochs and final selection are committed
    atomically. An interrupted partial epoch is deterministically recomputed;
    committed steps count once and do not consume new Reader feedback.
    """
    if reference.training:
        raise ValueError("Freeze the reference in eval mode before collecting/fitting")
    if any(not isinstance(expected.get(key), str) or not expected[key] for key in IDENTITY_FIELDS):
        raise ValueError("All four frozen policy/environment/Reader-window identities are required")
    if epochs < 1 or batch_size < 1 or max_updates < 1 or patience < 1 or min_epochs < 1:
        raise ValueError("Training budgets must be positive")
    if epochs < min_epochs:
        raise ValueError("The epoch budget cannot be smaller than the registered minimum")
    if lr <= 0 or not math.isfinite(lr) or fit_tolerance < 0 or not math.isfinite(fit_tolerance):
        raise ValueError("Invalid learning rate or fit tolerance")
    factors = tuple(float(x) for x in backtracking)
    if not factors or factors[0] != 1 or any(not 0 < x <= 1 for x in factors):
        raise ValueError("Backtracking starts at one and uses positive fractional steps")
    if any(left <= right for left, right in zip(factors, factors[1:])):
        raise ValueError("Backtracking factors must be strictly decreasing")
    train, train_groups, train_ids, train_contract = _prepare(
        reference, encoder, train_rows, expected, "fit", beta, kl_cap
    )
    selection, select_groups, select_ids, select_contract = _prepare(
        reference, encoder, select_rows, expected, "selection", beta, kl_cap
    )
    if train_groups & select_groups or train_ids & select_ids:
        raise ValueError("Fit and selection must be separated by native group and root ID")
    config = dict(epochs=epochs, lr=lr, beta=beta, kl_cap=kl_cap, batch_size=batch_size,
                  max_updates=max_updates, patience=patience, min_epochs=min_epochs,
                  fit_tolerance=fit_tolerance, backtracking=list(factors), seed=seed)
    contract = _json_value(dict(schema="milai-projected-fit-v2", expected=dict(expected),
                               encoder_identity=encoder.identity, config=config,
                               train=train_contract, selection=select_contract))
    head = copy.deepcopy(reference).requires_grad_(True)
    optimizer = torch.optim.AdamW(head.parameters(), lr=lr, weight_decay=0.01)
    initial = {"train": _metrics(head, train), "selection": _metrics(head, selection)}
    best_state = _copy_state(head)
    best_optimizer = copy.deepcopy(optimizer.state_dict())
    best_score = initial["selection"]["target_kl"]
    best_epoch = best_update = accepted = attempted = stale = next_epoch = 0
    history, step_history = [], []
    path = Path(checkpoint_path) if checkpoint_path is not None else None
    device = next(head.parameters()).device
    torch.manual_seed(seed)
    if path is not None and path.exists():
        if not resume:
            raise FileExistsError(path)
        saved = torch.load(path, map_location="cpu", weights_only=True)
        if saved["contract"] != contract:
            raise ValueError("Resume data, frozen identities or fitting configuration changed")
        if saved.get("closed"):
            head.load_state_dict(saved["best_state"])
            return head.eval(), saved["report"]
        head.load_state_dict(saved["head"])
        optimizer.load_state_dict(saved["optimizer"])
        best_state, best_optimizer = saved["best_state"], saved["best_optimizer"]
        best_score, best_epoch, best_update = saved["best_score"], saved["best_epoch"], saved["best_update"]
        accepted, attempted, stale, next_epoch = saved["accepted"], saved["attempted"], saved["stale"], saved["next_epoch"]
        history, step_history = saved["history"], saved["step_history"]
        torch.set_rng_state(saved["torch_rng"])
        if device.type == "cuda":
            torch.cuda.set_rng_state(saved["cuda_rng"], device)

    def checkpoint(closed=False, report=None):
        if path is None:
            return
        _write_checkpoint(path, dict(
            contract=contract, head=_copy_state(head), optimizer=optimizer.state_dict(),
            best_state=best_state, best_optimizer=best_optimizer, best_score=best_score,
            best_epoch=best_epoch, best_update=best_update, accepted=accepted, attempted=attempted,
            stale=stale, next_epoch=next_epoch, history=history, step_history=step_history,
            torch_rng=torch.get_rng_state(),
            cuda_rng=torch.cuda.get_rng_state(device) if device.type == "cuda" else None,
            closed=closed, report=report,
        ))

    no_signal = max(initial["train"]["target_kl"], initial["selection"]["target_kl"]) <= 1e-12
    reason = "NO_POLICY_SIGNAL" if no_signal else "EPOCH_LIMIT"
    # An interruption can occur between a committed final epoch and final
    # selection. Respect the already reached stop condition on resume.
    stopped = no_signal
    if history and not stopped:
        last_metrics = history[-1]["metrics"]
        if attempted >= max_updates:
            reason, stopped = "UPDATE_LIMIT", True
        elif next_epoch >= min_epochs and max(last_metrics[p]["target_kl"] for p in last_metrics) <= fit_tolerance:
            reason, stopped = "TARGET_FIT", True
        elif next_epoch >= min_epochs and stale >= patience:
            reason, stopped = "SELECTION_PLATEAU", True
    for epoch in range(next_epoch, epochs) if not stopped else ():
        order = list(range(len(train)))
        random.Random(seed + epoch).shuffle(order)
        head.train()
        for start in range(0, len(order), batch_size):
            if attempted >= max_updates:
                reason = "UPDATE_LIMIT"
                break
            indices = order[start:start + batch_size]
            optimizer.zero_grad(set_to_none=True)
            terms = []
            for index in indices:
                ex = train[index]
                logp = head(ex.view, ex.features).log_softmax(0)
                terms.append(-(ex.target.to(logp.dtype) * logp).sum() * ex.weight)
            loss = torch.stack(terms).mean()
            if not torch.isfinite(loss):
                raise FloatingPointError("Non-finite projected-policy loss")
            loss.backward()
            gradient_norm = torch.nn.utils.clip_grad_norm_(
                head.parameters(), 1.0, error_if_nonfinite=True
            ).detach().item()
            before = _copy_state(head)
            before_optimizer = copy.deepcopy(optimizer.state_dict())
            current_lr = optimizer.param_groups[0]["lr"]
            optimizer.step()
            proposal = _copy_state(head)
            attempted += 1
            fraction = None
            measurements = None
            for factor in factors:
                head.load_state_dict({key: before[key] + factor * (proposal[key] - before[key])
                                      for key in before})
                measurements = {"train": _metrics(head, train), "selection": _metrics(head, selection)}
                finite = all(math.isfinite(v) for partition in measurements.values() for v in partition.values())
                if finite and max(measurements[p]["reference_kl"] for p in measurements) <= kl_cap + 1e-10:
                    fraction = factor
                    break
            if fraction is None:
                head.load_state_dict(before)
                optimizer.load_state_dict(before_optimizer)
                optimizer.param_groups[0]["lr"] = current_lr * 0.5
                parameter_delta_l2 = 0.0
            else:
                accepted += 1
                optimizer.param_groups[0]["lr"] = current_lr * fraction
                with torch.no_grad():
                    delta_squared = torch.zeros((), dtype=torch.float64, device=device)
                    for name, parameter in head.named_parameters():
                        if parameter.requires_grad:
                            delta_squared += (
                                parameter.detach().double() - before[name].double()
                            ).square().sum()
                    parameter_delta_l2 = delta_squared.sqrt().item()
            batch_groups = {
                (train[i].row["source"], train[i].row["group"]): {
                    "source": train[i].row["source"], "native_group": train[i].row["group"]
                }
                for i in indices
            }
            step_history.append(dict(epoch=epoch + 1, attempted=attempted,
                                     accepted=fraction is not None, accepted_updates=accepted,
                                     optimizer_step=accepted if fraction is not None else None,
                                     gradient_norm=gradient_norm,
                                     parameter_delta_l2=parameter_delta_l2,
                                     root_ids=[train[i].row["root_id"] for i in indices],
                                     native_groups=list(batch_groups.values()), role="train_fit",
                                     loss=loss.item(), step_fraction=fraction,
                                     learning_rate=optimizer.param_groups[0]["lr"],
                                     proposal_metrics=measurements))
        current = {"train": _metrics(head, train), "selection": _metrics(head, selection)}
        improved = current["selection"]["target_kl"] < best_score - 1e-10
        if improved:
            best_score = current["selection"]["target_kl"]
            best_state, best_optimizer = _copy_state(head), copy.deepcopy(optimizer.state_dict())
            best_epoch, best_update, stale = epoch + 1, accepted, 0
        else:
            stale += 1
        history.append(dict(epoch=epoch + 1, metrics=current, selected=improved,
                            accepted_updates=accepted, attempted_updates=attempted))
        next_epoch = epoch + 1
        checkpoint()
        if attempted >= max_updates:
            reason = "UPDATE_LIMIT"
            break
        if next_epoch >= min_epochs and max(current[p]["target_kl"] for p in current) <= fit_tolerance:
            reason = "TARGET_FIT"
            break
        if next_epoch >= min_epochs and stale >= patience:
            reason = "SELECTION_PLATEAU"
            break
    last = {"train": _metrics(head, train), "selection": _metrics(head, selection)}
    head.load_state_dict(best_state)
    optimizer.load_state_dict(best_optimizer)
    selected = {"train": _metrics(head, train), "selection": _metrics(head, selection)}
    status = ("NO_POLICY_SIGNAL" if no_signal else
              "NO_SELECTION_IMPROVEMENT" if best_update == 0 else
              "TARGET_FIT" if max(selected[p]["target_kl"] for p in selected) <= fit_tolerance else
              "PARTIAL_TARGET_FIT")
    selected_steps = [step for step in step_history if step["epoch"] <= best_epoch]
    selected_accepted = [step for step in selected_steps if step["accepted"]]
    selected_groups = {
        (group["source"], group["native_group"]): group
        for step in selected_accepted for group in step["native_groups"]
    }
    report = dict(
        schema="milai-projected-fit-report-v2", status=status, stop_reason=reason,
        scientific_effect="NOT_EVALUATED", config=config, expected=dict(expected),
        train_roots=len(train), selection_roots=len(selection),
        train_groups=len(train_groups), selection_groups=len(select_groups),
        attempted_optimizer_steps=attempted, accepted_optimizer_steps=accepted,
        epochs_completed=len(history),
        selected_checkpoint_update=best_update, selected_checkpoint_epoch=best_epoch,
        selected_training_path=dict(
            attempted_optimizer_steps=len(selected_steps),
            accepted_optimizer_steps=len(selected_accepted),
            optimizer_steps=[step["optimizer_step"] for step in selected_accepted],
            root_ids=sorted({root_id for step in selected_accepted for root_id in step["root_ids"]}),
            native_groups=list(selected_groups.values()),
        ),
        initial=initial, last_attempt=last, selected=selected,
        targets={
            name: [{"root_id": ex.row["root_id"], **ex.projection} for ex in examples]
            for name, examples in (("train", train), ("selection", selection))
        },
        history=history, step_history=step_history,
        note="Target fitting and panel contributions do not establish natural-task quality improvement",
    )
    checkpoint(closed=True, report=report)
    return head.eval(), report
