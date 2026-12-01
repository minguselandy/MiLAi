"""The V13 two-comparison family keeps missing infrastructure cost distinct from token counts."""

from __future__ import annotations

import importlib
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def native_fixture(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "tools"))
    tool = importlib.import_module("confirm_memory_control_v13")
    arms = [{"name": f"fit-{k}", "seed": k} for k in (11, 29, 47)]
    peer = {"name": "fixed"}
    tasks = []
    for source in tool.SOURCES:
        for group in ("a", "b"):
            for _ in range(2 if source == "musique_full" else 1):
                tasks.append({"dataset": source, "native_group": group, "task_id": len(tasks)})
    pop = {
        "role": "confirm",
        "confirmation_primary_comparisons": 2,
        "tasks": tasks,
        "arms": [*arms, peer],
        "confirmation_seeds": [11, 29, 47],
        "quality_noninferiority_points": 1.0,
        "reader_input_savings_floor": 0.15,
        "material_budget": 2048,
        "bootstrap_repeats": 160,
    }
    reg = {
        "final": "F",
        "families": {"F": {"arms": arms}, "B": {"arms": [peer]}},
        "peers": {"same_backbone": "B", "practical": "B"},
        "cost_field": "total_local_gpu_seconds",
        "cost_unit": "local_gpu_seconds",
        "family_one_sided_alpha": 0.025,
        "analysis_seed": 9,
        "max_reader_calls": 32,
        "run_directories": {a["name"]: a["name"] for a in pop["arms"]},
    }
    tool.save(tmp_path / "registration.json", reg)
    tool.save(tmp_path / "population.json", pop)
    for arm in pop["arms"]:
        good = arm != peer
        run = tmp_path / arm["name"]
        (run / "episodes").mkdir(parents=True)
        proto = {"arm": arm, "population": pop, "readout_schedule": "inline", "comparison": {}}
        tool.save(run / "protocol.json", proto)
        tool.save(run / "run.json", {"status": "COMPLETED"})
        window = {
            "reader_requests_this_invocation": len(tasks),
            "policy_load_ms_this_invocation": 0,
        }
        (run / "windows.jsonl").write_text(json.dumps(window) + "\n")
        for t in tasks:
            value = float(good)
            grade = {
                "accuracy": value,
                "answer_f1": value,
                "answer_em": value,
                "support_f1": value,
                "sufficiency_correct": True,
                "gold_answerable": t["task_id"] % 2 == 0,
            }
            tool.save(
                run / "episodes" / f"{t['task_id']}.json",
                {
                    **t,
                    "status": "scored",
                    "grade": {"native_metrics": grade},
                    "costs": {
                        "reader_input_tokens": 10 if good else 200,
                        "episode_live_readout_ms": 1,
                        "reader_request_attempted": True,
                    },
                },
            )
    return tool, pop, arms, peer


def test_real_packet_readout_two_comparisons(tmp_path, native_fixture):
    tool, pop, _, peer = native_fixture
    args = SimpleNamespace(registration=tmp_path, runs=tmp_path, output=tmp_path / "result.json")
    tool.readout(args)
    initial = tool.read(args.output)
    assert initial["findings"] == {"same_backbone": "supported", "practical": "unidentified"}
    assert initial["measured_total_cost"] is None
    assert initial["unique_reader_calls"] == 32
    for contrast in initial["native_contrasts"].values():
        assert contrast["shared_request_sensitivity"]["quality_delta_points"] is None
        assert all(
            c["shared_request_quality_delta"] is None for c in contrast["source_strata"].values()
        )
        assert (
            sum(
                c["unobserved_requests"]
                for c in contrast["scored_request_equality_by_source"].values()
            )
            == 24
        )
    for a in pop["arms"]:
        run = tmp_path / a["name"]
        proto = tool.read(run / "protocol.json")
        proto["comparison"]["total_cost"] = {
            "unit": "local_gpu_seconds",
            "includes": tool.COMPONENTS,
            "measurement_protocol": "measured_fixture",
        }
        tool.save(run / "protocol.json", proto)
        for f in (run / "episodes").glob("*.json"):
            row = tool.read(f)
            row["reader_wire"] = {"task": row["task_id"], "seed": 42}
            row["costs"]["total_local_gpu_seconds"] = 3.0 if a != peer else 4.0
            tool.save(f, row)
    tool.readout(args)
    measured = tool.read(args.output)
    assert measured["measured_total_cost"]["interval_95"] == pytest.approx([0.25, 0.25])
    assert measured["findings"]["practical"] == "supported"
    for contrast in measured["native_contrasts"].values():
        assert contrast["quality_delta_points"] > 0
        assert contrast["shared_request_sensitivity"]["quality_delta_points"] == 0
        assert contrast["shared_request_sensitivity"]["scored_task_pair_wire_coverage_complete"]
    lost = tmp_path / "fit-29" / "episodes" / "0.json"
    row = tool.read(lost)
    row.pop("grade")
    row["status"] = "reader_error"
    tool.save(lost, row)
    tool.readout(args)
    failed = tool.read(args.output)
    assert not failed["native_contrasts"]["practical"]["paired_quality_complete"]
    assert failed["findings"]["practical"] == "unidentified"
    assert failed["observed_resources_by_arm"]["fit-29"]["status"]["reader_error"] == 1


