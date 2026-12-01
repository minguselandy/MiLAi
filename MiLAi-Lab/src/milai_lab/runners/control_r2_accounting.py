"""Account distinct physical Reader requests and paired observations at their source."""

from collections import Counter, defaultdict
from pathlib import Path

from milai_lab.runners.control_policy_iteration import read_gzip
from milai_lab.runners.control_r2_pool import d0_paths, parent_checkpoint, publish, read


def account_stage(root, name):
    base = root / "r2" / name
    declaration = read(base / "complete.json")
    slots, response_ids = set(), set()
    verified_reuse = 0
    roles = {}
    groups_by_role = defaultdict(set)
    n_units = 0
    for role in ("train", "dev"):
        folder = base / role
        if not folder.exists():
            continue
        metrics = defaultdict(Counter)
        tasks = set()
        per_group = Counter()
        for unit in declaration["units"]:
            if unit["role"] != role:
                continue
            s, g = unit["source"], unit["native_group"]
            groups_by_role[role].add((s, g))
            if unit["task_id"] in tasks:
                raise ValueError("Duplicated task within collection")
            tasks.add(unit["task_id"])
            per_group[s, g] += 1
            m = metrics[s]
            m["units"] += 1
            m["complete"] += unit["complete"]
            m["nonzero_quality_difference"] += unit["difference"] not in (None, 0)
            m["family_" + unit["family"]] += 1
            m["strict_steps_budget_match"] += int(
                len(unit["prefixes"][0]) == len(unit["prefixes"][1])
                and unit["remaining"][0] == unit["remaining"][1]
            )
            rp = folder / "repeat-targets" / (unit["unit_id"] + ".json")
            if rp.is_file():
                replicate = read(rp)
                m["independently_repeated_units"] += 1
                m["complete_repeats"] += replicate["complete"]
                if unit["complete"] and replicate["complete"]:
                    same = all(
                        (a > 0) - (a < 0) == (b > 0) - (b < 0)
                        for a, b in zip(
                            unit["local_quality_advantage"],
                            replicate["local_quality_advantage"],
                            strict=True,
                        )
                    )
                    m["both_local_quality_directions_stable_on_repeat"] += same
            n_units += 1
        sources = {
            s: dict(
                m,
                native_groups=sum(ss == s for ss, g in per_group),
                max_units_per_group=max(n for (ss, g), n in per_group.items() if ss == s),
            )
            for s, m in metrics.items()
        }
        meters = {}
        for stream in ("receipts", "repeat-receipts"):
            charges = Counter()
            for p in (folder / stream).glob("*.json.gz"):
                rec = read_gzip(p)
                count = rec["actual_requests"]
                origin = rec.get("measurement_reused_from")
                if origin:
                    prior = read_gzip(Path(origin))
                    if (
                        count != 0
                        or prior.get("actual_requests") != 1
                        or (
                            rec["reader_wire"] != prior["reader_wire"]
                            or rec["reader_result"] != prior["reader_result"]
                        )
                    ):
                        raise ValueError("Cached wire lacks its original physical answer")
                    verified_reuse += 1
                if count:
                    before, after = rec.get("ledger_before"), rec.get("ledger_after")
                    if before is not None and after is not None:
                        if after - before != count or any(
                            slot in slots for slot in range(before, after)
                        ):
                            raise ValueError("Repeated physical billing slot")
                        slots.update(range(before, after))
                    rid = ((rec.get("reader_result") or {}).get("response") or {}).get("id")
                    if rid:
                        if rid in response_ids:
                            raise ValueError("Two physical Reader charges claim the same response")
                        response_ids.add(rid)
                charges["records"] += 1
                charges["unknown_reservations"] += int(count is None)
                charges["physical_requests"] += count or 0
                charges["companions_paid"] += (count or 0) * int(p.name.endswith("-peer.json.gz"))
                charges["cached_wires"] += int(bool(rec.get("measurement_reused_from")))
                charges["paid_failures"] += (count or 0) * int(not rec.get("grade"))
                if count:
                    for key in (
                        "reader_input_tokens",
                        "reader_output_tokens",
                        "reader_wall_ms",
                        "reader_lease_wait_ms",
                    ):
                        cost = rec["costs"].get(key)
                        if cost is not None:
                            charges[key] += cost
                        else:
                            charges["missing_" + key] += 1
            meters[stream] = dict(charges)
        roles[role] = dict(sources=sources, ledger=meters)
    inherited = set(
        read(parent_checkpoint(root, 11).parent / "run.json")["contract"]["fitted_groups"]
    )
    for path in d0_paths(root):
        for pack in (path / "packs").glob("*.json.gz"):
            row = read_gzip(pack)
            inherited.add(row["source"] + "/" + row["native_group_id"])
    if any(
        s + "/" + g in inherited or (s, g) in groups_by_role["train"]
        for s, g in groups_by_role["dev"]
    ):
        raise ValueError("DEV intersects inherited or new TRAIN groups")
    paid = sum(
        m.get("physical_requests", 0) for role in roles.values() for m in role["ledger"].values()
    )
    unknown = sum(
        m.get("unknown_reservations", 0) for role in roles.values() for m in role["ledger"].values()
    )
    cap = 960 if name == "collect-pilot" else 3204 - 900
    if paid + unknown > cap:
        raise ValueError("Exceeded stage collection limit")
    report = dict(
        stage=name,
        units=n_units,
        roles=roles,
        physical_reader_requests=paid,
        unknown_reservations=unknown,
        collection_request_ceiling=cap,
        sha_validation=False,
    )
    publish(
        base / "charge-reconciliation.json",
        dict(
            distinct_physical_slots=len(slots),
            distinct_provider_answers=len(response_ids),
            verified_cache_origins=verified_reuse,
            unconfirmed_charges=unknown,
        ),
    )
    publish(base / "accounting.json", report)
    return report


