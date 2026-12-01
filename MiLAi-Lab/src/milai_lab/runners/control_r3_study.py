"""Preregister and run the two-round MTPI pilot before considering larger experiments."""

from __future__ import annotations

import random
import time
from collections import defaultdict
from pathlib import Path

from milai_lab.methods.memory_token_policy import visible_observation
from milai_lab.methods.pretrained_control import PretrainedControl, PretrainedPolicy
from milai_lab.runners.control_policy_iteration import read_gzip, write_gzip
from milai_lab.runners.control_r2_pool import publish, read
from milai_lab.runners.control_r3_fit import improve, load_head, save_head
from milai_lab.runners.control_r3_rollouts import ENVIRONMENT, Actor, native_queue, stream_seed
from milai_lab.runners.control_r3_warm import SOURCES, TEACHER
from milai_lab.runners.memory_control_outcome_run import comparison_protocol

COST_CURVE = dict(
    condition="primary M/B0 actual source-macro input outside +/-5%",
    extra_material_limit=1024,
    primary_material_limit=2048,
    evaluation="all frozen B0/B1/M on the same 48 DEV units and action seeds",
    checkpoint_selection=False,
    training_labels=False,
    stage_total_physical_cap=1200,
)


def registration(project, host, seed):
    ds, db = host.dataset, host.db
    dev, calibration, natural = [], [], {}
    curve = read(project / "rosters/curve-2048.json")
    cal = read(project / "rosters/calibration-2048.json")
    warm = {(r["source"], r["group"]) for r in read(project / "r3/warm-roster.json")["population"]}
    for i, source in enumerate(SOURCES):
        excluded = {g for s, g in warm if s == source}
        # Use previously measured development groups preferentially, preserving new-
        # confirmation inventory.
        rng = random.Random(seed + i)  # noqa: S311
        for roster, output, required in ((cal, calibration, 8), (curve, dev, 16)):
            by_group = defaultdict(list)
            for row in roster["tasks"]:
                if row["dataset"] == source and row["native_group"] not in excluded:
                    by_group[row["native_group"]].append(row["task_id"])
            candidates = list(by_group)
            rng.shuffle(candidates)
            first = [(rng.choice(by_group[g]), g) for g in candidates]
            more = native_queue(db, "dev", source, seed + i)
            import itertools

            count = 0
            for tid, group in itertools.chain(first, more):
                if group in excluded:
                    continue
                output.append(dict(source=source, task=tid, group=group))
                excluded.add(group)
                count += 1
                if count == required:
                    break
            if count != required:
                raise ValueError("Incomplete development group inventory")
        natural[source] = []
        for tid, group in native_queue(db, "train", source, seed + 100 + i):
            if group in {r["group"] for r in dev + calibration if r["source"] == source}:
                raise ValueError("Native TRAIN/DEV overlap")
            natural[source].append(dict(task=tid, group=group))
            if len(natural[source]) == 32:
                break
    spec = dict(
        stage="B",
        dataset_run=ds.run_id,
        base="cf723bb7",
        sha_validation=False,
        teacher_checkpoint=str(project / TEACHER),
        encoder=host.encoder.identity,
        retriever=host.hybrid.model_identity(),
        environment=ENVIRONMENT,
        reader=comparison_protocol(ds, {"mode": "full_episode"}),
        lambda_input=0.05,
        cost_scale=2048,
        pair_input="mean actual prompt tokens per physical pair member",
        stages=dict(
            rounds=2, roots=48, draws=4, repeat_roots=12, dev_units=48, hard_requests=host.limit
        ),
        sampling=(
            "categorical for continuation and deployment; K=4 iid, 1/2 uniform conditional mixture"
        ),
        seed=dict(
            fit=seed,
            collection=seed,
            action="SeedSequence(task,registered stream,action,member)",
            reader=11,
            independent="fresh physical response to the identical recorded wire",
        ),
        suffix_fraction=[0.5, 0.25],
        optimizer=dict(
            lr=0.0001, kl=0.05, max_dev_kl=0.02, passes=2, weight_decay=0.01, clip=1, batch=32
        ),
        repeats=(
            "uniform sample of four of the 16 roots per source per round, "
            "before generating outcomes"
        ),
        natural_sampling=(
            "four same early cold roots per source per round; half remaining "
            "natural roots cold, half uniform over live prefixes of one "
            "sampled episode"
        ),
        warm=(
            "source and native-group normalized imitation, capped at 1000 "
            "roots per source per teacher"
        ),
        course=(
            "historical successful exact wire or fresh TRAIN discovery; "
            "preserve prefix operations, history and budget"
        ),
        expansion=(
            "require reproducible positive suffix utility, a paired early "
            "improvement with changed continuation, learned semantic "
            "sensitivity, and positive cold M-B1 macro quality"
        ),
        primary=(
            "M minus B0 source-macro native quality with actual mean Reader "
            "input within five percent; development target +1 point"
        ),
        dev=dev,
        kl_observations=calibration,
        natural=natural,
    )
    publish(host.out / "registration.json", spec)
    return spec