def test_final_fit_seed_must_match_its_checkpoint(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "tools"))
    tool = importlib.import_module("confirm_memory_control_v13")
    ckpt = tmp_path / "model" / "checkpoint"
    ckpt.mkdir(parents=True)
    (ckpt / "control.pt").touch()
    tool.save(ckpt.parent / "run.json", {"contract": {"seed": 29, "fitted_groups": ["qasper/p"]}})
    run = tmp_path / "placed-dev"
    run.mkdir()
    tool.save(run / "run.json", {"status": "COMPLETED"})
    tool.save(
        run / "protocol.json",
        {
            "population": {"role": "dev", "v13_role": "tune", "material_budget": 2048},
            "arm": {
                "policy": "pretrained_checkpoint",
                "environment": "qrag_milai_v13",
                "checkpoint": str(ckpt),
                "seed": 11,
            },
        },
    )
    with pytest.raises(ValueError, match="Fit seed"):
        tool.validate_dev_family([run, run, run], final=True)


def fresh_fixture(tool, tmp_path, pop):
    fresh = tmp_path / "fresh.sqlite"
    with sqlite3.connect(fresh) as db:
        db.executescript("""
            CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT);
            CREATE TABLE experiment_tasks(
                id INTEGER, dataset TEXT, native_group TEXT, experiment_role TEXT);
            CREATE TABLE experiment_groups(
                dataset TEXT, native_group TEXT, eligible_fresh_confirmation INTEGER);
            CREATE TABLE anomalies(task_id INTEGER,dataset TEXT,reason TEXT);
        """)
        for key, val in {
            "confirmation_only": True,
            "derivation": {"revision": {}},
            "control_release": {"declared": True},
            "run_id": "test-fresh",
        }.items():
            db.execute("INSERT INTO metadata VALUES(?,?)", (key, json.dumps(val)))
        groups = set()
        for t in pop["tasks"]:
            group = "fresh-" + t["native_group"]
            db.execute(
                "INSERT INTO experiment_tasks VALUES(?,?,?,'confirm')",
                (t["task_id"], t["dataset"], group),
            )
            groups.add((t["dataset"], group))
        db.executemany("INSERT INTO experiment_groups VALUES(?,?,1)", groups)
    role, packet = tmp_path / "role.json", tmp_path / "packet.json"
    tool.save(role, {"eligible_groups": {s: 2 for s in tool.SOURCES}, "run_id": "test-fresh"})
    tool.save(
        packet,
        {
            "reader_calls": 0,
            "fitting_states": 0,
            "cold_prepare_sources": tool.SOURCES,
            "current_release_group_overlap": {s: 0 for s in tool.SOURCES},
            "physical_native_outcome_overlap": {s: 0 for s in tool.SOURCES},
            "dataset_run_id": "test-fresh",
        },
    )
    return fresh, role, packet


