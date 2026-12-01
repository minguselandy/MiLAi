"""Recompute deployed choices and preserve per-decision retained text on the measured wires."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict
from statistics import mean

import torch

from milai_lab.methods.control_state_text import control_sequences
from milai_lab.methods.memory_token_policy import visible_observation
from milai_lab.methods.pretrained_control import PretrainedControl
from milai_lab.runners.control_policy_iteration import read_gzip, write_gzip
from milai_lab.runners.control_r2_pool import publish
from milai_lab.runners.control_r3_fit import load_head
from milai_lab.runners.control_r3_warm import TEACHER


@torch.no_grad()
def replay_choices(project, enc):
    out = project / "r3/stage-b"
    models = {k: load_head(project / "r3" / k, enc) for k in ("pi0", "pi1", "pi2")}
    baseline = PretrainedControl.load(project / TEACHER, device=str(enc.device)).eval()
    inventory = {}
    counts = Counter()
    semantic = defaultdict(list)
    max_error = 0.0
    for path in sorted((out / "receipts").glob("*.json.gz")):
        row = read_gzip(path)
        if not row.get("grade"):
            continue
        tid = row["task_id"]
        key = row["receipt_id"]
        actor = (
            "B0"
            if (key.startswith("dev") and "-B0-" in key)
            else "pi2"
            if (key.startswith("dev") and "-M-" in key)
            else "pi1"
            if key.startswith("r2-")
            else "pi0"
        )
        if actor not in models and actor != "B0":
            raise ValueError("Unknown R3 checkpoint")
        choices = iter(row.get("policy_choices", []))
        for i, decision in enumerate(row["transitions"]):
            on = decision["online"]
            selected = decision["action_id"]
            history = on["observation"]["action_history"]
            prefix = (
                str(on["observation"]["budget"]["reader_material_tokens"])
                + "/"
                + str(tid)
                + "_"
                + "-".join(history)
            )
            if actor == "B0":
                ident = "PQ-A/" + prefix
                if ident not in inventory:
                    retained = []
                    _, owners, levels = control_sequences(
                        baseline.tokenizer, on, 2048, retained=retained
                    )
                    p = baseline.net_values(on, 0.1).mean(1)
                    inventory[ident] = dict(
                        task=tid,
                        history=history,
                        fields=retained,
                        owners=owners,
                        levels=levels,
                        choice=on["actions"][p.argmax().item()]["id"],
                    )
                if inventory[ident]["choice"] != selected:
                    raise ValueError("Frozen B0 reload changed a natural task decision")
                counts["pq_a_decisions"] += 1
                continue
            ident = "MTPI/" + prefix
            if ident not in inventory:
                view = visible_observation(enc.tokenizer, on)
                entry = dict(view=asdict(view), scores={})
                inventory[ident] = entry
            else:
                from milai_lab.runners.control_r3_fit import load_view

                entry = inventory[ident]
                view = load_view(entry["view"])
                if view.bindings != on["actions"]:
                    raise ValueError("Decision identity and menu disagree on a replay")
            if actor not in entry["scores"]:
                vec = enc.encode(tid, view)
                lp = models[actor](view, vec).log_softmax(0).cpu()
                entry["scores"][actor] = lp.tolist()
                if any(s.acquired and s.text for s in view.slots):
                    masked = visible_observation(enc.tokenizer, on, mask_acquired=True)
                    if [s.roles() for s in view.slots] != [s.roles() for s in masked.slots] or [
                        len(s.text) for s in view.slots
                    ] != [len(s.text) for s in masked.slots]:
                        raise ValueError("Structural ablation changed a role, order or token count")
                    masked_p = models[actor](masked, enc.encode(tid, masked)).softmax(0).cpu()
                    diff = 0.5 * (lp.exp() - masked_p).abs().sum().item()
                    semantic[actor].append(
                        dict(
                            task=tid,
                            prefix=history,
                            tv=diff,
                            top_changed=bool(lp.argmax() != masked_p.argmax()),
                        )
                    )
            intervened = i == 0 and not key.startswith("dev") and "-peer" not in key
            if len(view.bindings) == 1 or intervened:
                counts["forced_or_first_action"] += 1
                continue
            observed = next(choices)
            ids = [a["id"] for a in view.bindings]
            if observed["ids"] != ids or ids[observed["selected"]] != selected:
                raise ValueError("Executed choice differs from frozen policy trace")
            error = max(
                abs(x - y) for x, y in zip(entry["scores"][actor], observed["logp"], strict=True)
            )
            max_error = max(error, max_error)
            if error > 5e-5:
                raise ValueError(f"Replay changed frozen probabilities at {key}, {i}: {error}")
            counts["categorical_choices"] += 1
        if next(choices, None) is not None:
            raise ValueError("Unmatched continuation action")
    write_gzip(out / "visible-decision-manifests.json.gz", inventory)
    write_gzip(out / "acquired-semantic-sensitivity.json.gz", semantic)
    report = dict(
        replayed=dict(counts),
        unique_manifests=len(inventory),
        max_abs_logp_error=max_error,
        acquired_semantics={
            k: dict(
                states=len(rows),
                tasks=len({r["task"] for r in rows}),
                mean_total_variation=mean(r["tv"] for r in rows),
                top_action_changed=sum(r["top_changed"] for r in rows),
            )
            for k, rows in semantic.items()
        },
    )
    publish(out / "checkpoint-replay.json", report)
    return report
