"""Full-parameter GTE interaction controller for legal READ/upgrade/HANDOFF menus."""

from __future__ import annotations

import json
import math
from collections import Counter
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import torch
from torch import Tensor, nn
from torch.nn import functional as F
from torch.utils.checkpoint import checkpoint
from transformers import AutoModelForSequenceClassification, AutoTokenizer

from milai_lab.methods.control_numeric import (
    ACTION_WIDTH,
    numeric_rows,
    preflight_tokens,
)
from milai_lab.methods.control_observation import control_input
from milai_lab.methods.control_state_text import control_sequences
from milai_lab.methods.memory_control import MemoryAction, MemoryControlState

_MATERIALIZED = ContextVar("pretrained_control_materialized", default=None)


@contextmanager
def native_weight_file(directory):
    native = directory / "control.pt"
    overrides = _MATERIALIZED.get() or {}
    if native.is_file() or not (directory / "control.xor.json").is_file():
        yield native
    elif directory.resolve() in overrides:
        yield overrides[directory.resolve()]
    else:
        from milai_lab.harness.weight_delta_archive import restore_weight

        metadata = directory / "control.xor.json"
        record = json.loads(metadata.read_text())
        workspace = Path(record.get("restore_workspace", directory.parent))
        workspace.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".restore-control-", dir=workspace) as scratch:
            yield restore_weight(metadata, Path(scratch) / "control.pt")


@contextmanager
def deployment_weights(directories):
    """Unpack each archived frozen model once for the full, rotating serving window."""
    with ExitStack() as files:
        overrides = {}
        for directory in dict.fromkeys(p.resolve() for p in directories):
            if (
                not (directory / "control.pt").is_file()
                and (directory / "control.xor.json").is_file()
            ):
                overrides[directory] = files.enter_context(native_weight_file(directory))
        token = _MATERIALIZED.set(overrides)
        try:
            yield {str(d): p.stat().st_size for d, p in overrides.items()}
        finally:
            _MATERIALIZED.reset(token)


def current_delivery_index(actions):
    anchors = [i for i, a in enumerate(actions) if a["kind"] == "HANDOFF" and not a["parameters"]]
    if len(anchors) != 1:
        raise ValueError("A state must offer exactly one current-delivery anchor")
    return anchors[0]


def quality_advantage(quality, anchor, semantics):
    if semantics == "absolute_anchor":
        return quality - quality[anchor]
    if semantics != "signed_advantage":
        raise ValueError("Expected R2 quality semantics")
    mask = torch.arange(len(quality), device=quality.device)[:, None] != anchor
    return (2 * quality - 1) * mask


