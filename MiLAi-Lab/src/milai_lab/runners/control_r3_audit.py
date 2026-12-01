"""Zero-Reader checks on real Host snapshots plus full-support enumerations."""

from __future__ import annotations

import copy
import itertools
import math
import time
from dataclasses import replace

import torch

from milai_lab.methods.memory_control import FixedContextMemoryPolicy
from milai_lab.methods.memory_token_policy import MemoryTokenPolicy, visible_observation
from milai_lab.methods.policy_iteration_objective import anchored_loss
from milai_lab.runners.control_policy_iteration import read_gzip, write_gzip
from milai_lab.runners.control_r3_fit import improve
from milai_lab.runners.control_r3_host import public_json
from milai_lab.runners.control_r3_warm import SOURCES
from milai_lab.runners.pretrained_control_train import restore_terminal_history
from milai_lab.runners.qrag_milai_env import cold_root, collect_terminal


def objective_checks():
    raw = torch.tensor([0.4, -0.6, 0.2, 0.8], dtype=torch.double, requires_grad=True)
    anchor = 2
    ref = torch.tensor([0.15, 0.21, 0.4, 0.24], dtype=torch.double).log()
    utility = [-0.1, 0.8, 0.3, -0.15]
    lp = raw.log_softmax(0)
    advantage = raw.new_tensor(utility) - utility[anchor]
    exact = -(lp.exp() * advantage).sum() + 0.05 * (lp.exp() * (lp - ref)).sum()
    (grad,) = torch.autograd.grad(exact, raw)
    results = []
    for p in ([0.1, 0.2, 0, 0.7], [0.7, 0.2, 0, 0.1], [1 / 3, 1 / 3, 0, 1 / 3]):
        for k in (1, 3):
            losses = [
                (
                    math.prod(p[i] for i in draws)
                    * anchored_loss(raw, ref, p, draws, utility, anchor)
                )
                for draws in itertools.product((0, 1, 3), repeat=k)
            ]
            estimate = torch.stack(losses).sum()
            (observed,) = torch.autograd.grad(estimate, raw)
            results.append(
                dict(
                    k=k,
                    mu=p,
                    loss_error=abs((estimate - exact).item()),
                    gradient_error=(observed - grad).abs().max().item(),
                )
            )
    if max(max(r["gradient_error"], r["loss_error"]) for r in results) > 1e-12:
        raise ValueError("Proposal expectation or gradient failed")
    return results