def conditional_data_summary(root):
    out = root / "r2"
    stages = [read(out / name / "complete.json") for name in ("collect-pilot", "collect-main")]
    units = [u for stage in stages for u in stage["units"]]
    train = [u for u in units if u["role"] == "train"]
    dev = [u for u in units if u["role"] == "dev"]
    training_groups = {(u["source"], u["native_group"]) for u in train}
    dev_groups = {(u["source"], u["native_group"]) for u in dev}
    if training_groups & dev_groups or len({u["task_id"] for u in train}) != len(train):
        raise ValueError("Training conditional task duplication or DEV group overlap")
    summary = {}
    for name, rows, requested in (("train", train, 160), ("dev", dev, 16)):
        sources = {}
        for source in ("musique_full", "qasper", "personamem_v2"):
            subset = [u for u in rows if u["source"] == source]
            groups = Counter(u["native_group"] for u in subset)
            limit = (3 if source == "personamem_v2" else 2) if name == "train" else 1
            if len(subset) > requested or any(n > limit for n in groups.values()):
                raise ValueError("Conditional unit/group allocation exceeded")
            fam = Counter(u["family"] for u in subset)
            if len(subset) == 160 and fam != {
                "natural": 64,
                "complementary": 64,
                "sufficiency": 32,
            }:
                raise ValueError("Complete training cohort changed proposal proportions")
            sources[source] = dict(
                units=len(subset),
                complete=sum(u["complete"] for u in subset),
                distinct_groups=len(groups),
                group_multiplicity={str(k): v for k, v in Counter(groups.values()).items()},
                requested=requested,
                unfilled=requested - len(subset),
                proposals=dict(fam),
                exact_step_and_budget_match=sum(
                    len(u["prefixes"][0]) == len(u["prefixes"][1])
                    and u["remaining"][0] == u["remaining"][1]
                    for u in subset
                ),
                nonzero_quality_differences=sum(u["difference"] not in (None, 0) for u in subset),
            )
        summary[name] = sources
    publish(out / "conditional-data.json", summary)
    return summary


