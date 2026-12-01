"""Train PQN with offline support-set feedback after actual legal operations."""

from __future__ import annotations

import copy

import torch
from transformers import AutoTokenizer

from milai_lab.methods.dataset_control_states import full_objects
from milai_lab.methods.memory_token_policy import visible_observation
from milai_lab.methods.qrag_support_adapted import SupportQ, support_returns
from milai_lab.runners.control_r2_pool import publish, read
from milai_lab.runners.control_r3_host import HostRoot, hybrid_index
from milai_lab.runners.control_r3_rollouts import native_queue
from milai_lab.runners.control_r3_warm import SOURCES


def episode(root, model, target, annotation, rng):
    """Support annotations are consumed only after action choice in this TRAIN evaluator."""
    if not annotation.sets:
        return [], []
    session, menu = root.fork()
    transitions, trace = [], []
    completed = False
    for _ in range(5):
        view = visible_observation(model.tokenizer, session.online(menu))
        with torch.no_grad():
            logits = model(view).sum(-1)
            values, ids = logits.topk(min(len(menu), 5))
            probs = (values / 0.005).softmax(0)
            vi = (probs * target(view).sum(-1)[ids]).sum().detach()
            idx = ids[torch.multinomial(probs.cpu(), 1, generator=rng).item()].item()
        action = menu[idx]
        if action.kind == "READ" or action.parameters:
            if not session.take(action):
                raise ValueError("Q-RAG failed a registered Host action")
        spans = [span for vid in session.opened.values() for span in root.pool.views[vid].ranges]
        actual = full_objects(spans, root.pool, annotation.positive)
        covered = [s for s in annotation.sets if s and s <= actual]
        reward = 0.0
        if covered and not completed:
            # Upstream TRAIN discounts redundant choices at first completion; Host objects
            # can contain several support facts in a single READ, so cap the ratio at one.
            all_opened = {oid for oid, _, _ in spans}
            reward = 0.5 + 0.5 * max(len(s) for s in covered) / max(len(all_opened), 1)
            completed = True
        transitions.append((view, idx, reward, vi))
        trace.append(
            dict(action=action.id, reward=reward, completed=completed, available=len(menu))
        )
        if action.kind == "HANDOFF" or len(session.prefix) >= 6:
            break
        session.menu(6)
        menu = session.actions(session.state)
    return transitions, trace


def train_support(project, ds, db, device, task_evidence, *, updates, batch, persist):
    if updates < 1 or batch < 1:
        raise ValueError("Positive update and trajectory counts required")
    folder = project / "r3" / ("qr-support-fit" if persist else "qr-support-verification")
    if (folder / "result.json").is_file():
        prior = read(folder / "result.json")
        complete_batches = all(
            sum(x["known_support"] for x in row["tasks"]) == batch for row in prior["training"]
        )
        if (
            prior["updates"] != updates
            or not complete_batches
            or prior["checkpoint_saved"] != persist
            or (persist and not (folder / "policy.pt").is_file())
        ):
            raise ValueError("Existing support-adapter fit has a different training contract")
        return
    torch.manual_seed(11)
    tokenizer = AutoTokenizer.from_pretrained(
        project / "models/gte-multilingual-reranker-base", local_files_only=True
    )
    model = SupportQ(project / "models/gte-multilingual-base", tokenizer).to(device).eval()
    target = copy.deepcopy(model).requires_grad_(False)
    optimizer = torch.optim.AdamW(
        model.parameters(), lr=1e-5, betas=(0.9, 0.98), eps=1e-6, weight_decay=0.01
    )
    rng = torch.Generator().manual_seed(11)
    hybrid = hybrid_index(project, ds)
    streams = {s: native_queue(db, "train", s, 11 + i) for i, s in enumerate(SOURCES)}
    history = []
    visited = 0
    for step in range(updates):
        trajectories = []
        examples = []
        while len(trajectories) < batch:
            source = SOURCES[visited % len(SOURCES)]
            visited += 1
            tid, group = next(streams[source])
            task = db.execute(
                "SELECT * FROM experiment_tasks WHERE id=? AND experiment_role='train'", (tid,)
            ).fetchone()
            root = HostRoot.cached_train(project / "r3/training-retrieval", ds, db, task, hybrid)
            annotation = task_evidence(db, task, root.pool)
            rows, trace = episode(root, model, target, annotation, rng)
            examples.append(
                dict(task=tid, group=group, source=source, known_support=bool(rows), trace=trace)
            )
            if rows:
                trajectories.append(rows)
        n = sum(map(len, trajectories))
        optimizer.zero_grad()
        loss_value = 0.0
        for trajectory in trajectories:
            vs = torch.stack([v for _, _, _, v in trajectory])
            returns = support_returns(
                vs.new_tensor([r for _, _, r, _ in trajectory]),
                torch.cat([vs[1:], vs.new_zeros(1)]),
            )
            for i, (view, idx, _, _) in enumerate(trajectory):
                halves = model(view, selected=idx)
                loss = ((2 * halves - returns[i]) ** 2).mean() / n
                loss.backward()
                loss_value += loss.detach().item()
        norm = torch.nn.utils.clip_grad_norm_(model.parameters(), 2, error_if_nonfinite=True)
        optimizer.step()
        with torch.no_grad():
            for q, p in zip(target.parameters(), model.parameters(), strict=True):
                q.lerp_(p, 0.02)
        history.append(
            dict(
                update=step + 1,
                transitions=n,
                loss=loss_value,
                grad_norm=norm.item(),
                tasks=examples,
            )
        )
    if persist:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "policy.pt"
        if path.exists():
            raise FileExistsError(path)
        temp = path.with_suffix(".part")
        torch.save(model.state_dict(), temp)
        temp.replace(path)
    upstream = next(
        (project / "ref/official-musique-tune300-seed42-replay-20261126").rglob(
            "reference-result.json"
        )
    )
    reference = read(upstream)
    previous = read(sorted((project / "qr-11/updates").glob("*.json"))[-1])
    publish(
        folder / "result.json",
        dict(
            name="Q-RAG-support adapted",
            updates=updates,
            transitions=sum(h["transitions"] for h in history),
            native_reader_requests=0,
            training=history,
            checkpoint_saved=persist,
            sha_validation=False,
            support="first complete mapped TRAIN evidence set, redundancy-adjusted",
            input="two trainable GTE towers, retained R3 text and public numeric bindings",
            upstream=dict(
                path=str(upstream),
                updates=reference["optimizer_updates"],
                transitions=reference["critic_transitions"],
                reward="MuSiQue support completion",
                encoding="PQN-E5 state/action towers and positioned passage actions",
            ),
            previous_milai=dict(
                updates=previous["updates"],
                transitions=previous["cumulative_quality_transitions"],
                feedback_calls=previous["feedback_calls"],
                reward="terminal native quality and future cost",
                encoding="two GTE towers, public preview and operation features",
            ),
        ),
    )