def stage_a(project, ds, db, enc):
    torch.manual_seed(11)
    model = MemoryTokenPolicy().to(enc.device).eval()
    # Nonconstant probe logits detect information, including common zero-initial readout mistakes.
    with torch.no_grad():
        model.readout[-1].weight.normal_(0, 0.03)
    paths = sorted((project / "r2/collect-main/train/packs").glob("*.json.gz"))
    report = []
    for source in SOURCES:
        pack = next(
            restore_terminal_history(r)
            for p in paths
            if source.split("_")[0] in p.name
            and (r := read_gzip(p))["source"] == source
            and len(r["online"]["observation"].get("action_history", [])) >= 2
        )
        task = db.execute(
            "SELECT * FROM experiment_tasks WHERE id=? AND experiment_role='train'",
            (pack["task_id"],),
        ).fetchone()
        prefix = pack["online"]["observation"]["action_history"]
        replay, menu, _ = cold_root(ds, db, task, 2048, tuple(prefix))
        online = replay.online(menu)
        if public_json(online) != pack["online"]:
            raise ValueError("Historical public decision failed real Host replay")
        view = visible_observation(enc.tokenizer, online)

        def forward(v, task=task):
            with torch.no_grad():
                return model(v, enc.encode(task["id"], v)).log_softmax(0).cpu()

        enc.cache.clear()
        begin = time.perf_counter()
        baseline = forward(view)
        cold = time.perf_counter() - begin
        first = enc.counts["first_encodes"]
        begin = time.perf_counter()
        warm = forward(view)
        warm_s = time.perf_counter() - begin
        if not torch.equal(baseline, warm) or first != enc.counts["first_encodes"]:
            raise ValueError("Warm cache differs")
        # Change a genuinely unread object's backing source, freeze already public preflight.
        opened = {
            oid for vid in replay.opened.values() for oid, _, _ in replay.pool.views[vid].ranges
        }
        unread = next(
            oid
            for a in menu
            if a.kind == "READ"
            for oid, _, _ in replay.pool.views[replay.pool.bound_view(replay.focus, a)].ranges
            if oid not in opened
        )
        obj = replay.pool.objects[unread]
        changed = replace(obj, body="PRIVATE COUNTERFACTUAL")
        replay.pool.by_ref[replay.pool.ref(unread)] = changed
        replay.pool.objects[unread] = changed
        observed = replay.online(replay.actions(replay.state))
        replay.pool.objects[unread] = obj
        replay.pool.by_ref[replay.pool.ref(unread)] = obj
        hidden = visible_observation(enc.tokenizer, observed)
        if observed != online or hidden != view or not torch.equal(baseline, forward(hidden)):
            raise ValueError("Unread source changed public probabilities")
        perm = list(reversed(range(len(menu))))
        scrambled = replay.online([menu[i] for i in perm])
        scrambled["observation"]["pending_candidates"].reverse()
        reordered = forward(visible_observation(enc.tokenizer, scrambled))[perm]
        torch.testing.assert_close(reordered, baseline, rtol=1e-5, atol=2e-6)
        enc.cache.clear()
        torch.testing.assert_close(forward(view), baseline, rtol=0, atol=0)
        one = copy.deepcopy(view)
        one.slots[-1].version += ".revised"
        first = enc.counts["first_encodes"]
        forward(one)
        if enc.counts["first_encodes"] != first + 1:
            raise ValueError("New view version failed to invalidate one pair")
        identity = enc.identity
        enc.identity = (*identity, "independent-revision")
        first = enc.counts["first_encodes"]
        forward(view)
        if first == enc.counts["first_encodes"]:
            raise ValueError("New encoder identity reused old cache")
        enc.identity = identity
        # Successful READ exposes a genuinely new body to the first-encode path.
        action = next(a for a in menu if a.kind == "READ")
        replay.take(action)
        replay.menu(6)
        first = enc.counts["first_encodes"]
        begin = time.perf_counter()
        forward(visible_observation(enc.tokenizer, replay.online(replay.actions(replay.state))))
        new_s = time.perf_counter() - begin
        newly_encoded = enc.counts["first_encodes"] - first
        if newly_encoded < 1:
            raise ValueError("Changed Host state produced no first encodes")
        s = ds.start_task(
            db, task, replay.pool, replay.focus, replay.initial_packet.material_tokens
        )
        s.state.action_history = []
        s.replay(6, ["search"])
        forced = s.actions(s.state)
        if len(forced) != 1 or forced[0].kind != "HANDOFF":
            raise ValueError("Empty-budget Host did not expose the forced anchor")
        term = collect_terminal(s, FixedContextMemoryPolicy(4), 11)
        if not term["reader_wire"] or term["action_trace"] != [forced[0].id]:
            raise ValueError("Forced handoff did not build its terminal wire")

        # Ask the same evidence executor for actual delivery-selection variants.
        def observation_only(task=task):
            alt, _, _ = cold_root(ds, db, task, 2048)
            alt.ops.delivery_selection = True
            reads = alt.actions(alt.state)
            observed = next(
                a for a in reads if a.kind == "READ" and a.parameters.get("observe_only")
            )
            if not alt.take(observed):
                raise ValueError("Host failed a permitted observation-only read")
            alt.menu(6)
            return alt, alt.actions(alt.state)

        alt, variants = observation_only()
        additional = visible_observation(enc.tokenizer, alt.online(variants))
        offered = [i for i, a in enumerate(variants) if a.kind == "HANDOFF"]
        other = next(i for i in offered if variants[i].parameters.get("delivery_indices"))
        scores = forward(additional)[[additional.anchor, other]]
        if scores[0].item() == scores[1].item() or not additional.selected[other]:
            raise ValueError("Parameterized deliveries were collapsed")
        packets = []
        for i in (additional.anchor, other):
            trial, opts = observation_only()
            stopped = collect_terminal(trial, FixedContextMemoryPolicy(4), 11, opts[i])
            if stopped["action_trace"] != [opts[i].id] or not stopped["reader_wire"]:
                raise ValueError("Parameterized HANDOFF did not terminate at its selected delivery")
            packets.append(stopped["reader_wire"])
        if packets[0] == packets[1]:
            raise ValueError("Empty and selected real delivery yielded the same terminal wire")
        report.append(
            dict(
                source=source,
                task=task["id"],
                prefix=prefix,
                hidden_intervened=unread,
                legal_probabilities=baseline.exp().tolist(),
                forced_trace=term["action_trace"],
                additional_handoff_logp=scores.tolist(),
                cold_seconds=cold,
                warm_seconds=warm_s,
                read_first_seconds=new_s,
                read_new_pairs=newly_encoded,
            )
        )
    for bad in [("different", "menu"), ("pi0", "different")]:
        try:
            improve(
                model,
                enc,
                [dict(zip(("continuation", "environment"), bad, strict=True), role="train")],
                [],
                11,
                ("pi0", "menu"),
            )
        except ValueError as e:
            if "Incompatible" not in str(e):
                raise
        else:
            raise ValueError("Incompatible rollout label admitted")
    view = visible_observation(enc.tokenizer, online)
    model.train()
    model(view, enc.encode(task["id"], view)).sum().backward()
    if enc.encoder.training or any(
        p.requires_grad or p.grad is not None for p in enc.encoder.parameters()
    ):
        raise ValueError("Backbone moved into training")
    out = dict(
        real_host=report,
        objective=objective_checks(),
        observations="actual Host legal menu only",
        frozen_parameters=sum(p.numel() for p in enc.encoder.parameters()),
        trainable_parameters=sum(p.numel() for p in model.parameters()),
        encoder_identity=enc.identity,
        encoder_counts=dict(enc.counts),
        reader_requests=0,
        sha_validation=False,
    )
    write_gzip(project / "r3/stage-a.json.gz", out)
    return out