def course(project, host, reference, sources=SOURCES):
    out = host.out / "course.json.gz"
    if out.exists():
        return read_gzip(out)
    result = {}
    for source in sources:
        dest = host.out / f"course-{source}.json.gz"
        if dest.is_file():
            result[source] = read_gzip(dest)
            continue
        found = read_gzip(project / f"r3/course-{source}.json.gz")
        paths = list(found["paths"])
        occupied = {p["group"] for p in paths}
        attempts = []
        candidates = [c for c in found["candidates"] if c["group"] not in occupied]
        # At most 12 TRAIN units per source. Only a new real successful measurement
        # certifies a remapped path.
        for i, item in enumerate(candidates[:12]):
            if len(paths) >= 12:
                break
            root = host.root(item["task"], "train")
            prefix = item["path"]
            jobs = host.jobs(
                root, prefix, "handoff", reference, f"mining-{source}-{i}", stream_seed(11, i)
            )
            measured = host.measure(jobs)
            attempts.append(dict(candidate=item, measurement=measured))
            if measured.get("quality", 0) >= 0.5:
                paths.append(
                    dict(item, discovery="fresh_native_terminal", quality=measured["quality"])
                )
        if not paths:
            raise ValueError(f"No real successful hybrid suffix in {source}")
        result[source] = dict(paths=paths, fresh_attempts=attempts)
        write_gzip(dest, result[source])
    if set(result) == set(SOURCES):
        write_gzip(out, result)
    return result


def natural_prefix(root, actor, seed):
    s, menu = root.fork()
    prefixes = [list(s.prefix)]
    while len(s.prefix) < 5:
        aid = actor.choose(s.state, menu) if len(menu) > 1 else menu[0].id
        action = next(a for a in menu if a.id == aid)
        if action.kind == "HANDOFF":
            break
        if not s.take(action):
            raise ValueError("Visited prefix failed a legal read")
        s.menu(6)
        menu = s.actions(s.state)
        prefixes.append(list(s.prefix))
    return random.Random(seed).choice(prefixes)  # noqa: S311


def train_roster(host, reg, paths, head, round_id, only_source=None, natural_only=False):
    out = host.out / (
        f"r{round_id}-{only_source}-roster.json" if only_source else f"r{round_id}-roster.json"
    )
    if natural_only:
        out = host.out / f"r{round_id}-{only_source}-natural.json"
    if out.exists():
        return read(out)
    result = []
    for j, source in enumerate(SOURCES):
        if only_source and source != only_source:
            continue
        prior = host.out / f"r{round_id}-{source}-roster.json"
        if prior.exists():
            result.extend(read(prior))
            continue
        suf = 8 if round_id == 1 else 4
        queue = reg["natural"][source]
        successes = paths[source]["paths"] if not natural_only else []
        repeats = random.Random(stream_seed(11, round_id, j)).sample(range(16), 4)  # noqa: S311
        for i in range(16):
            if natural_only and i < suf + 4:
                continue
            origin, prefix = "natural_cold", ["search"]
            if i < suf:
                chosen = successes[(i if round_id == 1 else i + 8) % len(successes)]
                prefix = chosen["path"][:-1]
                if round_id == 2 and len(prefix) > 2:
                    prefix = prefix[:-1]
                origin = "legal_suffix"
            elif i < suf + 4:
                chosen = successes[(i - suf) % len(successes)]
                origin = "paired_early_cold"
            else:
                chosen = queue[(round_id - 1) * 16 + i]
            tid = chosen["task"]
            seed = stream_seed(11, tid, 0 if origin == "paired_early_cold" else i + 1, 17)
            if origin == "natural_cold" and i % 2:
                root = host.root(tid, "train")
                actor = Actor(head, host.encoder, tid, stream_seed(seed, 33))
                prefix = natural_prefix(root, actor, seed)
                origin = "natural_visited"
            result.append(
                dict(
                    source=source,
                    group=chosen["group"],
                    task=tid,
                    prefix=prefix,
                    id=f"{j}-{i}",
                    seed=seed,
                    repeat=i in repeats,
                    origin=origin,
                )
            )
    publish(out, result)
    return result


