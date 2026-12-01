"""STOP-anchored utility improvement with the full legal-action softmax."""

from __future__ import annotations

import torch


def non_anchor_proposal(logp, anchor):
    keep = torch.arange(len(logp), device=logp.device) != anchor
    mu = torch.zeros_like(logp, dtype=torch.float64)
    if keep.any():
        conditional = logp[keep].detach().double().softmax(0)
        if not torch.isfinite(conditional).all():
            conditional = torch.full_like(conditional, 1 / len(conditional))
        mu[keep] = 0.5 / len(conditional) + 0.5 * conditional
    return mu


def anchored_loss(logits, reference_logp, proposal, draws, utilities, anchor, tau=0.05):
    logp = logits.log_softmax(0)
    if len(logp) == 1 and not len(draws):
        return logp.sum() * 0
    idx = torch.as_tensor(draws, dtype=torch.long, device=logits.device)
    if not len(idx) or (idx == anchor).any():
        raise ValueError("Expected at least one sampled non-anchor action")
    ref = torch.as_tensor(reference_logp, dtype=logits.dtype, device=logits.device).detach()
    mu = torch.as_tensor(proposal, dtype=logits.dtype, device=logits.device).detach()
    delta = torch.as_tensor(
        [utilities[int(i)] - utilities[anchor] for i in draws],
        dtype=logits.dtype,
        device=logits.device,
    ).detach()
    kl = (logp.exp() * (logp - ref)).sum()
    return -(logp[idx].exp() / mu[idx] * delta).mean() + tau * kl
