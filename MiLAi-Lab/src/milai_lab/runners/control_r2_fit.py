"""Full-encoder R2 fitting with separable local targets and indivisible paired states."""

from __future__ import annotations

import fcntl
import gzip
import json
import math
import os
import random
import statistics
import time
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

import torch

from milai_lab.datasets.memory_control_report import write_json
from milai_lab.datasets.memory_control_store import connect
from milai_lab.methods.pretrained_control import PretrainedControl
from milai_lab.methods.pretrained_objective import r2_batch_terms
from milai_lab.runners.control_policy_iteration import read_gzip
from milai_lab.runners.control_r2_accounting import conditional_data_summary
from milai_lab.runners.control_r2_inputs import cache_inputs
from milai_lab.runners.control_r2_pool import (
    compatible_target,
    d0_paths,
    parent_checkpoint,
    prepare_pool,
    publish,
    read,
)
from milai_lab.runners.pretrained_fit_closeout import fit_owner, fit_window
from milai_lab.runners.v13_phase import phase_directory, phase_unit

SOURCE_WEIGHT = {"musique_full": 0.6, "qasper": 0.3, "personamem_v2": 0.1}
ARMS = ("abs_s", "adv_s", "adv_x")


def load_rows(cache):
    with gzip.open(cache, "rt") as stream:
        return [json.loads(line) for line in stream]


def training_data(root, dataset, *, profile, no_set=False):
    out = root / "r2"
    final = out / "collect-main/complete.json"
    if not profile and not final.is_file():
        raise ValueError("The full registered TRAIN collection has not finished")
    if not profile:
        conditional_data_summary(root)
    folders = d0_paths(root)
    stages = ["collect-pilot", "collect-main"] if not profile else []
    for stage in stages:
        folders.append(out / stage / "train")
    pool_dir = out / ("profile-pool" if profile else "train-pool")
    target = compatible_target(root, folders, dataset)
    stamp = [
        (str(path), path.stat().st_size, path.stat().st_mtime_ns)
        for folder in folders
        for sub in ("packs", "repeats")
        for path in sorted((folder / sub).glob("*.json.gz"))
    ]
    manifest = pool_dir / "prepared-inputs.json"
    if manifest.exists():
        if read(pool_dir / "target.json") != target or read(manifest) != [list(k) for k in stamp]:
            raise ValueError("Frozen compatible-pool inputs changed")
        states = read_gzip(pool_dir / "roots.json.gz")
    else:
        with closing(connect(dataset.path)) as db:
            states = prepare_pool(root, dataset, db, folders, pool_dir)
        publish(manifest, stamp)
    files = [Path(item["pack"]) for item in states.values()]
    d0_count = sum(p.parent.parent in folders[:2] for p in files)
    rows = load_rows(cache_inputs(root, files[:d0_count], "d0", no_set=no_set))
    if stages:
        rows.extend(load_rows(cache_inputs(root, files[d0_count:], "d1", no_set=no_set)))

    if no_set:
        masked = {r["root"]: r for r in rows}
        checked = changed = 0
        for tag in ("d0", "d1"):
            with gzip.open(out / "cache" / (tag + "-replayed-history.jsonl.gz"), "rt") as stream:
                for line in stream:
                    original = json.loads(line)
                    other = masked[original["root"]]
                    if any(
                        original[k] != other[k]
                        for k in (
                            "owners",
                            "levels",
                            "features",
                            "ids",
                            "anchor",
                            "quality",
                            "cost",
                            "immediate",
                            "unit",
                            "pair_action",
                        )
                    ):
                        raise ValueError("NoSet changed the structural decision or supervision")
                    if list(map(len, original["sequences"])) != list(map(len, other["sequences"])):
                        raise ValueError("NoSet redistributed the original token quotas")
                    changed += original["sequences"] != other["sequences"]
                    checked += 1
        if checked != len(masked):
            raise ValueError("NoSet lost an actual root")
        publish(
            out / "noset-input-audit.json",
            dict(
                checked_roots=checked,
                changed_text_encodings=changed,
                identical_sequence_lengths=True,
                identical_legal_actions_features_targets=True,
            ),
        )

    # A partly observed unit keeps both real states together; a completely unobserved
    # unit remains in the source view and has no optimizer exposure.
    def supported(row):
        return row["quality"][row["anchor"]] is not None or any(c is not None for c in row["cost"])

    supported_units = {r["unit"] for r in rows if r["unit"] and supported(r)}
    rows = [r for r in rows if (r["unit"] in supported_units if r["unit"] else supported(r))]
    return rows