class PretrainedControl(nn.Module):
    def __init__(
        self,
        backbone: Path,
        *,
        device: str = "cpu",
        limit: int = 2048,
        cost_scale: float = 2048.0,
        object_batch: int = 8,
        history: bool = True,
        quality_semantics: str = "absolute_r1",
        anchor_rule: str | None = None,
        no_set: bool = False,
    ):
        super().__init__()
        if not (math.isfinite(cost_scale) and cost_scale > 0 and object_batch > 0):
            raise ValueError("Expected a positive cost scale and object microbatch")
        self.backbone = Path(backbone).resolve()
        self.cost_scale = cost_scale
        self.limit = limit
        self.object_batch = object_batch
        self.encoder_batch_tokens = 2 * limit
        self.history = history
        if quality_semantics not in {"absolute_r1", "absolute_anchor", "signed_advantage"}:
            raise ValueError("Unknown quality semantics")
        if (quality_semantics == "absolute_r1") != (anchor_rule is None):
            raise ValueError("Quality semantics and anchor specification disagree")
        if anchor_rule not in {None, "current_delivery"}:
            raise ValueError("Unknown anchor")
        self.quality_semantics, self.anchor_rule, self.no_set = (
            quality_semantics,
            anchor_rule,
            no_set,
        )
        self.tokenizer = AutoTokenizer.from_pretrained(str(self.backbone), local_files_only=True)
        self.reranker = AutoModelForSequenceClassification.from_pretrained(
            str(self.backbone),
            trust_remote_code=True,
            local_files_only=True,
            torch_dtype=torch.float32,
        )
        width = self.reranker.config.hidden_size
        self.heads = nn.ModuleList(
            nn.Sequential(
                nn.Linear(width + 1 + 3 + ACTION_WIDTH, 128), nn.GELU(), nn.Linear(128, 2)
            )
            for _ in range(4)
        )
        self.counters: Counter[str] = Counter()
        self.counters.update(input_tokens=0, padded_tokens=0, forwards=0, forward_gpu_ms=0.0,
                             scored_read_objects=0)
        self.to(device)

    @property
    def device(self):
        return next(self.parameters()).device

    def _encode(self, ids, mask):
        pooled = self.reranker.base_model(input_ids=ids, attention_mask=mask).pooler_output
        relevance = self.reranker.classifier(self.reranker.dropout(pooled))
        return torch.cat([pooled, relevance], -1)

    def initialize_r2(self, arm, *, no_set=False):
        if self.quality_semantics != "absolute_r1" or arm not in {"abs_s", "adv_s", "adv_x"}:
            raise ValueError("R2 initialization requires a fresh absolute parent")
        with torch.no_grad():
            for head in self.heads:
                head[-1].weight[0].zero_()
                head[-1].bias[0].zero_()
        self.quality_semantics = "absolute_anchor" if arm == "abs_s" else "signed_advantage"
        self.anchor_rule = "current_delivery"
        self.no_set = no_set

    def score(self, online, *, diagnostic_evidence=None) -> tuple[Tensor, Tensor]:
        sequences, owners, levels = control_sequences(
            self.tokenizer, online, self.limit, history=self.history,
            diagnostic_evidence=diagnostic_evidence, no_set=self.no_set,
        )
        _, features = numeric_rows(online)
        logits, future = self.score_encoded(sequences, owners, levels, features)
        return logits.sigmoid(), future

    def score_encoded(self, sequences, owners, levels, features):
        """Score arbitrary roots using their global action-to-object map and cached token IDs."""
        self.counters["input_tokens"] += sum(map(len, sequences))
        chunks = []
        start = end = None
        if not self.training and self.device.type == "cuda":
            start, end = torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True)
            start.record(torch.cuda.current_stream(self.device))
        with torch.autocast(
            self.device.type, enabled=self.device.type == "cuda", dtype=torch.bfloat16
        ):
            i = 0
            while i < len(sequences):
                end_index = i + 1
                longest = len(sequences[i])
                while end_index < min(len(sequences), i + self.object_batch):
                    next_longest = max(longest, len(sequences[end_index]))
                    if next_longest * (end_index - i + 1) > self.encoder_batch_tokens:
                        break
                    end_index += 1
                    longest = next_longest
                batch = self.tokenizer.pad(
                    {"input_ids": sequences[i:end_index]}, return_tensors="pt"
                ).to(self.device)
                i = end_index
                ids, mask = batch["input_ids"], batch["attention_mask"]
                self.counters["padded_tokens"] += ids.numel()
                self.counters["forwards"] += 1
                chunks.append(
                    checkpoint(self._encode, ids, mask, use_reentrant=False)
                    if self.training
                    else self._encode(ids, mask)
                )
            vectors = torch.cat(chunks)[owners]
            level = F.one_hot(torch.tensor(levels, device=self.device), 3)
            head_inputs = torch.cat(
                [vectors, level.to(vectors), vectors.new_tensor(features)], dim=-1
            )
            raw = torch.stack([head(head_inputs) for head in self.heads], dim=1).float()
            result = raw[:, :, 0], F.softplus(raw[:, :, 1])
        if start is not None:
            end.record(torch.cuda.current_stream(self.device))
            end.synchronize()
            self.counters["forward_gpu_ms"] += start.elapsed_time(end)
        return result

    def net_values(self, online: dict[str, Any], utility_lambda: float) -> Tensor:
        quality, future = self.score(online)
        return self.net_from_scores(online, quality, future, utility_lambda)

    def net_from_scores(
        self, online, quality: Tensor, future: Tensor, utility_lambda: float
    ) -> Tensor:
        if self.quality_semantics != "absolute_r1":
            anchor = current_delivery_index(online["actions"])
            quality = quality_advantage(quality, anchor, self.quality_semantics)
        if not utility_lambda:
            return quality
        _, features = numeric_rows(online)
        immediate = [
            preflight_tokens(action, row) / self.cost_scale
            for row, action in zip(features, online["actions"], strict=True)
        ]
        cost = future + future.new_tensor(immediate)[:, None]
        if self.quality_semantics != "absolute_r1":
            cost = cost - cost[anchor]
        return quality - utility_lambda * cost

    def save(self, directory: Path, *, completion=None):
        directory.parent.mkdir(parents=True, exist_ok=True)
        if directory.exists():
            raise FileExistsError(directory)
        with TemporaryDirectory(prefix=".checkpoint-", dir=directory.parent) as stage:
            pending = Path(stage) / "checkpoint"
            pending.mkdir()
            torch.save(self.state_dict(), pending / "control.pt")
            (pending / "controller.json").write_text(
                json.dumps(
                    {
                        "backbone": str(self.backbone),
                        "limit": self.limit,
                        "cost_scale": self.cost_scale,
                        "object_batch": self.object_batch,
                        "history": self.history,
                        **(
                            {
                                "quality_semantics": self.quality_semantics,
                                "anchor_rule": self.anchor_rule,
                                "no_set": self.no_set,
                            }
                            if self.quality_semantics != "absolute_r1" or self.no_set
                            else {}
                        ),
                    }
                )
            )
            if completion is not None:
                (pending / "fit_completion.json").write_text(
                    json.dumps(completion, allow_nan=False)
                )
            pending.rename(directory)

    @classmethod
    def load(cls, directory: Path, *, device: str, fresh_value_heads: bool = False):
        config = json.loads((directory / "controller.json").read_text())
        config.setdefault("history", False)
        model = cls(**config, device=device)
        # Preserve the constructor initialization without consuming any further training RNG.
        initial_heads = (
            {k: v.detach().clone() for k, v in model.heads.state_dict().items()}
            if fresh_value_heads else None
        )
        with native_weight_file(directory) as weight:
            model.load_state_dict(torch.load(weight,map_location="cpu",weights_only=True,mmap=True))
        if initial_heads is not None:
            model.heads.load_state_dict(initial_heads)
        return model.eval()