def test_register_three_fits_and_one_shared_control(tmp_path, native_fixture):
    tool, pop, arms, peer = native_fixture
    fresh, role, packet = fresh_fixture(tool, tmp_path, pop)
    backbone = str(tmp_path / "base")
    runs = {}
    for arm in [*arms, peer]:
        run = tmp_path / arm["name"]
        cfg = tool.read(run / "protocol.json")
        cfg["population"] = dict(pop, role="dev", v13_role="tune")
        cfg["arm"].update(
            environment="qrag_milai_v13", observation_protocol="semantic_nav_delta_v2"
        )
        if arm != peer:
            ckpt = tmp_path / ("weights-" + arm["name"]) / "checkpoint"
            ckpt.mkdir(parents=True)
            (ckpt / "control.pt").touch()
            tool.save(ckpt / "controller.json", {"backbone": backbone})
            contract = {
                "seed": arm["seed"],
                "fitted_groups": ["qasper/train"],
                "supervision_mode": "paired",
                "observation_protocol": "semantic_nav_delta_v2",
                "input": "frozen",
                "effective_batch": 32,
                "epochs": 3,
                "lr": 1e-5,
                "pair_weight": 0.2,
            }
            tool.save(ckpt.parent / "run.json", {"contract": contract})
            cfg["arm"].update(policy="pretrained_checkpoint", checkpoint=str(ckpt))
            runs.setdefault("F", []).append(str(run))
        else:
            cfg["arm"].update(policy="gte_relevance", backbone=backbone)
            runs["B"] = [str(run)]
        tool.save(run / "protocol.json", cfg)
    selection = tmp_path / "selection.json"
    tool.save(
        selection, {"final": "F", "families": runs, "same_backbone": ["B"], "practical": ["B"]}
    )
    args = SimpleNamespace(
        selection=selection,
        data=fresh,
        role_audit=role,
        packet_audit=packet,
        seed=11,
        reader_cap=32,
        quality_mde=1.0,
        draws=2,
        power_repeats=160,
        bootstrap_repeats=160,
        cost_unit="local_gpu_seconds",
        output=tmp_path / "frozen",
    )
    tool.register(args)
    result = tool.read(args.output / "registration.json")
    assert result["reserved_first_calls"] == 32
    assert result["comparison_first_slots"] == {"same_backbone": 32, "practical": 32}
    assert not result["dev_total_cost_available"]
    assert (
        result["capacity_power_grid"][-1]["projections"]["same_backbone"][
            "superiority_power_at_mde"
        ]
        == 1
    )
    assert len(tool.read(args.output / "population.json")["arms"]) == 4
    assert not any(args.output.rglob("episodes"))
    # Two comparisons share the fixed baseline. An exposed MuSiQue pair consumes both members.
    prior = tmp_path / "already-used"
    prior.mkdir()
    member = next(
        t
        for t in tool.read(args.output / "population.json")["tasks"]
        if t["dataset"] == "musique_full"
    )
    tool.save(prior / "protocol.json", {"population": {"role": "confirm", "tasks": [member]}})
    tool.save(prior / "run.json", {"status": "COMPLETED"})
    args.prior_run = [prior]
    args.reader_cap = None
    args.output = tmp_path / "inventory-frozen"
    tool.register(args)
    derived = tool.read(args.output / "registration.json")
    assert derived["max_reader_calls"] == 4 * (8 - 2)
    assert derived["reader_cap_source"] == "remaining_fresh_tasks_times_unique_deployments"
    assert derived["reserved_first_calls"] <= derived["max_reader_calls"]


def test_actual_cost_weights_the_registered_workload(native_fixture):
    tool, pop, _, _ = native_fixture
    # Mu accounts for four of eight tasks but only one of three source means.
    base = {t["task_id"]: 4.0 for t in pop["tasks"]}
    policy = {t["task_id"]: 2.0 if t["dataset"] == "musique_full" else 4.0 for t in pop["tasks"]}
    stats = tool.measured_savings(pop, [policy], [base], 100, 1)
    assert stats["policy_total_mean_across_fits"] == 24.0
    assert stats["baseline_total_mean_across_fits"] == 32.0
    assert stats["savings"] == pytest.approx(0.25)
    assert stats["equal_source_weighted_savings_sensitivity"] == pytest.approx(1 / 6)