def root_weights(rows):
    counts = Counter((r["source"], r["group"]) for r in rows)
    groups = Counter(s for s, g in counts)
    return {
        s + "/" + g: len(rows) * SOURCE_WEIGHT[s] / (groups[s] * n) for (s, g), n in counts.items()
    }


def batches(rows, seed):
    rng = random.Random(seed)  # noqa: S311
    pairs, singles = defaultdict(list), []
    for row in rows:
        if row["unit"]:
            pairs[row["unit"]].append(row)
        else:
            singles.append(row)
    if any(
        len(p) != 2
        or any(r["pair_action"] is None for r in p)
        or len(
            {
                (
                    r["task"],
                    r["source"],
                    r["group"],
                    r["ids"][r["pair_action"]],
                    r["levels"][r["pair_action"]],
                    r["candidate_view"],
                )
                for r in p
            }
        )
        != 1
        for p in pairs.values()
    ):
        raise ValueError("Incomplete or incompatible conditional unit")
    rng.shuffle(singles)
    odd = singles.pop() if len(singles) % 2 else None
    blocks = list(pairs.values()) + [singles[i : i + 2] for i in range(0, len(singles), 2)]
    rng.shuffle(blocks)
    order = [r for p in blocks for r in p]
    if odd is not None:
        order.append(odd)
    return [order[i : i + 32] for i in range(0, len(order), 32)]


def collate(rows):
    records = sorted(
        (len(s), r, i, s) for r, row in enumerate(rows) for i, s in enumerate(row["sequences"])
    )
    position = {(r, i): j for j, (_, r, i, _) in enumerate(records)}
    owners, levels, features = [], [], []
    for r, row in enumerate(rows):
        owners.extend(position[r, i] for i in row["owners"])
        levels.extend(row["levels"])
        features.extend(row["features"])
    return [s for _, _, _, s in records], owners, levels, features


def forward(model, rows, prepared):
    z, f = model.score_encoded(*prepared)
    sizes = [len(r["ids"]) for r in rows]
    return list(zip(z.split(sizes), f.split(sizes), strict=True))


def calibrate(model, rows, weights, seed):
    norms = []
    selected = [b for b in batches(rows, seed) if len({r["source"] for r in b}) == 3][:16]
    if len(selected) != 16:
        raise ValueError("Insufficient source-stratified calibration batches")
    # Evaluate a common parent activation once; differentiate at its real raw logit outputs.
    with torch.random.fork_rng(devices=[model.device.index or 0]):
        for batch in selected:
            with torch.no_grad():
                outs = forward(model, batch, collate(batch))
            outputs = [(z.detach().requires_grad_(), f.detach()) for z, f in outs]
            logits = [z for z, f in outputs]
            row = {"roots": [r["root"] for r in batch]}
            for arm, sem in (("abs", "absolute_anchor"), ("adv", "signed_advantage")):
                parts = r2_batch_terms(batch, outputs, sem, weights, seed, model.cost_scale)
                for k in ("advantage",) if arm == "abs" else ("advantage", "cross"):
                    grad = torch.autograd.grad(
                        parts[k], logits, retain_graph=True, allow_unused=True
                    )
                    row[f"{arm}_{k}"] = torch.linalg.vector_norm(
                        torch.cat([g.flatten() for g in grad if g is not None])
                    ).item()
                    if k == "cross":
                        unit_norms = defaultdict(list)
                        for r, g in zip(batch, grad, strict=True):
                            if r["unit"] and g is not None:
                                unit_norms[r["unit"]].append(g.norm().item())
                        row["nonzero_paired_root_gradients"] = {
                            unit: values for unit, values in unit_norms.items() if any(values)
                        }
                        if any(
                            len(values) != 2 or min(values) <= 0
                            for values in row["nonzero_paired_root_gradients"].values()
                        ):
                            raise ValueError("A real nonzero cross-state loss lost one side")
            norms.append(row)
    alpha = statistics.median(
        r["abs_advantage"] / r["adv_advantage"] for r in norms if r["adv_advantage"] > 0
    )
    if not 0.25 <= alpha <= 4:
        raise ValueError(f"Investigate raw logit gradient scale {alpha}")
    cross = [
        alpha * r["adv_advantage"] / r["adv_cross"] * 0.25
        for r in norms
        if r["adv_cross"] > 0 and r["adv_advantage"] > 0
    ]
    if not cross:
        raise ValueError("No nonzero cross-state gradient on the registered TRAIN batches")
    return dict(alpha_advantage=alpha, alpha_cross=statistics.median(cross), norms=norms)