def noise_support(root):
    """Measure direction stability on independently repeated terminal outcomes."""
    import statistics

    from milai_lab.runners.control_r2_diagnostics import PENALTY, labels, measured

    out = root / "r2"
    summary = defaultdict(lambda: defaultdict(Counter))
    changes = defaultdict(lambda: defaultdict(list))
    repeated_groups = defaultdict(set)

    def gains(folder, unit_id, stream):
        result = []
        for side in range(2):
            path = folder / stream / f"{unit_id}-{side}.json.gz"
            if not path.is_file():
                return None
            row = read_gzip(path)
            result.append(
                measured(labels(row), row["candidate_action_id"], row["anchor_action_id"], 1912)
            )
        return result

    for stage in ("collect-pilot", "collect-main"):
        for unit in read(out / stage / "complete.json")["units"]:
            role, source = unit["role"], unit["source"]
            folder = out / stage / role

            primary = gains(folder, unit["unit_id"], "packs")
            repeated = gains(folder, unit["unit_id"], "repeats")
            if primary is None:
                raise ValueError("Missing primary context in the closed roster")
            counts = summary[role][source]
            counts["units"] += 1
            if repeated is not None:
                counts["repeated_units"] += 1
                repeated_groups[role, source].add(unit["native_group"])
            for index, axis in enumerate(("quality", "net")):
                values = [side[index] for side in primary]
                if any(v is None for v in values):
                    continue
                reversal = values[0] * values[1] < 0
                counts[axis + "_measured_units"] += 1
                counts[axis + "_strict_reversals"] += reversal
                counts[axis + "_local_positive"] += sum(v > 0 for v in values)
                counts[axis + "_local_tied"] += sum(v == 0 for v in values)
                counts[axis + "_local_negative"] += sum(v < 0 for v in values)
                if repeated is None or any(side[index] is None for side in repeated):
                    continue
                other = [side[index] for side in repeated]
                stable = all(
                    (v > 0) - (v < 0) == (w > 0) - (w < 0)
                    for v, w in zip(values, other, strict=True)
                )
                counts[axis + "_both_directions_stable"] += stable
                counts[axis + "_repeat_consistent_reversal"] += stable and reversal
                counts[axis + "_repeat_direction_changed"] += not stable
                changes[role, source][axis].append(
                    statistics.mean(abs(v - w) for v, w in zip(values, other, strict=True))
                )
    result = {}
    for role, sources in summary.items():
        result[role] = {
            s: dict(
                counts=c,
                repeated_native_groups=len(repeated_groups[role, s]),
                mean_absolute_local_change_on_repeat={
                    axis: statistics.mean(v) for axis, v in changes[role, s].items()
                },
            )
            for s, c in sources.items()
        }
    publish(
        out / "noise-and-opportunities.json",
        dict(
            sources=result,
            net_lambda=PENALTY,
            direction="positive, tied, negative on measured scalar differences",
            counting_unit="one native conditional unit for a reversal or a full repeat",
        ),
    )
    return result


def multihop_support(root):
    """Retain strict MuSiQue terminal gates and later reads on the measured focal trajectories."""
    out = root / "r2"
    strata = defaultdict(lambda: defaultdict(Counter))
    decisions = defaultdict(lambda: defaultdict(Counter))
    diagnostics = {}
    for name, path in {
        **{
            a: out / f"fits/{a}-f11/diagnostics/epoch-6/paired_dev.json"
            for a in ("abs_s", "adv_s", "adv_x")
        },
        **{a: out / f"frozen-diagnostics/{a}/paired_dev.json" for a in ("DQ", "PQ-A")},
    }.items():
        diagnostics[name] = {
            u["unit"]: u for u in read(path)["units"] if u["source"] == "musique_full"
        }
    for stage in ("collect-pilot", "collect-main"):
        for u in read(out / stage / "complete.json")["units"]:
            if u["source"] != "musique_full":
                continue
            for side in range(2):
                row = read_gzip(
                    out / stage / u["role"] / "packs" / f"{u['unit_id']}-{side}.json.gz"
                )
                obs = {o["first_action_id"]: o for o in row["outcomes"]}
                h, a = obs[row["anchor_action_id"]], obs[row["candidate_action_id"]]
                if not a["quality_observed"] or not h["quality_observed"]:
                    strata[u["role"]]["unobserved"]["contexts"] += 1
                    continue
                hops = u["native_group"].split("hop")[0]
                group = f"{hops}_hops,answerable={a['native_metrics']['gold_answerable']}"
                c = strata[u["role"]][group]
                c["contexts"] += 1
                delta = a["reader_quality"] - h["reader_quality"]
                c["positive_quality"] += delta > 0
                c["negative_quality"] += delta < 0
                c["quality_tie"] += delta == 0
                later = sum(v.startswith(("read_", "context_")) for v in a["action_trace"][1:])
                c["later_read_count"] += later
                c["positive_quality_with_later_read"] += delta > 0 and later > 0
                c["handoff_native_pair_gate_passes"] += int(
                    h["pair_metrics"]["group_sufficiency"] == 1
                )
                c["read_native_pair_gate_passes"] += int(
                    a["pair_metrics"]["group_sufficiency"] == 1
                )
                if u["role"] == "dev":
                    for model, units in diagnostics.items():
                        state = units[u["unit_id"]]["states"][side]
                        m = decisions[model][group]
                        if state["net_gain"] is not None and state["net_gain"] > 0:
                            m["net_positive_opportunities"] += 1
                            m["false_handoffs"] += int(not state["predicted_read"])
                        elif state["net_gain"] is not None and state["net_gain"] < 0:
                            m["net_negative_opportunities"] += 1
                            m["overreads"] += int(state["predicted_read"])
    publish(
        out / "multihop-support.json",
        dict(
            measured_contexts=strata,
            held_dev_binary_decisions=decisions,
            scope=("Positive full-pi0 trajectories with later reads; the necessity of any single "
                   "later read is unidentified."),
            reader_requests=0,
        ),
    )