def test_registered_reader_input_averages_fits_and_preserves_missing_metering(native_fixture):
    tool, _, _, _ = native_fixture

    def deployment(total, calls=2):
        return dict(
            registered_tasks=3,
            actual_reader_calls=calls,
            reader_charge_lower_bound_only=False,
            resources={"reader_input_tokens": {"n": calls, "total": total}},
        )

    policy = [deployment(20), deployment(30), deployment(40)]
    baseline = [deployment(40)]
    result = tool.workload_reader_input(policy, baseline, 3)
    assert result["policy_input_tokens_by_fit"] == [20, 30, 40]
    assert result["savings"] == pytest.approx(0.25)
    assert tool.workload_reader_input([deployment(None, calls=0)], baseline, 3)["savings"] == 1
    assert (
        tool.workload_reader_input(policy, [dict(baseline[0], actual_reader_calls=3)], 3)["savings"]
        is None
    )
    assert (
        tool.workload_reader_input(
            policy, [dict(baseline[0], reader_charge_lower_bound_only=True)], 3
        )["savings"]
        is None
    )


def test_restart_preserves_scored_and_does_not_reissue_unknown_dispatch(tmp_path):
    from milai_lab.runners.memory_control_episode import _prepare_episode_batch

    tasks = [{"dataset": "qasper", "native_group": "fixture", "task_id": i} for i in (1, 2)]
    for row, status in zip(tasks, ("scored", "dispatching"), strict=True):
        (tmp_path / f"{row['task_id']}.json").write_text(json.dumps({**row, "status": status}))
    ready, counts, _, prepared = _prepare_episode_batch(
        None, None, {"tasks": tasks}, {}, tmp_path, device="cpu", limit=None
    )
    assert not ready and prepared == 0 and counts == {"scored": 1, "reader_interrupted": 1}
    assert json.loads((tmp_path / "2.json").read_text())["status"] == "reader_interrupted"