def clock():
    torch.cuda.synchronize()
    return time.perf_counter()


def check_batch_parity(model, rows, weights, seed):
    """Compare sequential and bucketed scores and gradients on the same inputs."""
    sample = rows[:3]
    model.eval()
    outputs = []
    grad = []
    head = model.heads[0][-1].weight
    encoder = next(
        p for n, p in model.reranker.named_parameters() if "encoder.layer.0" in n and p.ndim == 2
    )
    for batched in (False, True):
        outs = (
            forward(model, sample, collate(sample))
            if batched
            else [
                model.score_encoded(r["sequences"], r["owners"], r["levels"], r["features"])
                for r in sample
            ]
        )
        t = r2_batch_terms(sample, outs, model.quality_semantics, weights, seed, model.cost_scale)
        loss = t["advantage"] + 0.5 * t["value"] + 0.1 * t["cost"] + 0.1 * t["reconstruction"]
        g = torch.autograd.grad(loss, [head, encoder])
        choices = []
        for r, (z, f) in zip(sample, outs, strict=True):
            online = read_gzip(Path(r["path"]))["online"]
            n = model.net_from_scores(online, z.sigmoid(), f, 0.05)
            choices.append(r["ids"][n.mean(1).argmax().item()])
        outputs.append(
            dict(components={k: v.item() for k, v in t.items()}, loss=loss.item(), actions=choices)
        )
        grad.append([x.float().detach() for x in g])
    model.train()
    return dict(
        sequential=outputs[0],
        batched=outputs[1],
        roots=[r["root"] for r in sample],
        changed_actions=sum(
            a != b for a, b in zip(outputs[0]["actions"], outputs[1]["actions"], strict=True)
        ),
        max_abs_gradient_error=[(a - b).abs().max().item() for a, b in zip(*grad, strict=True)],
        gradient_norms=[[g.norm().item() for g in run] for run in grad],
    )


