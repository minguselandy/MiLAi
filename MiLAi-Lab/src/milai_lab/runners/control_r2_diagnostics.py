"""Checkpoint learning curves on paid full-episode branches; no new Reader calls."""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import torch

from milai_lab.methods.control_state_text import control_sequences
from milai_lab.methods.pretrained_control import current_delivery_index, quality_advantage
from milai_lab.runners.control_policy_iteration import read_gzip
from milai_lab.runners.control_r2_pool import publish, read

PENALTY = 0.05


def measured(labels, action, anchor, scale):
    a, h = labels[action], labels[anchor]
    q = (
        a["reader_quality"] - h["reader_quality"]
        if a["quality_observed"] and h["quality_observed"]
        else None
    )
    net = None
    if q is not None and all(
        o["future_cost_observed"] and o.get("immediate_cost") is not None for o in (a, h)
    ):
        net = (
            q
            - PENALTY
            * (a["future_cost"] + a["immediate_cost"] - h["future_cost"] - h["immediate_cost"])
            / scale
        )
    return q, net


def huber(d):
    return 0.5 * d * d if abs(d) <= 1 else abs(d) - 0.5


def evaluate_state(model, online, action, labels, repeat):
    acts = online["actions"]
    anchor = current_delivery_index(acts)
    ai = next(i for i, a in enumerate(acts) if a["id"] == action)
    stop = acts[anchor]["id"]
    truth, net = measured(labels, action, stop, model.cost_scale)
    with torch.inference_mode():
        q, f = model.score(online)
        if model.quality_semantics == "absolute_r1":
            advantage = q - q[anchor]
        else:
            advantage = quality_advantage(q, anchor, model.quality_semantics)
        aq = advantage[ai].mean().item()
        vals = model.net_from_scores(online, q, f, PENALTY).mean(1)
        pred = (vals[ai] - vals[anchor]).item()
        reconstructed = (q[anchor] + advantage[ai]).mean().item()
        full_action = acts[vals.argmax().item()]["id"]
    choose = pred > 0 or (pred == 0 and ai < anchor)
    output = dict(
        quality_advantage=truth,
        net_gain=net,
        estimate=aq,
        estimated_net=pred,
        predicted_read=choose,
        full_menu_action=full_action,
        read_id=action,
        anchor_id=stop,
        reconstruction_outside=int(not 0 <= reconstructed <= 1),
    )
    if truth is not None:
        output.update(quality_mae=abs(aq - truth), quality_huber=huber(aq - truth))
    if net is not None:
        output.update(
            net_mae=abs(pred - net),
            regret=max(0, net) - (net if choose else 0),
            overread=int(choose) if net < 0 else None,
            false_stop=int(not choose) if net > 0 else None,
        )
    if repeat is not None:
        output["repeat_quality"], output["repeat_net"] = measured(
            repeat, action, stop, model.cost_scale
        )
    fields = []
    control_sequences(
        model.tokenizer,
        online,
        model.limit,
        history=model.history,
        trace=fields,
        no_set=model.no_set,
    )
    span = next(p["fields"] for p in fields if action in p["action_ids"])
    output["material_candidate_untruncated"] = all(
        span[k]["available"] == span[k]["retained_prefix"]
        for k in ("Delivered", "Acquired only", "Proposed object")
    )
    output["remaining_budget"] = online["observation"]["budget"]["remaining_reader_material_tokens"]
    output["remaining_steps"] = online["observation"]["budget"]["remaining_control_steps"]
    native = labels[action]["native_metrics"] or {}
    output["gold_answerable"] = native.get("gold_answerable")
    return output


def labels(row):
    return {o["first_action_id"]: o for o in row["outcomes"]}


def paired_dev(root, dataset):
    dest = root / "r2/collect-pilot/dev"
    for p in sorted((dest / "units").glob("*.json")):
        unit = read(p)
        views = []
        for i in range(2):
            path = dest / "packs" / (unit["unit_id"] + f"-{i}.json.gz")
            row = read_gzip(path)
            rep = dest / "repeats" / path.name
            views.append(
                (row["online"], labels(row), labels(read_gzip(rep)) if rep.exists() else None)
            )
        yield unit["unit_id"], unit["source"], unit["native_group"], unit["action"], views