def kl_states(host, registered, model):
    result = []
    for r in registered:
        root = host.root(r["task"], "dev")
        session, menu = root.fork()
        view = visible_observation(host.encoder.tokenizer, session.online(menu))
        x = host.encoder.encode(r["task"], view)
        result.append((view, x, model(view, x).log_softmax(0).detach()))
    return result


def evaluation(project, host, reg, seed, budget=2048):
    host.material_limit = budget
    prefix = "dev" if budget == 2048 else f"dev{budget}"
    heads = {
        name: load_head(project / "r3" / name, host.encoder).eval().requires_grad_(False)
        for name in ("pi0", "pi2")
    }
    teacher = PretrainedPolicy(
        PretrainedControl.load(project / TEACHER, device=str(host.encoder.device)).eval(), 0.1
    )
    for j, r in enumerate(reg["dev"]):
        for k in range(3):
            method = ("B0", "B1", "M")[(j + k) % 3]
            path = host.out / prefix / f"{method}-{j}.json.gz"
            if path.exists():
                continue
            # All three configurations run on the same literal cold task, in rotating order.
            start = time.perf_counter()
            host.cache.clear()
            root = host.root(r["task"], "dev")
            jobs = host.jobs(
                root,
                ["search"],
                None,
                heads["pi0" if method == "B1" else "pi2"],
                f"{prefix}-{method}-{j}",
                stream_seed(seed, r["task"], 777),
                teacher=teacher if method == "B0" else None,
            )
            val = host.measure(jobs)
            elapsed = time.perf_counter() - start
            write_gzip(
                path,
                dict(**r, method=method, budget=budget, measured=val, group_wall_seconds=elapsed),
            )
        print("DEV", j + 1, "units", host.meter.calls, "physical", flush=True)