def step(model, batch, weights, optimizer, scheduler, arm, seed, alpha, *, inspect=False):
    start = clock()
    prepared = collate(batch)
    padded_before = model.counters["padded_tokens"]
    cpu = time.perf_counter()
    optimizer.zero_grad(set_to_none=True)
    gpu_marks = [torch.cuda.Event(enable_timing=True) for _ in range(4)]
    gpu_marks[0].record()
    outs = forward(model, batch, prepared)
    terms = r2_batch_terms(batch, outs, model.quality_semantics, weights, seed, model.cost_scale)
    loss = (
        terms["advantage"] * (1 if arm == "abs_s" else alpha["alpha_advantage"])
        + 0.5 * terms["value"]
        + 0.1 * terms["reconstruction"]
        + 0.1 * terms["cost"]
    )
    if arm == "adv_x":
        loss = loss + alpha["alpha_cross"] * terms["cross"]
    gpu_marks[1].record()
    fwd = clock()
    report = {}
    if inspect:
        encoder = next(
            p
            for n, p in model.reranker.named_parameters()
            if "encoder.layer.0" in n and p.ndim == 2
        )
        params = [encoder, *[h[-1].weight for h in model.heads]]
        for k, t in terms.items():
            grads = torch.autograd.grad(t, params, allow_unused=True, retain_graph=True)
            report[k] = [None if g is None else g.norm().item() for g in grads]
    loss.backward()
    norm = torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0, error_if_nonfinite=True)
    witnesses = []
    if inspect:
        for name, parameter in [
            ("encoder", encoder),
            ("quality_row", model.heads[0][-1].weight),
            ("cost_row", model.heads[1][-1].weight),
        ]:
            row_idx = 1 if name == "cost_row" else 0
            view = parameter if name == "encoder" else parameter[row_idx]
            gradient = parameter.grad if name == "encoder" else parameter.grad[row_idx]
            idx = gradient.flatten().abs().argmax().item()
            witnesses.append(
                (
                    dict(
                        parameter=name,
                        coordinate=idx,
                        before=view.detach().flatten()[idx].item(),
                        clipped_gradient=gradient.flatten()[idx].item(),
                    ),
                    view,
                )
            )
    gpu_marks[2].record()
    bwd = clock()
    optimizer.step()
    scheduler.step()
    gpu_marks[3].record()
    end = clock()
    tokens = sum(len(s) for s in prepared[0])
    for w, v in witnesses:
        w["after"] = v.detach().flatten()[w["coordinate"]].item()
    return dict(
        parameter_updates=[w for w, v in witnesses],
        roots=len(batch),
        loss=loss.item(),
        components={k: v.item() for k, v in terms.items()},
        raw_grad_norm=norm.item(),
        clip_active=norm.item() > 1,
        root_ids=[r["root"] for r in batch],
        input_tokens=tokens,
        padded_tokens=model.counters["padded_tokens"],
        batch_padded_tokens=model.counters["padded_tokens"] - padded_before,
        cpu_prepare_s=cpu - start,
        forward_s=fwd - cpu,
        backward_s=bwd - fwd,
        optimizer_s=end - bwd,
        wall_s=end - start,
        tokens_per_s=tokens / (end - start),
        cuda_forward_ms=gpu_marks[0].elapsed_time(gpu_marks[1]),
        cuda_backward_ms=gpu_marks[1].elapsed_time(gpu_marks[2]),
        cuda_optimizer_ms=gpu_marks[2].elapsed_time(gpu_marks[3]),
        peak_cuda_bytes=torch.cuda.max_memory_allocated(),
        peak_cuda_reserved_bytes=torch.cuda.max_memory_reserved(),
        component_gradient_norms=report,
    )


def fit(root, dataset, arm, seed, device, *, profile=False, no_set=False):
    out = root / "r2"
    if seed != 11 or no_set:
        choice = read(out / "development-selection.json")
        if not (out / "natural/primary/curve/results.json").is_file() or arm not in {
            choice["candidate"],
            choice["trainable_control"],
        }:
            raise ValueError("Follow-up fitting requires the selected real development comparison")
        if no_set and (arm != choice["candidate"] or not choice.get("conditional_controls")):
            raise ValueError("NoSet requires a selected state or granularity contribution")
    tag = ("profile-replayed" if profile else arm) + f"-f{seed}" + ("-noset" if no_set else "")
    dest = out / "fits" / tag
    dest.mkdir(parents=True, exist_ok=True)
    fd = os.environ.get("MILAI_R2_FIT_UNIT_FD")
    with (
        phase_unit(phase_directory(dest), "fit", inherited_fit_fd=int(fd) if fd else None),
        fit_owner(dest, dest),
        fit_window(dest, device),
    ):
        run_fit(root, dataset, arm, seed, device, profile, no_set, dest)


