"""Replayable snapshots over the R2 Host and its public hybrid retrieval."""

from __future__ import annotations

import fcntl
import json
import time
from dataclasses import dataclass, field

from milai_lab.methods.control_candidate_retrieval import HybridFocusRetrieval
from milai_lab.methods.dataset_corpus_runtime import CorpusPool
from milai_lab.runners.control_r2_pool import publish, read
from milai_lab.runners.memory_control_episode import start_cold
from milai_lab.runners.qrag_milai_env import MAX_OPERATIONS


def hybrid_index(project, dataset):
    hybrid = HybridFocusRetrieval(project / "models/gte-multilingual-base", "cpu")
    hybrid.load_public_index(project / "r2/retrieval-focus/public-index", dataset.run_id)
    return hybrid


@dataclass
class HostRoot:
    dataset: object
    db: object
    task: object
    pool: object
    focus: tuple
    setup: dict
    preflight: dict = field(default_factory=dict)
    material_limit: int = 2048

    @classmethod
    def cold(cls, dataset, db, task, hybrid, budget=2048):
        session, costs = start_cold(dataset, db, task, budget, v13=True, retriever=hybrid)
        return cls(
            dataset, db, task, session.pool, tuple(session.focus), costs, material_limit=budget
        )

    @classmethod
    def cached_train(cls, directory, dataset, db, task, hybrid):
        """Reuse an executed public retrieval and retain its original index cost."""
        if task["experiment_role"] != "train" or task["clean_role"] != "train":
            raise ValueError("TRAIN index scope mismatch")
        directory.mkdir(parents=True, exist_ok=True)
        tid = task["id"]
        identity = dict(
            dataset_run=dataset.run_id,
            task=tid,
            root=task["root_id"],
            query=task["query"],
            model=hybrid.model_identity(),
            retrieval="R2 phrase BM25 + normalized GTE CLS / RRF60 / diverse top32 / menu8",
        )
        path = directory / f"{tid}.json"
        with (directory / f"{tid}.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if path.is_file():
                start = time.perf_counter()
                index = read(path)
                if identity != index["identity"]:
                    raise ValueError("TRAIN ranking index belongs to a different task or protocol")
                pool = CorpusPool(db, task["root_id"])
                setup = dict(
                    retrieval_index_record=str(path),
                    retrieval_index_hit=True,
                    cached_pool_lookup_wall_ms=1000 * (time.perf_counter() - start),
                )
                return cls(dataset, db, task, pool, tuple(index["focus"]), setup)
            root = cls.cold(dataset, db, task, hybrid)
            publish(path, dict(identity=identity, focus=root.focus, cold_setup=root.setup))
            return root

    def fork(self, prefix=("search",)):
        if not prefix or prefix[0] != "search" or len(prefix) >= MAX_OPERATIONS:
            raise ValueError("A decision prefix must leave at least one real operation")
        session = self.dataset.start_task(
            self.db, self.task, self.pool, list(self.focus), self.material_limit
        )
        session.state.action_history = []
        session.shared_preflight = self.preflight
        for aid in prefix:
            session.menu(MAX_OPERATIONS)
            menu = session.actions(session.state)
            action = next((a for a in menu if a.id == aid and a.kind != "HANDOFF"), None)
            if action is None or not session.take(action):
                raise ValueError(f"Unavailable prefix action {aid}")
        session.menu(MAX_OPERATIONS)
        menu = session.actions(session.state)
        return session, menu


def public_json(value):
    # JSON also normalizes integer navigation keys in older saved traces.
    return json.loads(json.dumps(value, sort_keys=False))