class PretrainedPolicy:
    def __init__(self, model: PretrainedControl, utility_lambda: float):
        if not math.isfinite(utility_lambda) or utility_lambda < 0:
            raise ValueError("Expected a finite nonnegative cost penalty")
        self.model, self.utility_lambda = model, utility_lambda

    @torch.inference_mode()
    def choose(self, state: MemoryControlState, actions: list[MemoryAction]) -> str:
        self.model.counters["scored_read_objects"] += len({
            a.parameters["index"] for a in actions if a.kind == "READ"
        })
        values = self.model.net_values(control_input(state, actions), self.utility_lambda)
        return actions[values.mean(dim=1).argmax().item()].id


class NativeRelevancePolicy:
    """Frozen original GTE relevance logits on a task and the legal candidate preview."""

    def __init__(self, model: PretrainedControl):
        self.model = model

    @torch.inference_mode()
    def choose(self, state: MemoryControlState, actions: list[MemoryAction]) -> str:
        from milai_lab.methods.control_state_text import candidate_preview

        online = control_input(state, actions)
        obs = online["observation"]
        by_index = {x["item_index"]: x for x in obs["pending_candidates"]}
        nav = obs.get("navigation_upgrades") or {}
        seen = {}
        for action in actions:
            if action.kind == "READ":
                index = action.parameters["index"]
                seen.setdefault(
                    index,
                    (
                        action.id,
                        candidate_preview(
                            by_index.get(index, {}), nav.get(index, nav.get(str(index), {}))
                        ),
                    ),
                )
        if not seen:
            return next(a.id for a in actions if a.kind == "HANDOFF")
        options = list(seen.values())
        self.model.counters["scored_read_objects"] += len(options)
        question = obs["task"]["request"]
        logits = []
        with torch.autocast(
            self.model.device.type, enabled=self.model.device.type == "cuda", dtype=torch.bfloat16
        ):
            for i in range(0, len(options), self.model.object_batch):
                docs = [doc for _, doc in options[i : i + self.model.object_batch]]
                batch = self.model.tokenizer(
                    [question] * len(docs),
                    docs,
                    truncation=True,
                    max_length=self.model.limit,
                    padding=True,
                    return_tensors="pt",
                ).to(self.model.device)
                if self.model.device.type == "cuda":
                    start, end = (
                        torch.cuda.Event(enable_timing=True),
                        torch.cuda.Event(enable_timing=True),
                    )
                    start.record(torch.cuda.current_stream(self.model.device))
                values = self.model.reranker(**batch).logits[:, 0]
                if self.model.device.type == "cuda":
                    end.record(torch.cuda.current_stream(self.model.device))
                    end.synchronize()
                    self.model.counters["forward_gpu_ms"] += start.elapsed_time(end)
                logits.extend(values.tolist())
                self.model.counters["input_tokens"] += batch.attention_mask.sum().item()
                self.model.counters["padded_tokens"] += batch.input_ids.numel()
                self.model.counters["forwards"] += 1
        return options[max(range(len(options)), key=logits.__getitem__)][0]
