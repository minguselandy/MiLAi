"""Regression coverage for masking, token quotas and per-root paired gradients."""

import pytest

from milai_lab.methods.control_state_text import control_sequences


def outcomes():
    return dict(
        split_role="train",
        continuation_mode="full_episode",
        online={"actions": [{"id": "read"}, {"id": "handoff"}, {"id": "unknown"}]},
        comparisons=[["read", "handoff"], ["read", "unknown"]],
        outcomes=[
            dict(
                first_action_id="read",
                quality_observed=True,
                reader_quality=0.8,
                future_cost_observed=True,
                future_cost=100,
            ),
            dict(
                first_action_id="handoff",
                quality_observed=True,
                reader_quality=0.3,
                future_cost_observed=False,
                future_cost=None,
            ),
            dict(
                first_action_id="unknown",
                quality_observed=False,
                reader_quality=None,
                future_cost_observed=False,
                future_cost=None,
            ),
        ],
    )


def test_measured_pairs_and_microbatch_gradient():
    torch = pytest.importorskip("torch")
    from milai_lab.methods.pretrained_objective import root_loss

    row = outcomes()
    q = torch.full((3, 4), 0.5, requires_grad=True)
    c = torch.ones_like(q, requires_grad=True)
    direct, _ = root_loss(row, q, c, [1] * 4, 100, pair_weight=0.0)
    paired, n = root_loss(row, q, c, [1] * 4, 100, pair_weight=0.2)
    assert direct.item() == pytest.approx((0.3**2 + 0.2**2) / 4)
    assert n == 1 and (paired - direct).item() == pytest.approx(0.2 * 0.5 * 0.5**2)
    monolithic = torch.autograd.grad((paired + 2 * direct) / 3, q, retain_graph=True)[0]
    (paired / 3).backward(retain_graph=True)
    (2 * direct / 3).backward()
    torch.testing.assert_close(q.grad, monolithic)
    assert not q.grad[2].any()


def test_loading_fresh_outcome_heads_changes_only_heads_and_preserves_rng(tmp_path):
    import json

    torch = pytest.importorskip("torch")
    pytest.importorskip("transformers")
    from milai_lab.methods.pretrained_control import PretrainedControl

    class Tiny(PretrainedControl):
        def __init__(self, *, device, history):
            torch.nn.Module.__init__(self)
            self.reranker = torch.nn.Linear(2, 3)
            self.heads = torch.nn.ModuleList([torch.nn.Linear(3, 2) for _ in range(4)])
            self.to(device)

    torch.manual_seed(47)
    parent = Tiny(device="cpu", history=True)
    (tmp_path / "controller.json").write_text(json.dumps({"history": True}))
    torch.save(parent.state_dict(), tmp_path / "control.pt")
    torch.manual_seed(11)
    expected = Tiny(device="cpu", history=True).heads.state_dict()
    torch.manual_seed(11)
    inherited = Tiny.load(tmp_path, device="cpu")
    next_state = torch.get_rng_state()
    torch.manual_seed(11)
    fresh = Tiny.load(tmp_path, device="cpu", fresh_value_heads=True)
    assert torch.equal(torch.get_rng_state(), next_state)
    assert all(torch.equal(inherited.state_dict()[k], v) for k, v in parent.state_dict().items())
    assert all(
        torch.equal(fresh.reranker.state_dict()[k], v)
        for k, v in parent.reranker.state_dict().items()
    )
    assert all(torch.equal(fresh.heads.state_dict()[k], v) for k, v in expected.items())
    assert any(not torch.equal(inherited.heads.state_dict()[k], v) for k, v in expected.items())


class Tokens:
    @staticmethod
    def encode(text, *, max_length, **kwargs):
        return text.split()[:max_length]

    @staticmethod
    def build_inputs_with_special_tokens(a, b):
        return ["<s>", *a, "</s>", *b, "</s>"]

    @staticmethod
    def num_special_tokens_to_add(*, pair):
        return 3