def test_seed11_selection_and_seed_spread_use_their_registered_rosters(tmp_path, monkeypatch):
    """Full-menu selection cannot inherit the enriched/depleted fit-repeat slice scores."""
    import milai_lab.runners.memory_control_confirmation as planning

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "tools"))
    tool = importlib.import_module("confirm_memory_control_v13")
    rows = []
    for source in tool.SOURCES:
        for group in ("a", "b", "outside"):
            for _ in range(2 if source == "musique_full" else 1):
                rows.append({"task_id": len(rows), "dataset": source, "native_group": group})
    full = {
        "tasks": rows,
        "protocol": "fixture",
        "role": "dev",
        "v13_role": "tune",
        "dataset_run_id": "fixture",
        "seed": 42,
        "primary_quality": "macro",
        "material_budget": 2048,
        "predeclared_unevaluable_tasks": {},
    }
    fullfile = tmp_path / "tune.json"
    tool.save(fullfile, full)
    child = {
        **full,
        "subset_kind": "frozen_fit_repeat",
        "parent_tune_roster": str(fullfile),
        "selection_seed": 913,
        "tasks": [r for r in rows if r["native_group"] != "outside"],
    }
    childfile = tmp_path / "repeat.json"
    tool.save(childfile, child)
    _, scope = tool.tune_support(tmp_path / "method.json", {"tune_subset": "repeat.json"})
    assert scope == child and tool.full_tune_parent(scope) == full
    results = []
    for label, seed, q in (("F", 11, 0.6), ("F", 29, 0.4), ("F", 47, 0.2), ("B", None, 0.5)):
        run = tmp_path / f"{label}-{seed}"
        (run / "episodes").mkdir(parents=True)
        pop = full if seed in (11, None) else child
        arm = {
            "policy": "gte_relevance",
            "backbone": str(tmp_path / "base"),
            "environment": "qrag_milai_v13",
            "name": run.name,
            "observation_protocol": "semantic_nav_delta_v2",
        }
        if seed is not None:
            ckpt = tmp_path / f"weights-{seed}" / "checkpoint"
            ckpt.mkdir(parents=True)
            (ckpt / "control.pt").touch()
            tool.save(ckpt / "controller.json", {"backbone": str(tmp_path / "base")})
            tool.save(
                ckpt.parent / "run.json",
                {
                    "contract": {
                        "seed": seed,
                        "fitted_groups": ["qasper/training"],
                        "supervision_mode": "paired",
                        "observation_protocol": "semantic_nav_delta_v2",
                        "input": "same-frozen-pack",
                        "effective_batch": 32,
                        "epochs": 3,
                        "lr": 1e-5,
                        "pair_weight": 0.2,
                    }
                },
            )
            arm.update(policy="pretrained_checkpoint", checkpoint=str(ckpt), seed=seed)
            results.append(run)
        meter = {
            "unit": "local_gpu_seconds",
            "includes": tool.COMPONENTS,
            "measurement_protocol": "fixture",
        }
        tool.save(
            run / "protocol.json",
            {"population": pop, "arm": arm, "comparison": {"total_cost": meter}},
        )
        tool.save(run / "run.json", {"status": "COMPLETED"})
        (run / "windows.jsonl").write_text(
            json.dumps(
                {
                    "reader_requests_this_invocation": len(pop["tasks"]),
                    "policy_load_ms_this_invocation": 0,
                }
            )
            + "\n"
        )
        for r in pop["tasks"]:
            quality = float(label == "F") if r["native_group"] == "outside" else q
            measured = {
                "reader_input_tokens": 7,
                "episode_live_readout_ms": 1,
                "reader_request_attempted": True,
            }
            if r["native_group"] != "outside":
                measured["total_local_gpu_seconds"] = 2.0 if label == "F" else 3.0
            tool.save(
                run / "episodes" / f"{r['task_id']}.json",
                {
                    **r,
                    "status": "scored",
                    "costs": measured,
                    "grade": {
                        "native_metrics": {
                            "accuracy": quality,
                            "answer_f1": quality,
                            "answer_em": quality,
                            "support_f1": quality,
                            "sufficiency_correct": True,
                            "gold_answerable": r["task_id"] % 2 == 0,
                        }
                    },
                },
            )
    base = tmp_path / "B-None"
    family = tool.validate_dev_family(results, final=True, tune_subset=scope)
    assert family["selection_score"] == pytest.approx(100 * (0.6 + 0.6 + 1) / 3)
    assert [v[0] for v in family["quality_bounds_points"]] == pytest.approx([60, 40, 20])
    assert [v["registered_tasks"] for v in family["common_fit_support"]] == [8, 8, 8]
    assert [v["input_tasks"] for v in family["common_fit_support"]] == [12, 8, 8]
    assert family["fit_seed_sensitivity"]["quality_points_sample_sd_if_observed"] == pytest.approx(
        20.0
    )
    assert family["fit_seed_sensitivity"]["cost_totals_across_fits"]["reader_input_tokens"][
        "range_if_complete"
    ] == [56, 56]
    assert tool.cost_data([base], "total_local_gpu_seconds") is None
    assert tool.cost_data([base], "total_local_gpu_seconds", dev_roster=child) is not None
    cap = {
        "dataset_run_id": "dummy",
        "seed": 11,
        "target_tasks": 8,
        "selected_groups": {
            s: [{"native_group": g, "tasks": 2 if s == "musique_full" else 1} for g in ("a", "b")]
            for s in tool.SOURCES
        },
    }
    power = planning.plan_confirmation_power(
        cap,
        results,
        base,
        draws=2,
        repeats=160,
        analysis_seed=11,
        primary_comparisons=2,
        holm_plan=True,
        tune_subset=childfile,
        cost_field="total_local_gpu_seconds",
    )
    assert power["projected_dev_tasks"] == 8 and power["projection_reader_requests"] == 0
    assert power["source_groups_used"] == {s: 2 for s in tool.SOURCES}
    assert power["conservative_dev_design"]["seed_quality_delta_points"] == pytest.approx(
        [10, -10, -30]
    )
    fresh, role, packet = fresh_fixture(tool, tmp_path, child)
    selection = tmp_path / "selection.json"
    tool.save(
        selection,
        {
            "final": "F",
            "families": {"F": list(map(str, results)), "B": [str(base)]},
            "same_backbone": ["B"],
            "practical": ["B"],
            "tune_subset": str(childfile),
        },
    )
    args = SimpleNamespace(
        selection=selection,
        data=fresh,
        role_audit=role,
        packet_audit=packet,
        seed=11,
        reader_cap=32,
        quality_mde=1.0,
        draws=2,
        power_repeats=160,
        bootstrap_repeats=160,
        cost_unit="local_gpu_seconds",
        output=tmp_path / "subset-registration",
    )
    tool.register(args)
    registered = tool.read(args.output / "registration.json")
    assert registered["fit_repeat_tasks"] == 8
    assert registered["dev_total_cost_available"]
    assert registered["families"]["F"]["selection_basis"]["tasks"] == 12
    assert registered["families"]["F"]["selection_score"] == pytest.approx(
        family["selection_score"]
    )
    assert registered["capacity_power_grid"][-1]["projections"]["practical"][
        "dev_groups_available"
    ] == {s: 2 for s in tool.SOURCES}
    invalid = {**child, "tasks": child["tasks"][1:]}
    with pytest.raises(ValueError, match="whole native groups"):
        planning.power_dev_records(base, invalid)
    original = tool.read(results[0] / "protocol.json")
    tool.save(results[0] / "protocol.json", {**original, "population": child})
    with pytest.raises(ValueError, match="full parent TUNE"):
        tool.validate_dev_family(results, final=True, tune_subset=scope)