def historical_dev(root, method=None):
    if method:
        registration = read(root / "r1/policy-a11-f11-12000/observed-context-reversals.json")
        ids = sorted({c["task_id"] for c in registration["by_method"][method]["cases"]})
        paths = [
            root / f"r1/aligned-evidence/a11-{method}-12000/pairs" / f"{tid}.json.gz" for tid in ids
        ]
    else:
        paths = sorted((root / "evidence-diagnostic/pairs").glob("*.json.gz"))
    for path in paths:
        pair = read_gzip(path)
        yield (
            str(pair["task_id"]),
            pair["dataset"],
            pair["native_group"],
            pair["candidate"],
            [(s["online"], s["labels"], None) for s in pair["states"]],
        )


def summarize(records):
    """Native groups, not terminal requests, form independent bootstrap blocks within source."""

    def intervals(values):
        if not values:
            return dict(n=0, groups=0, mean=None, group_interval95=None)
        blocks = defaultdict(list)
        for group, value in values:
            blocks[group].append(value)
        v = np.array([[sum(x), len(x)] for x in blocks.values()])
        sample = np.random.default_rng(11).integers(len(v), size=(2000, len(v)))
        draws = v[sample].sum(axis=1)
        return dict(
            n=len(values),
            groups=len(v),
            mean=sum(x for _, x in values) / len(values),
            group_interval95=np.quantile(draws[:, 0] / draws[:, 1], [0.025, 0.975]).tolist(),
        )

    metrics = defaultdict(lambda: defaultdict(list))
    for u in records:
        source, group = u["source"], u["group"]
        for state in u["states"]:
            for key in (
                "quality_mae",
                "quality_huber",
                "net_mae",
                "overread",
                "false_stop",
                "regret",
                "reconstruction_outside",
                "material_candidate_untruncated",
            ):
                if state.get(key) is not None:
                    metrics[source][key].append((group, state[key]))
            match = "exact" if u["strict_budget_steps_match"] else "different"
            metrics[source]["material_candidate_untruncated/" + match].append(
                (group, state["material_candidate_untruncated"])
            )
            if state.get("false_stop") is not None:
                strata = [f"gold_answerable={state['gold_answerable']}"]
                if source == "musique_full":
                    strata.append(f"hops={group.split('hop')[0]}")
                for stratum in strata:
                    metrics[source]["false_stop/" + stratum].append((group, state["false_stop"]))
        for key in (
            "cross_mae",
            "cross_sign_correct",
            "both_reversal_correct",
            "stable_both_correct",
        ):
            if u.get(key) is not None:
                metrics[source][key].append((group, u[key]))
    for cols in metrics.values():
        for metric in (
            "overread",
            "false_stop",
            "both_reversal_correct",
            "stable_both_correct",
            "material_candidate_untruncated/exact",
            "material_candidate_untruncated/different",
        ):
            cols.setdefault(metric, [])
    return {s: {k: intervals(v) for k, v in cols.items()} for s, cols in metrics.items()}


def checkpoint_diagnostics(root, model, dest):
    for kind, data in (
        ("paired_dev", paired_dev(root, None)),
        ("historical_dev", historical_dev(root)),
        ("historical_reversals_DQ", historical_dev(root, "DQ")),
        ("historical_reversals_PQA", historical_dev(root, "PQ-A")),
    ):
        records = []
        for key, source, group, action, views in data:
            states = [evaluate_state(model, online, action, obs, rep) for online, obs, rep in views]
            left, right = states
            item = dict(
                unit=key,
                source=source,
                group=group,
                states=states,
                strict_budget_steps_match=all(
                    left[k] == right[k] for k in ("remaining_budget", "remaining_steps")
                ),
            )
            if all(s["quality_advantage"] is not None for s in states):
                item["quality_reversal"] = (
                    left["quality_advantage"] * right["quality_advantage"] < 0
                )
                d = left["quality_advantage"] - right["quality_advantage"]
                pred = left["estimate"] - right["estimate"]
                item.update(
                    observed_difference=d,
                    predicted_difference=pred,
                    cross_mae=abs(d - pred),
                    cross_sign_correct=int(np.sign(d) == np.sign(pred)),
                )
            if (
                all(s["net_gain"] is not None for s in states)
                and left["net_gain"] * right["net_gain"] < 0
            ):
                ok = int(all((s["net_gain"] > 0) == s["predicted_read"] for s in states))
                item["both_reversal_correct"] = ok
                if all(
                    s.get("repeat_net") is not None and s["repeat_net"] * s["net_gain"] > 0
                    for s in states
                ):
                    item["stable_both_correct"] = ok
            records.append(item)
        publish(
            dest / (kind + ".json"),
            dict(
                units=records,
                metrics=summarize(records),
                model_target="pi0-fixedcontext-4",
                historical_continuation_mismatch=kind.startswith("historical_reversals"),
                common_lambda=PENALTY,
                new_reader_requests=0,
            ),
        )


