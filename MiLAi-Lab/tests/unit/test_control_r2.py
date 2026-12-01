import pytest

torch = pytest.importorskip("torch")

from milai_lab.methods.pretrained_control import (  # noqa: E402
    current_delivery_index,
    quality_advantage,
)
from milai_lab.methods.pretrained_objective import r2_batch_terms, r2_root_terms  # noqa: E402


def row(quality, cost):
    return dict(
        anchor=1,
        read=[True, False, False],
        pair_action=0,
        quality=quality,
        cost=cost,
        unit="paired",
        group="group",
        source="qasper",
    )


def test_matching_quality_cost_masks_and_cross_gradients():
    from torch import zeros

    left = row([1.0, 0.0, None], [None, None, None])
    right = row([0.0, 1.0, None], [0.0, 1912.0, None])
    zs = [zeros(3, 4, requires_grad=True) for _ in range(2)]
    fs = [zeros(3, 4, requires_grad=True) for _ in range(2)]
    terms = r2_batch_terms(
        [left, right],
        list(zip(zs, fs, strict=True)),
        "signed_advantage",
        {"qasper/group": 1.0},
        11,
        1912,
    )
    assert terms["advantage"].item() == pytest.approx(0.5)
    assert terms["cross"].item() == pytest.approx(0.75)
    g, h = torch.autograd.grad(terms["cross"], zs)
    assert g[0].sum() < 0 < h[0].sum()
    assert not g[1:].any() and not h[1:].any()
    left["quality"][1] = None
    left["cost"][0] = 1912
    local, pair = r2_root_terms(left, zs[0], fs[0], "signed_advantage", [1] * 4, 1912)
    assert pair is None
    assert local["cost"].item() == pytest.approx(0.5)
    assert all(local[k].item() == 0 for k in ("value", "reconstruction", "advantage"))
    assert (
        r2_batch_terms(
            [left, right],
            list(zip(zs, fs, strict=True)),
            "signed_advantage",
            {"qasper/group": 1.0},
            11,
            1912,
        )["cross"].item()
        == 0
    )


def test_delivery_options_and_signed_incremental_cost():
    from types import SimpleNamespace

    from milai_lab.methods.control_numeric import ACTION_FIELDS, NUMERIC_SCHEMA, STATE_WIDTH, masked
    from milai_lab.methods.pretrained_control import PretrainedControl

    actions = [
        dict(kind="READ", parameters={"index": 0}),
        dict(kind="HANDOFF", parameters={}),
        dict(kind="HANDOFF", parameters={"delivery_indices": [1]}),
    ]
    a = current_delivery_index(actions)
    q = torch.tensor([[0.7], [0.2], [0.6]])
    f = torch.tensor([[0.10], [0.90], [0.70]])
    for sem, expected in (
        ("absolute_anchor", [0.5, 0.0, 0.4]),
        ("signed_advantage", [0.4, 0.0, 0.2]),
    ):
        torch.testing.assert_close(quality_advantage(q, a, sem)[:, 0], torch.tensor(expected))
        features = [None] * len(ACTION_FIELDS)
        features[ACTION_FIELDS.index("incremental_tokens")] = 191.2 / 2048
        features[ACTION_FIELDS.index("cost_exact")] = 1.0
        online = dict(
            actions=actions,
            control_numeric=dict(
                schema=NUMERIC_SCHEMA, state=[0.0] * STATE_WIDTH, actions=[masked(features)] * 3
            ),
        )
        v = PretrainedControl.net_from_scores(
            SimpleNamespace(quality_semantics=sem, cost_scale=1912), online, q, f, 0.1
        )[:, 0]
        torch.testing.assert_close(v, torch.tensor(expected) + torch.tensor([0.07, 0.0, 0.02]))