@pytest.mark.parametrize(
    ("role", "v13_role"), [("dev", "calibration"), ("confirm", "confirm_fresh")]
)
def test_power_rejects_wrong_role_before_opening_packets(tmp_path, monkeypatch, role, v13_role):
    import milai_lab.runners.memory_control_confirmation as planning

    (tmp_path / "protocol.json").write_text(
        json.dumps({"population": {"role": role, "v13_role": v13_role}})
    )
    monkeypatch.setattr(
        planning, "input_result", lambda *_: pytest.fail("opened out-of-role records")
    )
    with pytest.raises(ValueError, match="natural TUNE"):
        planning.power_dev_records(tmp_path, {"role": "dev", "v13_role": "tune"})


def test_power_residuals_center_on_the_proposed_group_sizes():
    import numpy as np

    from milai_lab.runners.memory_control_confirmation import _transported_group_centers

    # With oversized target groups, only the largest measured group is a nearest donor.
    values = np.repeat(
        np.array([[0.0, 10.0, 20.0], [2.0, 24.0, 20.0], [8.0, 31.0, 20.0]])[:, None, :], 3, axis=1
    )
    sizes, target = np.array([1, 2, 4]), np.array([10, 20])
    donors, (q, c), support = _transported_group_centers(
        values, sizes, target, paired_source=False, donor_strategy="nearest_size"
    )
    assert all(d.tolist() == [2] for d in donors)
    assert q == 8 and c == 11 and support["distinct_donors"] == 1
    assert support["groups_outside_observed_range"] == 2
    assert support["expected_residual_using_raw_dev_center_points"] > 2
    assert support["expected_centered_quality_residual_points"] == 0
    _, centers, alternative = _transported_group_centers(
        values, sizes, target, paired_source=False, donor_strategy="within_source"
    )
    assert centers == pytest.approx((10 / 3, 5 / 3))
    assert alternative["distinct_donors"] == 3
    assert alternative["expected_centered_quality_residual_points"] == pytest.approx(0)


def test_registration_never_uses_single_donor_power_to_choose_a_small_budget(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "tools"))
    from confirm_memory_control_v13 import registration_power_projection

    model = dict(
        donor_transport={"single_donor_sources": ["personamem_v2"]},
        source_groups_used={"personamem_v2": 2},
        source_groups_available={"personamem_v2": 2},
        quality_power_at_minimum_effect=1.0,
        conservative_dev_design={"seed_quality_delta_points": [2.0] * 3},
        scenarios=[{"joint_pass_probability": 1.0}],
        cost_field="total_local_gpu_seconds",
    )
    out = registration_power_projection(model, True)
    assert out["superiority_power_at_mde"] is None
    assert out["joint_engineering_power_at_zero_quality_loss_20pct_true_savings"] is None
    assert (
        out["conditional_superiority_power_at_mde"]
        == out["conditional_joint_engineering_power"]
        == 1
    )
    supported = registration_power_projection(
        dict(model, donor_transport={"single_donor_sources": []}), False
    )
    assert supported["superiority_power_at_mde"] == 1
    assert supported["joint_engineering_power_at_zero_quality_loss_20pct_true_savings"] is None


def test_tune_common_support_preserves_task_and_reader_roster_fields():
    from milai_lab.runners.memory_control_confirmation import same_tune_allocation

    roster = dict(
        role="dev",
        v13_role="tune",
        seed=11,
        material_budget=2048,
        arms=[],
        tasks=[dict(task_id=1, dataset="qasper", native_group="paper")],
    )
    mixed = dict(
        roster,
        arms=[dict(name="DQ"), dict(name="PQ-A")],
        v13_dispatch=dict(
            protocol="native_task_windows_balanced_order_v1",
            base_arms=["PQ-A", "DQ"],
            order_seed=3,
            window_tasks=16,
        ),
    )
    assert same_tune_allocation(roster, mixed)
    assert not same_tune_allocation(roster, dict(mixed, tasks=[]))
    assert not same_tune_allocation(roster, dict(mixed, seed=47))
    assert not same_tune_allocation(roster, dict(mixed, role="confirm"))
    assert not same_tune_allocation(roster, dict(mixed, arms=[dict(name="other")]))