def three_fit_mechanism(root):
    """Resample the same held-out native groups and optionally the three matched fitting seeds."""
    out = root / "r2"
    selection = read(out / "development-selection.json")
    methods = (selection["candidate"], selection["trainable_control"])
    seeds = selection["fit_seeds"]
    clusters = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for index, seed in enumerate(seeds):
        measured = [
            {
                u["unit"]: u
                for u in read(out / f"fits/{arm}-f{seed}/diagnostics/epoch-6/paired_dev.json")[
                    "units"
                ]
            }
            for arm in methods
        ]
        if set(measured[0]) != set(measured[1]):
            raise ValueError("Paired evaluation units differ")
        for key, left in measured[0].items():
            right = measured[1][key]
            source, group = left["source"], left["group"]
            differences = defaultdict(list)
            for metric in (
                "cross_mae",
                "cross_sign_correct",
                "both_reversal_correct",
                "stable_both_correct",
            ):
                if left.get(metric) is not None and right.get(metric) is not None:
                    differences[metric].append(left[metric] - right[metric])
            for a, b in zip(left["states"], right["states"], strict=True):
                if (a["net_gain"], a["quality_advantage"], a["read_id"]) != (
                    b["net_gain"],
                    b["quality_advantage"],
                    b["read_id"],
                ):
                    raise ValueError("Mechanism deployment changed native outcomes")
                for metric in ("quality_mae", "net_mae", "regret", "false_stop", "overread"):
                    if a.get(metric) is not None and b.get(metric) is not None:
                        differences[metric].append(a[metric] - b[metric])
            for metric, values in differences.items():
                aff = clusters[metric][source][group]
                if not aff:
                    aff.extend([] for _ in seeds)
                aff[index].extend(values)
    all_groups = defaultdict(set)
    for u in measured[0].values():
        all_groups[u["source"]].add(u["group"])
    result = {}
    for metric, sources in clusters.items():
        rng = np.random.default_rng(1201)
        source_draws = []
        points = []
        observed = {}
        for source, groups in sorted(sources.items()):
            values = [groups.get(g, [[] for _ in seeds]) for g in sorted(all_groups[source])]
            if any(len({len(se) for se in g}) != 1 for g in values):
                raise ValueError("Unequal observation support across fitting seeds")
            sums = np.array([[sum(se) for se in g] for g in values])
            counts = np.array([len(g[0]) for g in values])
            ix = rng.integers(len(values), size=(5000, len(values)))
            denom = counts[ix].sum(axis=1)[:, None]
            draws = np.divide(
                sums[ix].sum(axis=1),
                denom,
                out=np.full((5000, len(seeds)), np.nan),
                where=denom != 0,
            )
            source_draws.append(draws)
            points.append(sums.sum(axis=0) / counts.sum())
            observed[source] = dict(opportunities=int(counts.sum()), cohort_groups=len(values))
        macro = np.mean(points, axis=0)
        draws = np.mean(source_draws, axis=0)
        sample = rng.integers(len(seeds), size=draws.shape)
        both = np.take_along_axis(draws, sample, axis=1).mean(axis=1)
        complete = len(points) == len(all_groups)
        result[metric] = dict(
            source_support=observed,
            per_fit=dict(zip(map(str, seeds), macro.tolist(), strict=True)) if complete else None,
            empty_source_strata=sorted(set(all_groups) - set(sources)),
            macro=float(macro.mean()) if complete else None,
            native_group_95=np.nanquantile(draws.mean(axis=1), [0.025, 0.975]).tolist()
            if complete
            else None,
            fit_and_native_group_95=np.nanquantile(both, [0.025, 0.975]).tolist()
            if complete
            else None,
        )
    publish(
        out / "mechanism-three-seed.json",
        dict(
            candidate=methods[0],
            control=methods[1],
            local_net_lambda=PENALTY,
            fit_seeds=seeds,
            native_groups=sum(map(len, all_groups.values())),
            metrics=result,
            reader_requests=0,
        ),
    )