def run_fit(root, dataset, arm, seed, device, profile, no_set, dest):
    with (root / "r2/.prepare-fit.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = training_data(root, dataset, profile=profile, no_set=no_set)
    weights = root_weights(rows)
    torch.manual_seed(seed)
    torch.set_num_threads(1)
    parent = parent_checkpoint(root, seed)
    recover = root / "staging" / "r2-recovery" / dest.name
    rolling = recover / "resume.pt"
    if rolling.is_file() or (dest / "complete.json").is_file():
        config = read(parent / "controller.json")
        config.update(
            quality_semantics="absolute_anchor" if arm == "abs_s" else "signed_advantage",
            anchor_rule="current_delivery",
            no_set=no_set,
        )
        model = PretrainedControl(**config, device=device)
    else:
        model = PretrainedControl.load(parent, device=device)
        proof = read(parent / "fit_completion.json")
        with torch.inference_mode():
            q, f = model.score(proof["online"])
            torch.testing.assert_close(
                torch.stack([q, f]).cpu(), torch.tensor(proof["scores"]), atol=0, rtol=0
            )
        if profile and (root / "r2/collect-pilot/complete.json").is_file():
            from milai_lab.runners.control_r2_diagnostics import checkpoint_diagnostics

            with torch.random.fork_rng(devices=[model.device.index or 0]):
                for name in ("DQ", "PQ-A"):
                    baseline = (
                        model
                        if name == "DQ"
                        else PretrainedControl.load(
                            root / f"weights/round-models/a11-f11-{name}-6000/checkpoint",
                            device=device,
                        )
                    )
                    started = time.perf_counter()
                    before = dict(baseline.counters)
                    directory = root / "r2/frozen-diagnostics" / name
                    if not (directory / "resources.json").is_file():
                        checkpoint_diagnostics(root, baseline, directory)
                        write_json(
                            directory / "resources.json",
                            dict(
                                device=str(baseline.device),
                                wall_s=time.perf_counter() - started,
                                measured_gpu_ms=baseline.counters["forward_gpu_ms"]
                                - before["forward_gpu_ms"],
                            ),
                        )
                    del baseline
        if no_set:
            # Check the actual cost row on the same ablated input before and after quality reset.
            # The original R1 full-input reload was already compared with its saved receipt above.
            model.no_set = True
            with torch.inference_mode():
                _, f = model.score(proof["online"])
        model.initialize_r2(arm, no_set=no_set)
        with torch.inference_mode():
            after_q, after_f = model.score(proof["online"])
            if not torch.equal(f, after_f) or not torch.all(after_q == 0.5):
                raise ValueError(
                    "Initialization changed inherited cost or failed to zero quality rows"
                )
            n = model.net_from_scores(proof["online"], after_q, after_f, 0.05)
            publish(
                dest / "initialization.json",
                dict(
                    parent=str(parent),
                    legacy_reload_equal=True,
                    cost_preserved=True,
                    quality_probabilities=0.5,
                    ranked_action_ids=[
                        proof["online"]["actions"][i]["id"]
                        for i in n.mean(1).argsort(descending=True, stable=True).tolist()
                    ],
                    initial_relative_scores=n.tolist(),
                ),
            )
    model.train()
    if profile and not (dest / "complete.json").exists():
        publish(dest / "batch-parity.json", check_batch_parity(model, rows, weights, seed))
    torch.cuda.reset_peak_memory_stats()
    total_updates = 6 * math.ceil(len(rows) / 32)
    warmup = max(1, round(0.05 * total_updates))
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-5, weight_decay=0.01, fused=True)
    scheduler = torch.optim.lr_scheduler.LambdaLR(
        optimizer,
        lambda n: min((n + 1) / warmup, max(0.0, (total_updates - n) / (total_updates - warmup))),
    )
    cal_path = root / "r2" / "gradient-calibration.json"
    if not profile:
        with (root / "r2/.gradient-calibration.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not cal_path.exists():
                if seed != 11 or no_set:
                    raise ValueError("Calibrate once using unmodified seed11 TRAIN inputs")
                publish(cal_path, calibrate(model, rows, weights, seed))
    alpha = {"alpha_advantage": 1.0, "alpha_cross": 0.0} if profile else read(cal_path)
    target = read(root / "r2" / ("profile-pool" if profile else "train-pool") / "target.json")
    if seed != 11:
        sources = [Path(item["directory"]) for item in target["sources"]]
        own_target = compatible_target(root, sources, dataset, seed=seed)
        if {**target, "parent": own_target["parent"]} != own_target:
            raise ValueError("Seed-specific parent changes the shared outcome target")
        target = own_target
    parent = parent_checkpoint(root, seed)
    lineage = []
    ancestor = parent
    while ancestor:
        record = read(ancestor.parent / "run.json")
        c = record["contract"]
        lineage.append(
            dict(
                checkpoint=str(ancestor),
                run=str(ancestor.parent / "run.json"),
                objective=c["supervision_mode"],
                seed=c["seed"],
                roots=record["roots"],
                distinct_registered_groups=len(c["fitted_groups"]),
                input=c["input"],
            )
        )
        ancestor = Path(c["parent"]) if c.get("parent") else None
    fitted_groups = set(read(parent.parent / "run.json")["contract"]["fitted_groups"])
    contract = dict(
        arm=arm,
        seed=seed,
        parameter_count=sum(p.numel() for p in model.parameters()),
        trainable_parameters=sum(p.numel() for p in model.parameters() if p.requires_grad),
        parent=str(parent),
        target=target,
        quality_semantics=model.quality_semantics,
        anchor_rule=model.anchor_rule,
        observation_protocol=dataset.observation_protocol,
        supervision_mode=arm,
        input_protocol="r2_shared_legal_state_v1",
        no_set=no_set,
        source_weights=SOURCE_WEIGHT,
        root_count=len(rows),
        alpha_advantage=1 if arm == "abs_s" else alpha["alpha_advantage"],
        alpha_cross=alpha["alpha_cross"] if arm == "adv_x" else 0,
        epochs=6,
        root_batch=32,
        sequence_limit=2048,
        padded_limit=model.encoder_batch_tokens,
        object_batch=model.object_batch,
        lr=1e-5,
        weight_decay=0.01,
        clip=1,
        optimizer="fused_adamw",
        precision="bf16_autocast_fp32_parameters",
        warmup_updates=warmup,
        total_updates=total_updates,
        profile=profile,
        fitted_groups=sorted(fitted_groups | set(weights)),
        parent_lineage=lineage,
        sha_validation=False,
    )
    publish(dest / "contract.json", contract)
    if (dest / "complete.json").exists():
        return
    # Recovery uses /cra staging. Retained epoch weights use persistent storage.
    recover = root / "staging" / "r2-recovery" / dest.name
    recover.mkdir(parents=True, exist_ok=True)
    rolling = recover / "resume.pt"
    last = 0
    if rolling.is_file():
        old = torch.load(rolling, map_location="cpu", weights_only=True, mmap=True)
        if old["contract"] != contract:
            raise ValueError("Recovered fit contract differs")
        model.load_state_dict(old["model"])
        optimizer.load_state_dict(old["optimizer"])
        scheduler.load_state_dict(old["scheduler"])
        torch.set_rng_state(old["cpu_rng"])
        torch.cuda.set_rng_state(old["cuda_rng"], device=device)
        last = old["update"]
        del old
    invocation = f"{time.time_ns()}-{os.getpid()}"
    delivery_log = dest / "executions" / (invocation + ".jsonl")
    delivery_log.parent.mkdir(exist_ok=True)
    update = 0
    for epoch in range(1, 7):
        for batch in batches(rows, seed + epoch - 1):
            update += 1
            if update <= last:
                continue
            m = step(
                model,
                batch,
                weights,
                optimizer,
                scheduler,
                arm,
                seed,
                alpha,
                inspect=update == 16 and not profile,
            )
            with delivery_log.open("a") as journal:
                summary = {
                    k: m[k]
                    for k in (
                        "roots",
                        "wall_s",
                        "input_tokens",
                        "batch_padded_tokens",
                        "cuda_forward_ms",
                        "cuda_backward_ms",
                        "cuda_optimizer_ms",
                    )
                }
                journal.write(
                    json.dumps(dict(update=update, epoch=epoch, resumed_from=last, **summary))
                    + "\n"
                )
            write_json(
                dest / "updates" / f"{update:04}.json", dict(epoch=epoch, update=update, **m)
            )
            if profile and update == 16:
                publish(dest / "complete.json", dict(status="completed", real_optimizer_batches=16))
                return
            if update % 32 == 0 or update % math.ceil(len(rows) / 32) == 0:
                tmp = rolling.with_suffix(".new")
                torch.save(
                    dict(
                        contract=contract,
                        update=update,
                        model=model.state_dict(),
                        optimizer=optimizer.state_dict(),
                        scheduler=scheduler.state_dict(),
                        cpu_rng=torch.get_rng_state(),
                        cuda_rng=torch.cuda.get_rng_state(device),
                    ),
                    tmp,
                )
                tmp.replace(rolling)
        if epoch in (2, 4, 6):
            cp = dest / f"epoch-{epoch}"
            if not cp.exists():
                if last > update:
                    raise ValueError("Missing earlier retained checkpoint")
                from milai_lab.runners.control_r2_storage import save_epoch

                save_epoch(model, cp, parent / "control.pt", root, compact=seed != 11 or no_set)
            if last <= update:
                with torch.random.fork_rng(devices=[model.device.index or 0]):
                    check = PretrainedControl.load(cp, device=device)
                model.eval()
                with torch.inference_mode():
                    sample = read_gzip(Path(rows[0]["path"]))["online"]
                    old = model.net_values(sample, 0.05)
                    reloaded = check.net_values(sample, 0.05)
                    if not torch.equal(old, reloaded):
                        raise ValueError("R2 checkpoint reload changed scores")
                from milai_lab.runners.control_r2_diagnostics import checkpoint_diagnostics

                checkpoint_diagnostics(root, check, dest / "diagnostics" / f"epoch-{epoch}")
                model.train()
                del check
    publish(
        dest / "run.json",
        dict(
            status="completed",
            contract=contract,
            optimizer_updates=update,
            roots=6 * len(rows),
            reload_scores_equal=True,
        ),
    )
    publish(
        dest / "complete.json",
        dict(status="completed", updates=update, root_exposures=6 * len(rows), epochs=[2, 4, 6]),
    )
    if rolling.exists():
        rolling.unlink()


def verify_matched_batch(root, dataset, device):
    """Compare actual 32-root computations and Host deliveries without sending a Reader request."""
    from milai_lab.methods.memory_control import FixedContextMemoryPolicy
    from milai_lab.runners.pretrained_control_train import restore_terminal_history
    from milai_lab.runners.qrag_milai_env import cold_root, collect_terminal

    out = root / "r2"
    if (out / "full-batch-parity.json").is_file():
        return
    start = time.perf_counter()
    rows = training_data(root, dataset, profile=False)
    weights = root_weights(rows)
    alpha = read(out / "gradient-calibration.json")
    probe = next(b for b in alpha["norms"] if b["nonzero_paired_root_gradients"])
    indexed = {r["root"]: r for r in rows}
    batch = [indexed[k] for k in probe["roots"]]
    if len(batch) != 32:
        raise ValueError("Expected a full calibrated TRAIN batch")
    raw = [restore_terminal_history(read_gzip(Path(r["path"]))) for r in batch]
    reference = None
    common = collate(batch)
    for arm in ARMS:
        torch.manual_seed(11)
        m = PretrainedControl.load(parent_checkpoint(root, 11), device=device)
        m.initialize_r2(arm)
        with torch.inference_mode():
            outputs = forward(m, batch, common)
            ranks = []
            for row, (z, f) in zip(raw, outputs, strict=True):
                if z.count_nonzero().item():
                    raise ValueError("R2 quality logits differ at initialization")
                net = m.net_from_scores(row["online"], z.sigmoid(), f, 0.05)
                ranks.append(net.mean(1).argsort(descending=True, stable=True).cpu().tolist())
            costs = [f.detach().cpu() for _, f in outputs]
        if reference is None:
            reference = (ranks, costs)
        elif ranks != reference[0] or not all(
            torch.equal(x, y) for x, y in zip(costs, reference[1], strict=True)
        ):
            raise ValueError(
                "Initial four-head costs or relative rankings differ across real roots"
            )
        del m, outputs
    model = PretrainedControl.load(out / "fits/adv_x-f11/epoch-6", device=device)
    # The outer controller retains activation checkpointing. All stochastic layers are disabled.
    model.train()
    model.reranker.eval()
    model.heads.eval()
    parameters = [
        next(
            p
            for n, p in model.reranker.named_parameters()
            if "encoder.layer.0" in n and p.ndim == 2
        ),
        *[head[-1].weight for head in model.heads],
    ]
    variants, grads = [], []
    for bucketed in (False, True):
        outputs = (
            forward(model, batch, common)
            if bucketed
            else [
                model.score_encoded(r["sequences"], r["owners"], r["levels"], r["features"])
                for r in batch
            ]
        )
        parts = r2_batch_terms(
            batch, outputs, model.quality_semantics, weights, 11, model.cost_scale
        )
        loss = (
            alpha["alpha_advantage"] * parts["advantage"]
            + 0.5 * parts["value"]
            + 0.1 * parts["cost"]
            + 0.1 * parts["reconstruction"]
            + alpha["alpha_cross"] * parts["cross"]
        )
        derivatives = torch.autograd.grad(loss, parameters)
        grads.append([g.detach().cpu() for g in derivatives])
        actions = []
        with torch.no_grad():
            for row, (z, f) in zip(raw, outputs, strict=True):
                net = model.net_from_scores(row["online"], z.sigmoid(), f, 0.05)
                actions.append(row["online"]["actions"][net.mean(1).argmax().item()]["id"])
        variants.append(
            dict(
                loss=loss.item(),
                components={k: v.item() for k, v in parts.items()},
                actions=actions,
            )
        )
        del outputs, derivatives, loss, parts
    delivered = []
    with closing(connect(dataset.path)) as db:
        for i, row in enumerate(raw):
            task = db.execute(
                "SELECT * FROM experiment_tasks WHERE id=? AND experiment_role='train'",
                (row["task_id"],),
            ).fetchone()
            prefix = row["online"]["observation"]["action_history"]
            records = {}
            pool = None
            actions = [v["actions"][i] for v in variants]
            for aid in dict.fromkeys(actions):
                s, offered, _ = cold_root(dataset, db, task, 2048, prefix, pool)
                pool = s.pool
                first = next(a for a in offered if a.id == aid)
                records[aid] = collect_terminal(s, FixedContextMemoryPolicy(4), 11, first)
            lrec, rrec = [records[aid] for aid in actions]
            delivered.append(
                dict(
                    root=row["root_state_id"],
                    sequential=actions[0],
                    bucketed=actions[1],
                    same_final_wire=lrec["reader_wire"] == rrec["reader_wire"],
                    both_wires_assembled=all(x["reader_wire"] is not None for x in (lrec, rrec)),
                )
            )
    publish(
        out / "full-batch-parity.json",
        dict(
            roots=probe["roots"],
            frozen_parent_rankings_equal=True,
            frozen_parent_future_costs_equal=True,
            quality_logits_zero=True,
            sequential=variants[0],
            bucketed=variants[1],
            delivery=delivered,
            encoder_probe_and_four_output_weights_max_abs_gradient_error=[
                (a - b).abs().max().item() for a, b in zip(*grads, strict=True)
            ],
            encoder_probe_and_four_output_weights_gradient_l2=[
                [g.norm().item() for g in run] for run in grads
            ],
            changed_actions=sum(r["sequential"] != r["bucketed"] for r in delivered),
            changed_pi0_terminal_wires=sum(not r["same_final_wire"] for r in delivered),
            wall_s=time.perf_counter() - start,
            new_reader_requests=0,
        ),
    )
