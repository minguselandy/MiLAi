"""Memory tokens built exclusively from the public Host observation."""

from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import torch
from torch import nn
from transformers import AutoModelForSequenceClassification, AutoTokenizer

from milai_lab.methods.control_numeric import ACTION_WIDTH, STATE_WIDTH, numeric_rows
from milai_lab.methods.control_state_text import compact, control_sequences, evidence_text
from milai_lab.methods.pretrained_control import current_delivery_index

TEXTVIEW = "r2-retained-fields/global-2048/cls-v1"


@dataclass
class Slot:
    name: str
    text: list[int]
    version: str
    # Public indicators and real Reader order, independent of tensor slot order.
    candidate: bool = False
    acquired: bool = False
    delivered: int = 0
    state: bool = False

    def roles(self):
        return [self.candidate, self.acquired, bool(self.delivered), self.delivered / 6, self.state]


@dataclass
class Observation:
    query: list[int]
    slots: list[Slot]
    bindings: list[dict]
    owners: list[int]
    terminals: list[list[int]]
    selected: list[list[int]]
    levels: list[int]
    state_features: list[float]
    action_features: list[list[float]]
    anchor: int

    def prior(self):
        variants = Counter(
            (i, level) for i, level in zip(self.owners, self.levels, strict=True) if level
        )
        levels = Counter(i for i, _ in variants)
        stops = self.levels.count(0)
        read_mass = 0.5 if variants else 0
        return [
            read_mass / (len(levels) * levels[i] * variants[i, level])
            if level
            else (1 - read_mass) / stops
            for i, level in zip(self.owners, self.levels, strict=True)
        ]


def evidence_slots(tokenizer, name, items, allowed):
    """Use offsets of the exact serialized R2 field to partition its surviving token prefix."""
    if not items:
        return []
    parts = [evidence_text([item]) for item in items]
    prefix = name + "\n"
    text = prefix + "\n".join(parts)
    encoded = tokenizer(
        text,
        add_special_tokens=False,
        return_offsets_mapping=True,
        truncation=True,
        max_length=2048,
    )
    if encoded.input_ids[: len(allowed)] != allowed:
        raise ValueError("R2 retained evidence differs from its serialized field")
    start = len(prefix)
    result = []
    for item, part in zip(items, parts, strict=True):
        end = start + len(part)
        ids = [
            tok
            for tok, (a, b) in zip(allowed, encoded.offset_mapping[: len(allowed)], strict=True)
            if start < b and a < end
        ]
        result.append((str(item["label"]), ids))
        start = end + 1
    return result


