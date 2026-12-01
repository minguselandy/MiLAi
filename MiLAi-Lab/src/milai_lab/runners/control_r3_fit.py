"""Common TRAIN imitation and subsequent source/group-normalized policy updates."""

from __future__ import annotations

import copy
import json
import random
from collections import Counter
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

import torch
from torch.nn import functional as F

from milai_lab.methods.memory_token_policy import (
    MemoryTokenPolicy,
    Observation,
    Slot,
    visible_observation,
)
from milai_lab.methods.policy_iteration_objective import anchored_loss
from milai_lab.runners.control_policy_iteration import read_gzip, write_gzip
from milai_lab.runners.control_r2_pool import publish
from milai_lab.runners.control_r3_warm import evidence_db, warm_roster, warm_row


def load_view(record):
    return Observation(**{**record, "slots": [Slot(**s) for s in record["slots"]]})


def weights(items):
    counts = Counter((r["source"], r["group"]) for r in items)
    groups = Counter(s for s, _ in counts)
    return [
        len(items) / (len(groups) * groups[r["source"]] * counts[r["source"], r["group"]])
        for r in items
    ]


def warm_features(project, dataset, encoder, seed):
    roster = warm_roster(project, dataset, seed)["population"]
    out = project / "r3/warm-features"
    out.mkdir(parents=True, exist_ok=True)
    publish(out / "encoder.json", encoder.identity)
    with closing(evidence_db(project)) as db:
        for start in range(0, len(roster), 64):
            rows = roster[start : start + 64]
            dest = out / f"{start:04d}.pt"
            manifest = dest.with_suffix(".json.gz")
            if dest.exists() and manifest.exists():
                continue
            views, tensors = {}, {}
            for item in rows:
                view = visible_observation(encoder.tokenizer, warm_row(db, item["key"])["online"])
                views[item["key"]] = asdict(view)
                tensors[item["key"]] = encoder.encode(item["task"], view).cpu()
            write_gzip(manifest, views)
            temp = dest.with_suffix(".part")
            torch.save(tensors, temp)
            temp.replace(dest)
            print("features", start + len(rows), flush=True)


def save_head(directory, head, identity, record):
    directory.parent.mkdir(parents=True, exist_ok=True)
    if directory.exists():
        raise FileExistsError(directory)
    spec = dict(
        checkpoint=directory.name,
        encoder=identity,
        architecture=head.architecture,
        sampling="categorical/full-menu/v1",
        trainable_parameters=sum(p.numel() for p in head.parameters()),
        **record,
    )
    with TemporaryDirectory(dir=directory.parent, prefix=".r3-checkpoint-") as scratch:
        pending = Path(scratch) / directory.name
        publish(pending / "contract.json", spec)
        path = pending / "policy.pt"
        torch.save(head.state_dict(), path)
        device = next(head.parameters()).device
        loaded = MemoryTokenPolicy(**head.architecture).to(device)
        loaded.load_state_dict(torch.load(path, map_location=device, weights_only=True))
        if not all(
            torch.equal(p, q) for p, q in zip(head.parameters(), loaded.parameters(), strict=True)
        ):
            raise ValueError("Head checkpoint round trip differs")
        pending.rename(directory)


def load_head(path, encoder):
    weights_path = path / "policy.pt"
    stat = weights_path.stat()
    publish(
        path / "identity.json",
        dict(
            path=str(weights_path.resolve()),
            bytes=stat.st_size,
            modified_ns=stat.st_mtime_ns,
            sampling="categorical/full-menu/v1",
        ),
    )
    contract = json.loads((path / "contract.json").read_text())
    if contract["encoder"] != json.loads(json.dumps(encoder.identity)):
        raise ValueError("Frozen encoder/tokenizer version differs from fitted head")
    model = MemoryTokenPolicy(**contract.get("architecture", {})).to(encoder.device).eval()
    model.load_state_dict(
        torch.load(path / "policy.pt", map_location=encoder.device, weights_only=True)
    )
    return model


