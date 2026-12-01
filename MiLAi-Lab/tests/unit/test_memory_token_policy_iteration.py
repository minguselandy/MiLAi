import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("transformers")

from milai_lab.methods.policy_iteration_objective import (  # noqa: E402
    anchored_loss,
    non_anchor_proposal,
)
from milai_lab.runners.control_r3_audit import objective_checks  # noqa: E402


def test_full_menu_expectation_and_gradients():
    assert len(objective_checks()) == 6


def test_forced_terminal_and_repeated_draws():
    scores = torch.tensor([0.2], requires_grad=True)
    assert non_anchor_proposal(scores, 0).tolist() == [0.0]
    anchored_loss(scores, [0], [0], [], {0: 1}, 0).backward()
    assert scores.grad.item() == 0.0
    logits = torch.tensor([0.1, 0.3, 0.7], dtype=torch.float64, requires_grad=True)
    lp = logits.log_softmax(0).detach()
    mu = non_anchor_proposal(lp, 1)
    assert mu[1] == 0 and mu[0] >= 0.25 and mu[2] >= 0.25
    utilities = {1: 0.5, 0: 0.2}
    a = anchored_loss(logits, lp, mu, [0, 0], utilities, 1)
    b = anchored_loss(logits + 8, lp, mu, [0], utilities, 1)
    torch.testing.assert_close(a, b)
    with pytest.raises(KeyError):
        anchored_loss(logits, lp, mu, [2], utilities, 1)


def test_support_adapter_discounts_and_absorbs_terminal():
    from milai_lab.methods.qrag_support_adapted import support_returns

    rewards = torch.tensor([0.0, 0.0, 1.0])
    next_values = torch.tensor([0.4, 0.7, 9.0])
    torch.testing.assert_close(
        support_returns(rewards, next_values, gamma=0.5, coefficient=1),
        torch.tensor([0.25, 0.5, 1.0]),
    )
    torch.testing.assert_close(
        support_returns(rewards, next_values, gamma=0.5, coefficient=0),
        torch.tensor([0.2, 0.35, 1.0]),
    )