def test_legal_roles_quotas_and_shared_levels():
    online = dict(
        observation=dict(
            task="question",
            budget={},
            last_result={},
            action_history=["search"],
            visible_evidence=[{"label": "delivered", "evidence": ["public"]}],
            observed_evidence=[{"label": "acquired", "evidence": ["controller_only"]}],
            pending_candidates=[
                {"item_index": 0, "excerpt": "unique_candidate", "unread_body": "hidden_sentinel"}
            ],
        ),
        actions=[
            dict(id="r2", kind="READ", parameters={"index": 0}),
            dict(id="r3", kind="READ", parameters={"index": 0, "expand_context": True}),
            dict(id="stop", kind="HANDOFF", parameters={}),
        ],
    )
    ids, owners, levels = control_sequences(Tokens(), online, 128)
    assert owners == [0, 0, 1] and levels == [1, 2, 0]
    assert len(ids) == 2 and max(map(len, ids)) <= 128
    online["observation"]["last_result"]["body"] = "previous_body_copy"
    ablated, no_set_owners, no_set_levels = control_sequences(Tokens(), online, 128, no_set=True)
    assert (no_set_owners, no_set_levels) == (owners, levels)
    original_with_last, _, _ = control_sequences(Tokens(), online, 128)
    assert list(map(len, ablated)) == list(map(len, original_with_last))
    ablated_text = " ".join(ablated[0])
    assert all(
        word not in ablated_text
        for word in ("previous_body_copy", "controller_only", "public", "hidden_sentinel")
    )
    assert "search" in ablated_text and "unique_candidate" in ablated_text
    text = " ".join(ids[0])
    assert "unique_candidate" in text and "hidden_sentinel" not in text
    assert "Acquired only" in text
    assert "Delivered" in text and "public" in text and "controller_only" in text


