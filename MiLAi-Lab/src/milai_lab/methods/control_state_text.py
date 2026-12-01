"""Token quotas for the public full-episode controller observation."""

from __future__ import annotations

import json
import re
from typing import Any


def compact(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def evidence_text(items: list[dict[str, Any]]) -> str:
    return "\n".join(
        compact({"label": item.get("label"), "evidence": item.get("evidence", [])})
        for item in items
    )


def candidate_preview(item: dict[str, Any], navigation: dict[str, Any]) -> str:
    parts = [str(item.get("excerpt", ""))]
    nav = item.get("navigation", navigation)
    for name, part in nav.items():
        if isinstance(part, dict) and "text" in part:
            parts.append(f"{name}: {part['text']}")
    return "\n".join(parts)


def control_sequences(
    tokenizer: Any,
    online: dict[str, Any],
    limit: int,
    *,
    history: bool = True,
    diagnostic_evidence: dict[str, Any] | None = None,
    trace: list | None = None,
    no_set: bool = False,
    retained: list | None = None,
):
    """Encode an object once for every offered level, and HANDOFF as its own object."""
    obs = online["observation"]
    actions = online["actions"]
    candidates = {x["item_index"]: x for x in obs["pending_candidates"]}
    upgrades = obs.get("navigation_upgrades") or {}
    indices, object_rows, levels, owner = {}, [], [], []
    previews = {}
    for action in actions:
        params = action["parameters"]
        if action["kind"] == "READ":
            index = params["index"]
            key = ("candidate", index)
            preview = candidate_preview(
                candidates.get(index, {}), upgrades.get(index, upgrades.get(str(index), {}))
            )
            previews[index] = preview
            level = int(bool(params.get("expand_context"))) + 1
        elif action["kind"] == "HANDOFF":
            key, preview, level = ("handoff", compact(params)), "HANDOFF " + compact(params), 0
        else:
            raise ValueError(f"Unsupported action after common initial search: {action['kind']}")
        if key not in indices:
            indices[key] = len(object_rows)
            object_rows.append(preview)
        owner.append(indices[key])
        levels.append(level)
    if limit < 128 or not actions:
        raise ValueError("Expected a nonempty legal menu and at least 128 tokens")
    # Every nonempty field has a reserved share; short fields donate unused capacity.
    special = tokenizer.num_special_tokens_to_add(pair=True)
    usable = limit - special
    fields = [
        ("Task", obs["task"], 18),
        (
            "Budget",
            {
                k: obs["budget"].get(k)
                for k in (
                    "remaining_control_steps",
                    "remaining_reader_material_tokens",
                    "reader_material_tokens",
                    "successful_reads",
                )
            },
            7,
        ),
        ("Acquired only", evidence_text(obs.get("observed_evidence") or []), 15),
        ("Delivered", evidence_text(obs["visible_evidence"]), 29),
        (
            "Prior operations",
            {"history": obs.get("action_history", []), "last": obs["last_result"]},
            6,
        )
        if history
        else ("Last operation", obs["last_result"], 6),
        ("Candidate menu", list(previews.values()), 7),
    ]

    original_fields = fields.copy() if no_set else fields
    if no_set:
        for idx, key in ((2, "observed_evidence"), (3, "visible_evidence")):
            name, _, quota = fields[idx]
            # Preserve the public number of opened items and the ordering of their slots.
            fields[idx] = (
                name,
                evidence_text(
                    [
                        {
                            "label": item["label"]
                            if re.fullmatch(r"e[0-9]+", str(item.get("label")))
                            else f"e{i}",
                            "evidence": [],
                        }
                        for i, item in enumerate(obs.get(key) or [])
                    ]
                ),
                quota,
            )
        # Copy structural Host results only. A future Host may return free text with the result.
        last = obs.get("last_result") or {}
        structural = {k: last[k] for k in ("ok", "index", "candidates") if k in last}
        for k, allowed in (("status", {"opened", "searched"}), ("visibility", {"visible"})):
            if last.get(k) in allowed:
                structural[k] = last[k]
        action = last.get("action") or {}
        if last.get("scope") == "captured visible pool, not a sufficiency judgment":
            structural["scope"] = last["scope"]
        if action:
            public_action = {key: action[key] for key in ("id", "kind") if key in action}
            target = action.get("target", "")
            if target == "original request" or re.fullmatch(
                r"candidate [0-9]+(?: context)?", target
            ):
                public_action["target"] = target
            public_action["parameters"] = {
                k: v
                for k, v in action.get("parameters", {}).items()
                if k in {"index", "limit", "expand_context"} and type(v) in (bool, int)
            }
            structural["action"] = public_action
        operation_history = obs.get("action_history", []) if history else []
        fields[4] = (
            fields[4][0],
            {"history": operation_history, "last": structural} if history else structural,
            6,
        )

    def encode(name, value):
        return tokenizer.encode(
            f"{name}\n{compact(value)}",
            add_special_tokens=False,
            truncation=True,
            max_length=usable,
        )

    shared = [encode(name, value) for name, value, _ in fields]
    if no_set:
        neutral = getattr(tokenizer, "mask_token_id", None)
        if neutral is None:
            neutral = tokenizer.encode(
                "MASK", add_special_tokens=False, truncation=True, max_length=1
            )[0]
        for index in (2, 3, 4):
            name, value, _ = original_fields[index]
            original_length = len(encode(name, value))
            public = shared[index][:original_length]
            shared[index] = public + [neutral] * (original_length - len(public))
    if diagnostic_evidence is not None:
        # Hold each evidence field's token quota fixed while exchanging the material of
        # two independently executed branches. The Host and the Reader still see the original.
        for index, key in ((2, "observed_evidence"), (3, "visible_evidence")):
            if not obs.get(key):
                continue
            if not diagnostic_evidence.get(key):
                raise ValueError("Swapped evidence roles require corresponding donor material")
            name = fields[index][0]
            header = encode(name, "")
            other = encode(name, evidence_text(diagnostic_evidence[key]))
            prefix = 0
            while prefix < min(len(header), len(other), len(shared[index])) and (
                header[prefix] == other[prefix] == shared[index][prefix]
            ):
                prefix += 1
            donor = other[prefix:]
            needed = len(shared[index]) - prefix
            if needed and not donor:
                raise ValueError("Diagnostic donor has no evidence tokens")
            if needed:
                shared[index] = (
                    shared[index][:prefix] + (donor * (1 + needed // len(donor)))[:needed]
                )
    sequences = []
    for object_index, preview in enumerate(object_rows):
        pieces = [*shared, encode("Proposed object", preview)]
        sizes = [
            min(len(ids), max(1, usable * pct // 100))
            for ids, pct in zip(pieces, [*(f[2] for f in fields), 18], strict=True)
        ]
        spare = usable - sum(sizes)
        for i in (6, 0, 3, 2, 4, 5, 1):
            extra = min(spare, len(pieces[i]) - sizes[i])
            sizes[i] += extra
            spare -= extra
        state_ids = [
            token for ids, size in zip(shared, sizes[:-1], strict=True) for token in ids[:size]
        ]
        if retained is not None:
            names = [*(f[0] for f in fields), "Proposed object"]
            retained.append({
                name: ids[:size] for name, ids, size in zip(names, pieces, sizes, strict=True)
            })
        if trace is not None:
            markers = tokenizer.build_inputs_with_special_tokens(
                [-1001] * len(state_ids), [-1002] * sizes[-1]
            )
            offset = markers.index(-1001)
            spans = {}
            public_fields = [(name, value) for name, value, _ in original_fields] + [
                ("Proposed object", preview)
            ]
            for k, ((name, value), size) in enumerate(zip(public_fields, sizes, strict=True)):
                if k == len(public_fields) - 1:
                    offset = markers.index(-1002)
                full_length = len(
                    tokenizer.encode(f"{name}\n{compact(value)}", add_special_tokens=False)
                )
                spans[name] = dict(
                    start=offset, stop=offset + size, available=full_length, retained_prefix=size
                )
                offset += size
            trace.append(
                dict(
                    object_index=object_index,
                    action_ids=[
                        a["id"] for a, i in zip(actions, owner, strict=True) if i == object_index
                    ],
                    fields=spans,
                )
            )
        sequences.append(
            tokenizer.build_inputs_with_special_tokens(state_ids, pieces[-1][: sizes[-1]])
        )
    return sequences, owner, levels