def fit_warm(project, dataset, encoder, seed):
    from milai_lab.runners.control_r3_warm import TEACHER

    base = project / "r3"
    if (base / "pi0/policy.pt").is_file():
        return load_head(base / "pi0", encoder)
    warm_features(project, dataset, encoder, seed)
    roster = warm_roster(project, dataset, seed)["population"]
    rows = []
    for start in range(0, len(roster), 64):
        stem = f"{start:04d}"
        labels = read_gzip(base / f"warm-labels/{stem}.json.gz")
        manifests = read_gzip(base / f"warm-features/{stem}.json.gz")
        pairs = torch.load(
            base / f"warm-features/{stem}.pt", map_location=encoder.device, weights_only=True
        )
        for item in roster[start : start + 64]:
            key = item["key"]
            view = load_view(manifests[str(key)])
            aid = labels[str(key)]
            rows.append((view, pairs[key], [a["id"] for a in view.bindings].index(aid)))
    torch.manual_seed(seed)
    head = MemoryTokenPolicy(encoder_width=encoder.encoder.config.hidden_size).to(encoder.device)
    optimizer = torch.optim.AdamW(head.parameters(), lr=0.0001, weight_decay=0.01)
    mass = weights(roster)
    updates = 0
    losses = []
    for epoch in range(2):
        order = list(range(len(rows)))
        random.Random(seed + epoch).shuffle(order)  # noqa: S311
        for start in range(0, len(order), 32):
            batch = order[start : start + 32]
            loss = torch.stack(
                [
                    -F.log_softmax(head(rows[i][0], rows[i][1]), 0)[rows[i][2]] * mass[i]
                    for i in batch
                ]
            ).mean()
            optimizer.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(head.parameters(), 1, error_if_nonfinite=True)
            optimizer.step()
            updates += 1
            losses.append(loss.detach().item())
        print("warm pass", epoch + 1, "updates", updates, flush=True)
    save_head(
        base / "pi0",
        head,
        encoder.identity,
        dict(
            roots=len(rows),
            updates=updates,
            seed=seed,
            teacher=str(project / TEACHER),
            frozen_parameters=sum(p.numel() for p in encoder.encoder.parameters()),
            losses=losses,
            feature_counts=dict(encoder.counts),
            max_gpu_memory_bytes=torch.cuda.max_memory_allocated()
            if encoder.device.type == "cuda"
            else None,
        ),
    )
    return load_head(base / "pi0", encoder)


def improve(reference, encoder, roots, kl_states, seed, expected, tau=0.05, lr=0.0001, passes=2):
    """Reject the whole update crossing the predeclared development KL bound."""
    root_ids = set()
    rows = []
    for row in roots:
        if (row["continuation"], row["environment"]) != expected or row["role"] != "train":
            raise ValueError("Incompatible continuation, menu environment or training role")
        if row["root_id"] in root_ids:
            raise ValueError("Reader repeats may not count as new TRAIN roots")
        root_ids.add(row["root_id"])
        view = load_view(row["view"])
        pairs = encoder.encode(row["task"], view)
        if not torch.allclose(
            reference(view, pairs).detach().log_softmax(0).cpu(),
            torch.tensor(row["logp"]),
            atol=2e-5,
            rtol=1e-5,
        ):
            raise ValueError("Frozen probabilities disagree with the rollout menu")
        if len(view.bindings) > 1:
            rows.append((row, view, pairs))
    if not rows or not kl_states:
        raise ValueError("An update requires scored decisions and registered legal KL observations")
    mass = weights([r for r, _, _ in rows])
    head = copy.deepcopy(reference).requires_grad_(True)
    optimizer = torch.optim.AdamW(head.parameters(), lr=lr, weight_decay=0.01)
    diagnostics = []
    for epoch in range(passes):
        order = list(range(len(rows)))
        random.Random(seed + epoch).shuffle(order)  # noqa: S311
        for start in range(0, len(order), 32):
            batch = order[start : start + 32]
            terms = []
            for i in batch:
                r, v, x = rows[i]
                utilities = {int(k): val["utility"] for k, val in r["outcomes"].items()}
                terms.append(
                    mass[i]
                    * anchored_loss(
                        head(v, x), r["logp"], r["proposal"], r["draws"], utilities, v.anchor, tau
                    )
                )
            previous = copy.deepcopy(head.state_dict())
            optimizer.zero_grad()
            loss = torch.stack(terms).mean()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(head.parameters(), 1, error_if_nonfinite=True)
            optimizer.step()
            with torch.no_grad():
                kls = []
                for view, pairs, old in kl_states:
                    lp = head(view, pairs).log_softmax(0)
                    kls.append((lp.exp() * (lp - old)).sum())
                kl = torch.stack(kls).mean().item()
            diagnostics.append(
                dict(epoch=epoch + 1, loss=loss.item(), development_kl=kl, accepted=kl <= 0.02)
            )
            if kl > 0.02:
                head.load_state_dict(previous)
                return head, diagnostics
    return head, diagnostics


def verify_warm_features(project, dataset, encoder, seed):
    """Validate the entire fitted input inventory against the current normal observation path."""
    base = project / "r3"
    rows = warm_roster(project, dataset, seed)["population"]
    counts = Counter()
    with closing(evidence_db(project)) as db:
        for start in range(0, len(rows), 64):
            expected = read_gzip(base / f"warm-features/{start:04d}.json.gz")
            for r in rows[start : start + 64]:
                actual = visible_observation(encoder.tokenizer, warm_row(db, r["key"])["online"])
                if asdict(actual) != expected[str(r["key"])]:
                    raise ValueError(f"Stored warm features differ for root {r['key']}")
                if not abs(sum(actual.prior()) - 1) < 1e-12:
                    raise ValueError("Invalid legal menu prior")
                counts[r["source"]] += 1
    publish(
        base / "warm-feature-replay.json",
        dict(roots=len(rows), sources=dict(counts), encoder_identity=encoder.identity),
    )