def test_r1_training_point_uses_whole_cohort_input_and_handles_partial_metering(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "tools"))
    from finalize_memory_control_v13_r1 import rank_training_points

    first = dict(method="A", feedback=6000, quality_lower_points=29.0, reader_input_tokens=900)
    next_point = dict(first, feedback=12000, quality_lower_points=28.0, reader_input_tokens=800)
    lower = dict(first, feedback=24000, quality_lower_points=27.99, reader_input_tokens=300)
    assert rank_training_points([first, next_point, lower], 1.0) == next_point
    assert rank_training_points([first, dict(next_point, reader_input_tokens=None)], 1.0) == first
    assert rank_training_points([dict(first, feedback=24000), first], 1.0) == first


@pytest.mark.parametrize("feedback", [6000, 12000, 24000])
def test_r1_fit_repeat_uses_the_selected_common_training_budget(tmp_path, monkeypatch, feedback):
    from types import SimpleNamespace

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "tools"))
    import finalize_memory_control_v13_r1 as fin

    scope = tmp_path / f"r1/final-{feedback}"
    methods = ("DQ", "PQ-A")
    families = {
        m: dict(dev_runs=[str(tmp_path / m)], arms=[dict(name=m, utility_lambda=0.1)])
        for m in (*methods, "B1")
    }
    fin.publish(
        scope / "frozen-candidates.json",
        dict(final="DQ", same_backbone="PQ-A", practical="B1", families=families),
    )
    fin.publish(
        tmp_path / "rosters/tune-2048.json", dict(tasks=[dict(dataset="qasper", native_group="p")])
    )
    monkeypatch.setattr(fin, "evidence_fit", lambda root, initial, seed: root / f"s1-{seed}")
    monkeypatch.setattr(fin, "validate_dev_family", lambda *a, **kw: {})
    stages, arms = [], {}

    def fit(_, *args):
        assert "--frozen-data" in args and "--refit-only" in args
        stages.append((args[args.index("--fit-seed") + 1], args[args.index("--until") + 1]))

    def deploy(folder, roster, selected, seed):
        arms.update(selected)
        return {name: folder / name for name in selected}

    monkeypatch.setattr(fin, "invoke", fit)
    monkeypatch.setattr(fin, "dispatch_development", deploy)
    fin.repeat_selected(
        SimpleNamespace(root=tmp_path, point=feedback, repeat_task_cap=605, data=tmp_path), scope
    )
    assert stages == [(seed, n) for seed in (29, 47) for n in (6000, 12000, 24000) if n <= feedback]
    for arm in arms.values():
        method = arm["name"].split("-f")[0]
        prefix = "" if feedback == 6000 else "r1-"
        assert (
            Path(arm["checkpoint"]).parent.name == f"{prefix}a11-f{arm['seed']}-{method}-{feedback}"
        )
        assert arm["utility_lambda"] == 0.1
    assert len(arms) == 4


