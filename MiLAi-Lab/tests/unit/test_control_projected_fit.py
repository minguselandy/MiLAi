"""Real PyTorch checks for the measured-panel fitting adapter.

Run inside the complete MiLAi-Lab training environment. These tests use the real
MemoryTokenPolicy and backward pass with a frozen deterministic encoder; they
test the optimizer and resume contract, not natural-task quality or a Reader.
"""

from __future__ import annotations

import copy
from dataclasses import asdict

import pytest
import torch

from milai_lab.methods.control_numeric import ACTION_WIDTH, STATE_WIDTH
from milai_lab.methods.memory_token_policy import MemoryTokenPolicy, Observation, Slot
from milai_lab.runners import control_projected_fit as fitting


EXPECTED = dict(reference_policy_id="s0-test", continuation_policy_id="s0-test",
                environment="fixture-public-host", reader_window_id="fixture-window-1")


class FrozenEncoder:
    identity = ("deterministic-test-encoder", 8)
    device = torch.device("cpu")

    def encode(self, task, view):
        return torch.eye(8)[:3].clone()


def fixture_rows():
    torch.manual_seed(17)
    model = MemoryTokenPolicy(encoder_width=8, width=12, layers=1, heads=3, ffn=24).eval()
    view = Observation(
        query=[1],
        slots=[Slot("state", [1], "v1", state=True),
               Slot("m0", [2], "v1", candidate=True),
               Slot("m1", [3], "v1", candidate=True)],
        bindings=[{"id": "read0", "kind": "READ", "parameters": {"index": 0}},
                  {"id": "read1", "kind": "READ", "parameters": {"index": 1}},
                  {"id": "handoff", "kind": "HANDOFF", "parameters": {}}],
        owners=[1, 2, 0], terminals=[[], [], []], selected=[[], [], []], levels=[1, 1, 0],
        state_features=[0.0] * STATE_WIDTH,
        action_features=[[0.0] * ACTION_WIDTH for _ in range(3)], anchor=2,
    )
    encoder = FrozenEncoder()
    with torch.no_grad():
        logp = model(view, encoder.encode(0, view)).log_softmax(0).tolist()
    rows = [dict(root_id=f"r{i}", source="qasper", group=f"g{i}", role="train", task=i,
                 view=asdict(view), logp=logp, legal_mask=[True, True, True], **EXPECTED,
                 outcomes={0: {"missingness": "complete", "utility": 1.0},
                           2: {"missingness": "complete", "utility": 0.0}})
            for i in range(6)]
    return model, encoder, rows[:4], rows[4:]


def fit_options():
    return dict(expected=EXPECTED, epochs=8, batch_size=4, lr=0.003,
                max_updates=8, patience=8, min_epochs=3, fit_tolerance=1e-8)


def test_real_backward_moves_towards_measured_target_without_changing_reference():
    reference, encoder, train, selection = fixture_rows()
    before = {key: value.clone() for key, value in reference.state_dict().items()}
    model, report = fitting.fit_projected(reference, encoder, train, selection, 23, **fit_options())
    assert report["accepted_optimizer_steps"] > 0
    assert report["selected_checkpoint_update"] > 0
    assert report["selected"]["selection"]["target_kl"] < report["initial"]["selection"]["target_kl"]
    assert report["selected"]["train"]["reference_kl"] <= 0.02 + 1e-8
    assert report["selected"]["selection"]["reference_kl"] <= 0.02 + 1e-8
    assert report["scientific_effect"] == "NOT_EVALUATED"
    fit_roots = {row["root_id"] for row in train}
    fit_groups = {(row["source"], row["group"]) for row in train}
    for step in report["step_history"]:
        assert isinstance(step["accepted"], bool)
        assert set(step["root_ids"]) <= fit_roots
        assert {(group["source"], group["native_group"]) for group in step["native_groups"]} <= fit_groups
        if step["accepted"]:
            assert step["gradient_norm"] > 0
            assert step["parameter_delta_l2"] > 0
            assert step["optimizer_step"] == step["accepted_updates"]
        else:
            assert step["parameter_delta_l2"] == 0
    assert report["selected_training_path"]["accepted_optimizer_steps"] == report["selected_checkpoint_update"]
    assert all(torch.equal(before[key], value) for key, value in reference.state_dict().items())
    view = fitting.load_view(train[0]["view"])
    features = encoder.encode(0, view)
    assert model(view, features).softmax(0)[0] > reference(view, features).softmax(0)[0]