def visible_observation(tokenizer, online, *, mask_acquired=False):
    actions = online["actions"]
    state, numeric = numeric_rows(online)
    anchor = current_delivery_index(actions)

    # Canonicalize only menu iteration, preserving Host indices, history and delivery order.
    def order(i):
        a = actions[i]
        return (
            a["kind"] != "READ",
            a["parameters"].get("index", -1),
            compact(a["parameters"]),
            a["id"],
        )

    indices = sorted(range(len(actions)), key=order)
    fields = []
    _, owners, levels = control_sequences(
        tokenizer, {**online, "actions": [actions[i] for i in indices]}, 2048, retained=fields
    )

    def shared(name):
        return min((f[name] for f in fields), key=len)

    query = shared("Task")
    obs = online["observation"]
    history = shared("Prior operations")
    if mask_acquired:
        # A Host result may carry text as well as operation metadata. Reuse R2's
        # length-preserving structural history for the semantic intervention.
        blinded = []
        control_sequences(
            tokenizer,
            {**online, "actions": [actions[i] for i in indices]},
            2048,
            no_set=True,
            retained=blinded,
        )
        history = min((f["Prior operations"] for f in blinded), key=len)
    slots = [Slot("state", history + shared("Budget"), TEXTVIEW, state=True)]
    evidence = {}
    for name, key in (("Delivered", "visible_evidence"), ("Acquired only", "observed_evidence")):
        items = obs.get(key, [])
        for order_idx, (label, ids) in enumerate(
            evidence_slots(tokenizer, name, items, shared(name)), 1
        ):
            # Repeated public material has one role-bearing slot. Conflicting versions
            # retain separate slots.
            public_item = items[order_idx - 1]
            revisions = {
                k: public_item[k]
                for k in ("revision", "version_view", "source_revision")
                if k in public_item
            }
            version = label if not revisions else compact([label, revisions])
            identity = label, version
            variants = evidence.setdefault(identity, [])
            matched = next(
                (j for j in variants if slots[j].text[: len(ids)] == ids[: len(slots[j].text)]),
                None,
            )
            if matched is None:
                matched = len(slots)
                variants.append(matched)
                slots.append(Slot(label, ids, version, acquired=True))
            slot = slots[matched]
            if len(ids) > len(slot.text):
                slot.text = ids
            if name == "Delivered":
                slot.delivered = order_idx
    if mask_acquired:
        for slot in slots[1:]:
            slot.text = [tokenizer.mask_token_id] * len(slot.text)
    by_index = {x["item_index"]: x for x in obs["pending_candidates"]}
    options = {}
    slot_owners, terminal_text, level_ids, selected = ([None] * len(actions) for _ in range(4))
    for i, obj, level in zip(indices, owners, levels, strict=True):
        params = actions[i]["parameters"]
        part = fields[obj]["Proposed object"]
        if level and obj not in options:
            index = params["index"]
            nav = by_index.get(index, {}).get("navigation", {})
            if not nav:
                upgrades = obs.get("navigation_upgrades", {})
                nav = upgrades.get(index, upgrades.get(str(index), {}))
            versions = [
                (k, v.get("source_ref"), v.get("source_revision"))
                for k, v in sorted(nav.items())
                if isinstance(v, dict)
            ]
            options[obj] = len(slots)
            slots.append(Slot(f"candidate {index}", part, compact(versions), candidate=True))
        slot_owners[i] = options[obj] if level else 0
        terminal_text[i] = [] if level or not params else part
        if level and params.keys() - {"index", "expand_context"}:
            terminal_text[i] = tokenizer.encode(compact(params), add_special_tokens=False)
        level_ids[i] = level
        if "delivery_indices" in params:
            named = {s.name: j for j, s in enumerate(slots) if s.acquired}
            # A narrowed retrieved scope can be publicly bound even without its own
            # acquired text slot. Its full ordered selection remains in the HANDOFF pair.
            selected[i] = [named[f"e{k}"] for k in params["delivery_indices"] if f"e{k}" in named]
        else:
            selected[i] = []
    # Shared state tokens count once. Fairly trim already admitted previews to one state-wide quota.
    available = 2048 - tokenizer.num_special_tokens_to_add(pair=True) - len(query)
    available -= sum(len(t) for t in terminal_text)
    if available < 0:
        raise ValueError("Public HANDOFF parameters exceed the observation contract")
    lengths = [len(s.text) for s in slots]
    if sum(lengths) > available:
        low, high = 0, max(lengths)
        while low < high:
            mid = (low + high + 1) // 2
            if sum(min(n, mid) for n in lengths) <= available:
                low = mid
            else:
                high = mid - 1
        for slot in slots:
            slot.text = slot.text[:low]
    return Observation(
        query,
        slots,
        actions,
        slot_owners,
        terminal_text,
        selected,
        level_ids,
        state,
        numeric,
        anchor,
    )


