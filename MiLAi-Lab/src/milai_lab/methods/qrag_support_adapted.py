"""Q-RAG-support adapted to legal memory previews, tier changes and Host delivery."""

from __future__ import annotations

import torch
from torch import nn
from torch.nn import functional as F

from milai_lab.methods.control_numeric import ACTION_WIDTH, STATE_WIDTH
from milai_lab.methods.qrag_dual_control import Tower


class SupportQ(nn.Module):
    """Two trainable context/action encoders over the same retained public tokens as MTPI."""

    def __init__(self, backbone, tokenizer):
        super().__init__()
        self.tokenizer = tokenizer
        self.state_tower = Tower(backbone)
        self.action_tower = Tower(backbone)
        self.state_numeric = nn.Linear(STATE_WIDTH, 384, bias=False)
        self.grain = nn.Embedding(3, 384)
        self.action_numeric = nn.Linear(ACTION_WIDTH, 384, bias=False)

    def _encode(self, tower, seqs):
        batch = self.tokenizer.pad({"input_ids": seqs}, return_tensors="pt")
        return tower(batch.to(next(tower.parameters()).device))

    def forward(self, view, selected=None):
        # Preserve actual delivery order. Candidate order follows public candidate identity.
        delivered = sorted((s for s in view.slots if s.delivered), key=lambda s: s.delivered)
        other = [s for s in view.slots if not s.delivered]
        state_seq = self.tokenizer.build_inputs_with_special_tokens(
            view.query, [t for s in [*delivered, *other] for t in s.text]
        )
        indices = range(len(view.bindings)) if selected is None else [selected]
        action_seqs = []
        for i in indices:
            text = view.slots[view.owners[i]].text if view.levels[i] else []
            choice = [t for j in view.selected[i] for t in view.slots[j].text]
            action_seqs.append(
                self.tokenizer.build_inputs_with_special_tokens(text, view.terminals[i] + choice)
            )
        device = next(self.parameters()).device
        with torch.autocast(device.type, dtype=torch.bfloat16, enabled=device.type == "cuda"):
            state = self._encode(self.state_tower, [state_seq])
            action = self._encode(self.action_tower, action_seqs)
            state = state + self.state_numeric(state.new_tensor(view.state_features))
            action = action + self.grain(
                torch.tensor([view.levels[i] for i in indices], device=device)
            )
            action = action + self.action_numeric(
                action.new_tensor([view.action_features[i] for i in indices])
            )
        product = F.normalize(state.float(), dim=-1) * F.normalize(action.float(), dim=-1)
        return torch.stack([p.sum(-1) for p in product.chunk(2, dim=-1)], -1)


def support_returns(rewards, next_values, gamma=0.99, coefficient=0.6):
    """Finite complete episodes, discounted lambda return with zero terminal bootstrap."""
    if not len(rewards) or rewards.shape != next_values.shape:
        raise ValueError("Expected aligned values for a complete support trajectory")
    result = torch.empty_like(rewards)
    future = rewards[-1]
    result[-1] = future
    for i in reversed(range(len(rewards) - 1)):
        future = rewards[i] + gamma * ((1 - coefficient) * next_values[i] + coefficient * future)
        result[i] = future
    return result