def test_pair_sampler_preserves_final_batch_and_group_weights():
    from milai_lab.runners.control_r2_fit import batches, root_weights

    rows = []
    for i in range(39):
        rows.append(
            dict(
                task=i // 2 if i < 20 else i,
                root=str(i),
                source="qasper",
                group=str(i // 2),
                unit=str(i // 2) if i < 20 else None,
                pair_action=0,
                ids=["read"],
                levels=[1],
                candidate_view=0,
            )
        )
    batches_ = batches(rows, 11)
    assert [len(b) for b in batches_] == [32, 7]
    assert {r["root"] for b in batches_ for r in b} == {r["root"] for r in rows}
    weights = root_weights(rows)
    assert sum(weights["qasper/" + r["group"]] for r in rows) == pytest.approx(39 * 0.3)
    for b in batches_:
        assert all(sum(r["unit"] == u for r in b) == 2 for u in {r["unit"] for r in b} if u)


def test_paired_workers_inherit_only_the_live_fit_lock(tmp_path):
    from milai_lab.runners.v13_phase import activate, phase_unit

    phase = tmp_path / "phase"
    activate(tmp_path, ["fit"], reason="bounded pair", serial=True)
    with phase_unit(phase, "fit") as inherited:
        with phase_unit(phase, "fit", inherited_fit_fd=inherited) as child:
            assert child == inherited
        with (tmp_path / "unrelated").open("w") as unrelated:
            with pytest.raises(ValueError, match="Invalid inherited"):
                with phase_unit(phase, "fit", inherited_fit_fd=unrelated.fileno()):
                    pytest.fail("Wrong file descriptor entered a fit window")


def test_generic_phrase_index_and_original_span_diversity():
    from types import SimpleNamespace

    from milai_lab.methods.control_candidate_retrieval import diverse_prefix, phrase_index_text

    text = phrase_index_text("Alex met Mei on 2020-05-12.")
    assert "p_alex_met" in text.split() and "n_2020-05-12" in text.split()
    pool = SimpleNamespace(
        views={
            8: SimpleNamespace(ranges=[(4, 0, 100)]),
            7: SimpleNamespace(ranges=[(4, 5, 95)]),
            5: SimpleNamespace(ranges=[(4, 100, 150)]),
            3: SimpleNamespace(ranges=[(1, 0, 100)]),
        }
    )
    assert diverse_prefix(pool, [8, 7, 5, 3], 3) == [8, 5, 3]
    assert diverse_prefix(pool, [8, 7, 5, 3], 4) == [8, 5, 3, 7]


def test_legacy_history_restored_and_conflicting_prefix_rejected():
    from milai_lab.runners.pretrained_control_train import restore_terminal_history

    row = dict(task_id=7, root_state_id="7_search-read_2", online={"observation": {}})
    assert restore_terminal_history(row)["online"]["observation"]["action_history"] == [
        "search",
        "read_2",
    ]
    row["online"]["observation"]["action_history"] = ["search", "read_1"]
    with pytest.raises(ValueError, match="actual root prefix"):
        restore_terminal_history(row)


def test_fresh_public_task_preserves_frozen_options_and_rejects_missing_row():
    import sqlite3

    from milai_lab.datasets.memory_control_reader_task import released_reader_task
    from milai_lab.methods.memory_control_dataset import MemoryControlDataset

    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    try:
        db.execute(
            "CREATE TABLE public_reader_tasks(task_id INTEGER,options TEXT,invalid_reason TEXT)"
        )
        db.execute("INSERT INTO public_reader_tasks VALUES(?, ?, NULL)", (7, '["first","second"]'))
        dataset = MemoryControlDataset.__new__(MemoryControlDataset)
        dataset.revision = {"option_seed": 11}
        dataset.control_release = {"released": True}
        dataset.confirm_only = True
        row = {"dataset": "personamem_v2", "query": "choose", "experiment_role": "confirm"}
        output = dataset.public_reader_task(db, row, 7, annotation={"correct_answer": "different"})
        assert output == released_reader_task(db, row["dataset"], row["query"], 7)
        assert output.options == ("first", "second")
        with pytest.raises(ValueError, match="missing"):
            dataset.public_reader_task(db, row, 8)
    finally:
        db.close()