def run_stage_b(project, host, seed):
    if not (project / "r3/stage-a.json.gz").exists():
        raise ValueError("Stage A has not passed")
    spec = registration(project, host, seed)
    publish(host.out / "cost-curve-registration.json", COST_CURVE)
    fallback = dict(
        condition="round 1 accepts zero optimizer steps",
        revised_lr=0.000025,
        passes_after_rejection=1,
        continuation="retain the revised LR in the second round; no second revision",
    )
    publish(host.out / "optimizer-contingency.json", fallback)
    for round_id in (1, 2):
        old = f"pi{round_id - 1}"
        ref = load_head(project / "r3" / old, host.encoder).eval().requires_grad_(False)
        paths = course(project, host, ref)
        roster = train_roster(host, spec, paths, ref, round_id)
        roots = []
        for i, r in enumerate(roster):
            primary = host.sample_root(r, ref, old, round_id)
            roots.append(primary)
            if r["repeat"]:
                host.sample_root(r, ref, old, round_id, repeat=True)
            print("round", round_id, "root", i + 1, "physical", host.meter.calls, flush=True)
        target = project / "r3" / f"pi{round_id}"
        if not (target / "policy.pt").exists():
            if any(o["utility"] is None for r in roots for o in r["outcomes"].values()):
                raise ValueError(
                    "Unresolved sampled terminal; preserve observed receipts before recovery"
                )
            calibration = kl_states(host, spec["kl_observations"], ref)
            lr = read(project / "r3/pi1/contract.json")["lr"] if round_id == 2 else 0.0001
            head, diagnostics = improve(
                ref, host.encoder, roots, calibration, seed, (old, ENVIRONMENT), lr=lr
            )
            initial_attempt = None
            if round_id == 1 and not any(step["accepted"] for step in diagnostics):
                initial_attempt = diagnostics
                lr = fallback["revised_lr"]
                head, diagnostics = improve(
                    ref,
                    host.encoder,
                    roots,
                    calibration,
                    seed,
                    (old, ENVIRONMENT),
                    lr=lr,
                    passes=fallback["passes_after_rejection"],
                )

            save_head(
                target,
                head,
                host.encoder.identity,
                dict(
                    parent=old,
                    round=round_id,
                    updates=diagnostics,
                    lr=lr,
                    initial_attempt=initial_attempt,
                    registered_train_roots=len(roots),
                ),
            )
    evaluation(project, host, spec, seed)
    from statistics import mean

    input_means = {}
    for method in ("M", "B0"):
        by_source = defaultdict(list)
        for j, r in enumerate(spec["dev"]):
            v = read_gzip(host.out / "dev" / f"{method}-{j}.json.gz")["measured"]
            by_source[r["source"]].append(v["input"])
        input_means[method] = mean(mean(rows) for rows in by_source.values())
    if abs(input_means["M"] / input_means["B0"] - 1) > 0.05:
        evaluation(project, host, spec, seed, budget=1024)


def first_source(project, host, source, seed, natural_only=False):
    if not (project / "r3/stage-a.json.gz").exists():
        raise ValueError("Stage A has not passed")
    spec = registration(project, host, seed)
    ref = load_head(project / "r3/pi0", host.encoder).eval().requires_grad_(False)
    paths = {} if natural_only else course(project, host, ref, (source,))
    roster = train_roster(host, spec, paths, ref, 1, only_source=source, natural_only=natural_only)
    for i, r in enumerate(roster):
        host.sample_root(r, ref, "pi0", 1)
        if r["repeat"]:
            host.sample_root(r, ref, "pi0", 1, repeat=True)
        print("round 1", source, "root", i + 1, "physical", host.meter.calls, flush=True)


def verify_completed_resume(project, host, seed):
    """Re-enter the pilot normally and compare the paid inventory and shared meter."""
    folder = host.out
    if (
        len(list((folder / "roots").glob("*.json.gz"))) != 120
        or len(list((folder / "dev").glob("*.json.gz"))) != 144
    ):
        raise ValueError("A completed two-round pilot and primary DEV are required")
    population = read(folder / "registration.json")["dev"]
    totals = {
        m: sum(
            read_gzip(folder / "dev" / f"{m}-{j}.json.gz")["measured"]["input"]
            for j in range(len(population))
        )
        for m in ("M", "B0")
    }
    if (
        abs(totals["M"] / totals["B0"] - 1) > 0.05
        and len(list((folder / "dev1024").glob("*.json.gz"))) != 144
    ):
        raise ValueError("The registered alternate-budget point has not closed")

    def inventory():
        return {
            p.name: (p.stat().st_size, p.stat().st_mtime_ns)
            for p in (folder / "receipts").glob("*.json.gz")
        }

    meter = Path(host.dataset.host.settings["budget_path"])
    before = inventory()
    debit = read(meter)["generation_requests"]
    run_stage_b(project, host, seed)
    after = inventory()
    if before != after or list((folder / "receipts").glob("*.inflight")):
        raise ValueError("Normal pilot resume changed a physical receipt")
    status = dict(
        physical_receipts_before=len(before),
        physical_receipts_after=len(after),
        all_receipts_unmodified=True,
        project_generation_before=debit,
        project_generation_after=read(meter)["generation_requests"],
    )
    dest = folder / "resume-check.json"
    if dest.exists() and read(dest) != status:
        dest = folder / "resume-history" / f"{time.time_ns()}.json"
    publish(dest, status)