class FrozenPairs:
    """Per-task complete forwards. The trainable head never owns the frozen module."""

    def __init__(self, directory: Path, device):
        self.directory = Path(directory).resolve()
        self.tokenizer = AutoTokenizer.from_pretrained(str(directory), local_files_only=True)
        self.encoder = (
            AutoModelForSequenceClassification.from_pretrained(
                str(directory),
                local_files_only=True,
                trust_remote_code=True,
            )
            .to(device)
            .eval()
            .requires_grad_(False)
        )
        self.device = torch.device(device)
        files = sorted(
            p for p in self.directory.iterdir() if p.suffix in {".json", ".py", ".safetensors"}
        )
        self.identity = (
            str(self.directory),
            tuple((p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in files),
            "tokenizer.build_inputs_with_special_tokens(query, passage)",
            TEXTVIEW,
            "last_hidden_state[:,0]",
        )
        self.task = None
        self.cache = {}
        self.counts = Counter()

    @torch.no_grad()
    def encode(self, task, view):
        if self.task != task:
            self.task = task
            self.cache.clear()
        entries = [(s.text, s.version) for s in view.slots] + [
            (t, compact(a["parameters"]))
            for t, a in zip(view.terminals, view.bindings, strict=True)
            if t
        ]
        keys = [(task, tuple(view.query), tuple(t), v, self.identity) for t, v in entries]
        missing = list(dict.fromkeys(k for k in keys if k not in self.cache))
        start = time.perf_counter()
        for i in range(0, len(missing), 8):
            batch_keys = missing[i : i + 8]
            seq = [
                self.tokenizer.build_inputs_with_special_tokens(list(k[1]), list(k[2]))
                for k in batch_keys
            ]
            batch = self.tokenizer.pad({"input_ids": seq}, return_tensors="pt").to(self.device)
            values = self.encoder.base_model(**batch).last_hidden_state[:, 0].float()
            self.cache.update(zip(batch_keys, values.unbind(), strict=True))
            self.counts["input_tokens"] += sum(map(len, seq))
            self.counts["padded_tokens"] += batch.input_ids.numel()
        if self.device.type == "cuda":
            torch.cuda.synchronize(self.device)
        self.counts["first_encodes"] += len(missing)
        self.counts["hits"] += len(keys) - len(missing)
        self.counts["pair_seconds"] += time.perf_counter() - start
        return torch.stack([self.cache[k] for k in keys])


class MemoryTokenPolicy(nn.Module):
    def __init__(self, encoder_width=768, width=384, layers=2, heads=6, ffn=1536):
        super().__init__()
        self.architecture = dict(
            encoder_width=encoder_width, width=width, layers=layers, heads=heads, ffn=ffn
        )
        self.project = nn.Linear(encoder_width, width)
        self.roles = nn.Linear(5, width, bias=False)
        self.budget = nn.Linear(STATE_WIDTH, width, bias=False)
        self.blocks = nn.ModuleList(
            nn.TransformerEncoderLayer(
                width, heads, ffn, dropout=0.0, activation="gelu", batch_first=True, norm_first=True
            )
            for _ in range(layers)
        )
        self.level = nn.Embedding(3, width)
        self.numeric = nn.Linear(ACTION_WIDTH, width, bias=False)
        self.readout = nn.Sequential(
            nn.LayerNorm(width), nn.Linear(width, width), nn.GELU(), nn.Linear(width, 1)
        )
        nn.init.zeros_(self.readout[-1].weight)
        nn.init.zeros_(self.readout[-1].bias)

    def forward(self, view, pairs):
        n = len(view.slots)
        x = self.project(pairs)
        roles = pairs.new_tensor([s.roles() for s in view.slots])
        h = x[:n] + self.roles(roles)
        h = torch.cat([h[:1] + self.budget(pairs.new_tensor(view.state_features)), h[1:]])
        for block in self.blocks:
            h = block(h.unsqueeze(0)).squeeze(0)
        features = h[view.owners] + h[0] + self.level(torch.tensor(view.levels, device=x.device))
        extra = []
        j = n
        for t, included in zip(view.terminals, view.selected, strict=True):
            val = x[j] if t else x.new_zeros(x.shape[-1])
            j += bool(t)
            if included:
                w = 1 / torch.arange(1, 1 + len(included), device=x.device, dtype=x.dtype)
                val = val + (w[:, None] * h[included]).sum(0) / w.sum()
            extra.append(val)
        features = (
            features + torch.stack(extra) + self.numeric(pairs.new_tensor(view.action_features))
        )
        return self.readout(features).squeeze(-1) + pairs.new_tensor(view.prior()).log()