def test_rejects_shared_native_groups():
    reference, encoder, train, selection = fixture_rows()
    selection[0]["group"] = train[0]["group"]
    with pytest.raises(ValueError, match="native group"):
        fitting.fit_projected(reference, encoder, train, selection, 23, **fit_options())


def test_rejects_stale_reference_probabilities_and_unresolved_outcomes():
    reference, encoder, train, selection = fixture_rows()
    stale = copy.deepcopy(train)
    stale[0]["logp"][0] += 0.1
    with pytest.raises(ValueError, match="frozen reference"):
        fitting.fit_projected(reference, encoder, stale, selection, 23, **fit_options())
    broken = copy.deepcopy(train)
    broken[0]["outcomes"][0] = {"missingness": "unresolved", "utility": None}
    with pytest.raises(ValueError, match="Unresolved"):
        fitting.fit_projected(reference, encoder, broken, selection, 23, **fit_options())


def test_equal_outcomes_report_no_policy_signal_without_fabricated_steps():
    reference, encoder, train, selection = fixture_rows()
    for row in train + selection:
        row["outcomes"][0]["utility"] = 0.0
    _, report = fitting.fit_projected(reference, encoder, train, selection, 23, **fit_options())
    assert report["status"] == "NO_POLICY_SIGNAL"
    assert report["accepted_optimizer_steps"] == 0
    assert report["selected_checkpoint_update"] == 0


def test_closed_checkpoint_is_reused_and_config_change_is_rejected(tmp_path):
    reference, encoder, train, selection = fixture_rows()
    path = tmp_path / "fit.pt"
    first, report1 = fitting.fit_projected(reference, encoder, train, selection, 23,
                                          checkpoint_path=path, **fit_options())
    second, report2 = fitting.fit_projected(reference, encoder, train, selection, 23,
                                           checkpoint_path=path, **fit_options())
    assert report1 == report2
    assert all(torch.equal(value, second.state_dict()[key]) for key, value in first.state_dict().items())
    altered = {**fit_options(), "epochs": 9}
    with pytest.raises(ValueError, match="Resume data"):
        fitting.fit_projected(reference, encoder, train, selection, 23,
                              checkpoint_path=path, **altered)


def test_interrupted_epoch_checkpoint_resumes_same_parameter_path(tmp_path, monkeypatch):
    reference, encoder, train, selection = fixture_rows()
    expected_model, expected_report = fitting.fit_projected(
        reference, encoder, train, selection, 23, **fit_options()
    )
    write = fitting._write_checkpoint
    path = tmp_path / "interrupted.pt"

    def interrupt_after_commit(destination, payload):
        write(destination, payload)
        if not payload["closed"]:
            raise RuntimeError("simulated process interruption after atomic epoch")

    monkeypatch.setattr(fitting, "_write_checkpoint", interrupt_after_commit)
    with pytest.raises(RuntimeError, match="simulated"):
        fitting.fit_projected(reference, encoder, train, selection, 23,
                              checkpoint_path=path, **fit_options())
    monkeypatch.setattr(fitting, "_write_checkpoint", write)
    actual_model, actual_report = fitting.fit_projected(
        reference, encoder, train, selection, 23, checkpoint_path=path, **fit_options()
    )
    assert expected_report == actual_report
    assert all(torch.equal(value, actual_model.state_dict()[key])
               for key, value in expected_model.state_dict().items())