def test_group_first_schedule_preserves_small_sources_until_late_updates():
    import random

    pytest.importorskip("torch")
    pytest.importorskip("transformers")
    from milai_lab.runners.pretrained_control_train import TrainingRoots

    data = TrainingRoots.__new__(TrainingRoots)
    sizes = {"musique_full": (128, 8), "qasper": (8, 8), "personamem_v2": (4, 8)}
    data.groups = {
        source: {g: [f"{source}/{g}/{j}" for j in range(per_group)] for g in range(groups)}
        for source, (groups, per_group) in sizes.items()
    }
    weights = {"musique_full": 0.5, "qasper": 0.35, "personamem_v2": 0.15}
    order = list(data.epoch(random.Random(11), weights, allocation_window=64))  # noqa: S311
    assert len(order) == 1120
    assert len({key for key, _, _ in order}) == len(order)
    for i in range(4):
        quarter = order[i * len(order) // 4 : (i + 1) * len(order) // 4]
        assert {source for _, source, _ in quarter} == set(weights)


def test_matched_objectives_share_masks_ties_and_scale():
    torch = pytest.importorskip("torch")
    from milai_lab.methods.control_numeric import (
        ACTION_FIELDS,
        NUMERIC_SCHEMA,
        STATE_WIDTH,
        masked,
        material_units,
    )
    from milai_lab.methods.pretrained_objective import root_loss

    row = outcomes()
    a, b, _ = row["outcomes"]
    a.update(immediate_cost=60, reader_quality=0.3)
    b.update(immediate_cost=0, future_cost_observed=True, future_cost=20)
    online = row["online"]
    for action, kind in zip(online["actions"], ["READ", "HANDOFF", "READ"], strict=True):
        action["kind"] = kind
    features = [None] * len(ACTION_FIELDS)
    features[ACTION_FIELDS.index("incremental_tokens")] = material_units(50)
    features[ACTION_FIELDS.index("cost_exact")] = 1.0
    online["control_numeric"] = dict(
        schema=NUMERIC_SCHEMA, state=[0.0] * STATE_WIDTH, actions=[masked(features)] * 3
    )
    quality = torch.tensor([[0.7] * 4, [0.5] * 4, [0.9] * 4], requires_grad=True)
    future = torch.tensor([[2.0] * 4, [0.1] * 4, [0.2] * 4], requires_grad=True)

    def loss(mode, penalty=0.05, weight=0.2):
        return root_loss(
            row,
            quality,
            future,
            [1] * 4,
            100.0,
            pair_weight=weight,
            objective=mode,
            kappa=0.4,
            utility_lambda=penalty,
        )

    direct, _ = loss("direct", weight=0.0)
    pq, _ = loss("paired")
    tie, count = loss("tie_uniform")
    assert count == 1
    torch.testing.assert_close(pq, direct)
    assert torch.autograd.grad(tie - direct, quality)[0][0].min() > 0
    torch.testing.assert_close(loss("net_uniform", penalty=0.0)[0], tie)
    net, _ = loss("net_uniform")
    # Predicted and measured immediate costs are independent inputs to the two axes.
    residual = 0.2 - 0.05 * ((2.0 - 0.1 + 0.5) - (100 + 60 - 20) / 100)
    assert (net - direct).item() == pytest.approx(0.2 * 0.4 * residual**2 / 2, abs=1e-7)
    b.update(future_cost=None, future_cost_observed=False)
    masked_net, n = loss("net_uniform")
    assert n == 0
    dq, _ = loss("direct", weight=0.0)
    torch.testing.assert_close(masked_net, dq)
    assert torch.autograd.grad(masked_net, quality)[0][1].abs().min() > 0
    assert torch.autograd.grad(dq, future)[0][1].abs().max() == 0


def test_stage_mass_native_group_and_partial_batch():
    from types import SimpleNamespace

    pytest.importorskip("torch")
    from milai_lab.runners.pretrained_control_train import stage_pair_mass

    def row(k):
        result = outcomes()
        a, b, _ = result["outcomes"]
        a.update(immediate_cost=10, reader_quality=0.3 if k == 0 else 0.8)
        b.update(immediate_cost=0, future_cost=20, future_cost_observed=k != 2)
        return result

    roots = SimpleNamespace(row=row, epoch=lambda *_: [(0, "s", "g"), (1, "s", "g"), (2, "s", "h")])
    values = stage_pair_mass(roots, {"s": 1.0}, 3, 1, 11, 2)
    assert values["unique_quality_pairs"] == 3 and values["unique_common_pairs"] == 2
    assert values["kappa"] == pytest.approx(0.5)
    assert values["weighted_old_mass"] == pytest.approx(3 / 8)
    roots.epoch = lambda *_: [(2, "s", "h")]
    assert stage_pair_mass(roots, {"s": 1.0}, 1, 1, 11, 2)["kappa"] is None
    roots.epoch = lambda *_: [(0, "s", "g")]
    assert stage_pair_mass(roots, {"s": 1.0}, 1, 1, 11, 2)["status"] == "zero_reference_mass"


def test_deployment_batch_option_preserves_the_checkpoint_default(monkeypatch):
    pytest.importorskip("torch")
    from types import SimpleNamespace

    from milai_lab.methods.pretrained_control import PretrainedControl
    from milai_lab.runners.memory_control_episode import make_policy

    def load_checkpoint(*args, **kwargs):
        return SimpleNamespace(limit=2048, encoder_batch_tokens=4096)

    monkeypatch.setattr(PretrainedControl, "load", load_checkpoint)
    arm = {"policy": "pretrained_checkpoint", "checkpoint": "existing", "utility_lambda": 0.0}
    _, original = make_policy(None, arm, "cpu")
    _, larger = make_policy(None, {**arm, "encoder_batch_tokens": 8192}, "cpu")
    assert original.encoder_batch_tokens == 4096 and larger.encoder_batch_tokens == 8192
    for invalid in (True, 2047, 4096.0):
        with pytest.raises(ValueError, match="full sequence"):
            make_policy(None, {**arm, "encoder_batch_tokens": invalid}, "cpu")