def test_r1_transfers_rotate_budgets_and_levels_without_rebuying_anchor(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "tools"))
    import finalize_memory_control_v13_r1 as fin
    import report_memory_control_v13_deployment as report
    from milai_lab.scorers import memory_control_episode_metrics as metrics

    scope = tmp_path / "r1/final-12000"
    cohorts = {}
    for b in (2048, 1024, 512):
        cohorts[b] = dict(role="dev", v13_role="curve", material_budget=b, tasks=[{"task_id": 1}])
        fin.publish(tmp_path / f"rosters/curve-{b}.json", cohorts[b])
    arms = {
        "PQ-A": dict(name="active-at-0.2", policy="pretrained_checkpoint", utility_lambda=0.2),
        "B1": dict(name="rule-4", policy="B1", reads=4),
    }
    protocols = {tmp_path / m: dict(population=cohorts[2048], arm=arm) for m, arm in arms.items()}
    families = {
        m: dict(arms=[a], selection_basis={"run": str(tmp_path / m)}) for m, a in arms.items()
    }
    fin.publish(
        scope / "frozen-candidates.json", dict(final="PQ-A", practical="B1", families=families)
    )
    calls = []

    def dispatch(suite, roster, policies, seed):
        paths = {name: suite / name for name in policies}
        calls.append((roster["material_budget"], set(policies)))
        for name, arm in policies.items():
            protocols[paths[name]] = dict(population=roster, arm=arm)
        return paths

    def budget_metric(base, held, a, b, **kwargs):
        assert base["population"]["material_budget"] == 2048 and held["population"][
            "material_budget"
        ] in (512, 1024)
        assert base["arm"] == held["arm"]
        return {"budget": held["population"]["material_budget"]}

    def level_metric(base, held, a, b, **kwargs):
        assert base["arm"] == arms["PQ-A"] and held["arm"] == dict(
            base["arm"], precision=held["arm"]["precision"]
        )
        return {"precision": held["arm"]["precision"]}

    monkeypatch.setattr(fin, "dispatch_development", dispatch)
    monkeypatch.setattr(metrics, "input_result", lambda path: (protocols[path], {}))
    monkeypatch.setattr(
        metrics,
        "select_dev_records",
        lambda proto, packets, roster: (dict(proto, population=roster), packets),
    )
    monkeypatch.setattr(metrics, "paired_budget_response_metrics", budget_metric)
    monkeypatch.setattr(metrics, "paired_level_response_metrics", level_metric)
    monkeypatch.setattr(metrics, "cold_level_coverage", lambda *args: {"tasks_by_source": {}})
    monkeypatch.setattr(report, "summarize_run", lambda path: {"path": str(path)})
    monkeypatch.setattr(report, "paired_dev_contrast", lambda *_: {})
    fin.transfers(SimpleNamespace(root=tmp_path), scope)
    assert calls == [
        (1024, {"rule-4", "active-at-0.2"}),
        (512, {"rule-4", "active-at-0.2"}),
        (2048, {"R2", "R3_only", "lowest_available", "highest_available"}),
    ]
    assert fin.json_file(scope / "transfer/design.json")["additional_reader_cap"] == 8
    assert set(fin.json_file(scope / "transfer/results.json")["paired_fixed_levels"]) == {
        "R3_only_minus_R2",
        "highest_available_minus_lowest_available",
    }


def test_r2_native_group_exclusion_precedes_fresh_labels(tmp_path, native_fixture):
    tool, pop, _, _ = native_fixture
    fresh, role, packet = fresh_fixture(tool, tmp_path, pop)
    cap = tool.checked_capacity(
        fresh, role, packet, None, 11, excluded_groups={("qasper", "fresh-a")}
    )
    assert [g["native_group"] for g in cap["selected_groups"]["qasper"]] == ["fresh-b"]
    with pytest.raises(ValueError, match="lacks a native source"):
        tool.checked_capacity(
            fresh,
            role,
            packet,
            None,
            11,
            excluded_groups={("qasper", "fresh-a"), ("qasper", "fresh-b")},
        )


def test_r2_two_quality_comparisons_require_measured_input_match(tmp_path, native_fixture):
    tool, pop, _, _ = native_fixture
    args = SimpleNamespace(registration=tmp_path, runs=tmp_path, output=tmp_path / "result.json")
    reg = tool.read(tmp_path / "registration.json")
    reg.update(
        experiment="memory_control_v13_r2",
        input_tolerance=0.05,
        primary_definitions={"same_backbone": "quality", "practical": "quality"},
    )
    tool.save(tmp_path / "registration.json", reg)
    for arm in pop["arms"]:
        for path in (tmp_path / arm["name"] / "episodes").glob("*.json"):
            row = tool.read(path)
            row["costs"]["reader_input_tokens"] = 100
            tool.save(path, row)
    tool.readout(args)
    result = tool.read(args.output)
    assert result["findings"] == {"same_backbone": "supported", "practical": "supported"}
    for path in (tmp_path / "fixed/episodes").glob("*.json"):
        row = tool.read(path)
        row["costs"]["reader_input_tokens"] = 50
        tool.save(path, row)
    tool.readout(args)
    assert set(tool.read(args.output)["findings"].values()) == {
        "outside_registered_input_tolerance"
    }
