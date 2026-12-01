"""Rank public focus views using local phrases and a frozen multilingual embedding model."""

from __future__ import annotations

import gzip
import json
import re
import time
import unicodedata
from collections import Counter
from itertools import pairwise
from pathlib import Path

import numpy as np
import torch
from transformers import AutoModel, AutoTokenizer

from milai_lab.memory.retrieval import flat_bm25_rank


def phrase_index_text(text):
    content = unicodedata.normalize("NFKC", text).casefold()
    words = re.findall(r"[^\W_]+", content, flags=re.UNICODE)
    # Keep adjacent lexical units and compound numeric expressions as searchable units.
    phrases = [f"p_{a}_{b}" for a, b in pairwise(words)]
    numeric = ["n_" + s for s in re.findall(r"\b\d+(?:[.:/\u2212-]\d+)+\b", content)]
    return " ".join([*words, *phrases, *numeric])


def overlapping_views(left, right):
    common = sum(
        max(0, min(b, d) - max(a, c)) for obj, a, b in left for peer, c, d in right if obj == peer
    )
    shorter = min(sum(b - a for _, a, b in left), sum(d - c for _, c, d in right))
    return shorter > 0 and common >= 0.8 * shorter


def diverse_prefix(pool, order, limit):
    selected, deferred = [], []
    for fid in order:
        spans = pool.views[fid].ranges
        if any(overlapping_views(spans, pool.views[p].ranges) for p in selected):
            deferred.append(fid)
        else:
            selected.append(fid)
            if len(selected) == limit:
                break
    return (selected + deferred)[:limit]


def phrase_order(pool, query):
    units = [
        {"id": u["id"], "index_text": phrase_index_text(u["index_text"])} for u in pool.documents
    ]
    rank = flat_bm25_rank(units, phrase_index_text(query), len(units), tokenization="rawrag_space")
    return [u["id"] for u in rank]


class HybridFocusRetrieval:
    def __init__(self, backbone: Path, device="cpu"):
        self.backbone = Path(backbone)
        self.device = torch.device(device)
        self.tokenizer = AutoTokenizer.from_pretrained(str(self.backbone), local_files_only=True)
        self.encoder = (
            AutoModel.from_pretrained(
                str(self.backbone),
                local_files_only=True,
                trust_remote_code=True,
                torch_dtype=torch.float32,
            )
            .to(self.device)
            .eval()
        )
        self.vectors = {}
        self.counters = Counter()

    def model_identity(self):
        files = ("config.json", "model.safetensors", "tokenizer.json", "tokenizer_config.json")
        return dict(
            backbone=str(self.backbone.resolve()),
            architecture=type(self.encoder).__name__,
            max_tokens=512,
            readout="l2_normalized_cls",
            files={
                f: [(self.backbone / f).stat().st_size, (self.backbone / f).stat().st_mtime_ns]
                for f in files
            },
        )

    def load_public_index(self, directory, dataset_run):
        manifest = json.loads((directory / "manifest.json").read_text())
        if manifest["dataset_run"] != dataset_run or manifest["model"] != self.model_identity():
            raise ValueError("Public document embeddings belong to another dataset or encoder")
        with gzip.open(directory / "texts.json.gz", "rt") as stream:
            texts = json.load(stream)
        values = np.load(directory / "vectors.npy", mmap_mode="r", allow_pickle=False)
        if (
            values.shape != (len(texts), self.encoder.config.hidden_size)
            or values.dtype != np.float32
            or len(texts) != manifest["texts"]
            or len(set(texts)) != len(texts)
        ):
            raise ValueError("Malformed public focus embedding cache")
        self.vectors.update(zip(texts, values, strict=True))

    @torch.inference_mode()
    def encode(self, texts, *, cache):
        unique = list(dict.fromkeys(t for t in texts if not cache or t not in self.vectors))
        result = self.vectors if cache else {}
        if unique:
            sequences = self.tokenizer(
                unique, truncation=True, max_length=512, add_special_tokens=True, padding=False
            )["input_ids"]
            order = sorted(range(len(unique)), key=lambda j: len(sequences[j]))
            i = 0
            while i < len(order):
                end = i + 1
                while (
                    end < min(len(order), i + 16)
                    and (end - i + 1) * len(sequences[order[end]]) <= 4096
                ):
                    end += 1
                sel = order[i:end]
                batch = self.tokenizer.pad(
                    {"input_ids": [sequences[j] for j in sel]}, return_tensors="pt"
                ).to(self.device)
                hidden = self.encoder(
                    input_ids=batch["input_ids"], attention_mask=batch["attention_mask"]
                ).last_hidden_state[:, 0]
                vec = torch.nn.functional.normalize(hidden.float(), dim=-1).cpu().numpy()
                for j, v in zip(sel, vec, strict=True):
                    result[unique[j]] = v.copy()
                self.counters["forwards"] += 1
                self.counters["encoder_tokens"] += sum(len(sequences[j]) for j in sel)
                self.counters["padded_tokens"] += batch["input_ids"].numel()
                i = end
        self.counters["encoded_focus_texts" if cache else "encoded_queries"] += len(unique)
        return np.stack([result[t] for t in texts])

    def rank(self, pool, query, limit, *, lexical=None):
        if not pool.documents:
            return []
        lexical = phrase_order(pool, query) if lexical is None else lexical
        start = time.perf_counter()
        matrix = self.encode([u["index_text"] for u in pool.documents], cache=True)
        self.counters["document_encoding_seconds"] += time.perf_counter() - start
        start = time.perf_counter()
        vector = self.encode([query], cache=False)[0]
        dense_indices = np.argsort(-(matrix @ vector), kind="stable")
        ids = [u["id"] for u in pool.documents]
        dense = [ids[j] for j in dense_indices]
        # Stable ties follow lexical rank. All public pages compete before the shared top-k cutoff.
        scores = {fid: 1 / (60 + i) for i, fid in enumerate(lexical, 1)}
        for i, fid in enumerate(dense, 1):
            scores[fid] += 1 / (60 + i)
        ranked = diverse_prefix(pool, sorted(lexical, key=scores.__getitem__, reverse=True), limit)
        self.counters["query_and_fusion_seconds"] += time.perf_counter() - start
        return ranked
