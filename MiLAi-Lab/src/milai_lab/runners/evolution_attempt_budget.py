"""Atomic, restart-persistent reservations for physical Reader dispatches.

Integrate reserve_bundle immediately before the provider call. An existing key
never grants permission to dispatch again. Unresolved reservations keep consuming
capacity until reconciled; this conservative counter is distinct from final
measured physical usage. This module does not intercept other HTTP clients.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path


class BudgetExhausted(RuntimeError):
    pass


class AttemptBudget:
    def __init__(self, path, total_cap=32500, tier_caps=None):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        caps = copy.deepcopy({"startup": 7500, "full": 25000} if tier_caps is None else tier_caps)
        if not isinstance(caps, dict) or not caps or any(not isinstance(k, str) or not k for k in caps):
            raise ValueError("Require nonempty named budget tiers")
        if type(total_cap) is not int or total_cap <= 0 or any(type(v) is not int or v <= 0 for v in caps.values()):
            raise ValueError("Caps must be positive integers")
        self.contract = {"total_cap": total_cap, "tier_caps": caps}
        with closing(self._connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS registration (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS attempts (
                    attempt_key TEXT PRIMARY KEY, bundle_key TEXT NOT NULL, tier TEXT NOT NULL,
                    state TEXT NOT NULL, reserved_at REAL NOT NULL, closed_at REAL,
                    provider_response_id TEXT, provenance TEXT NOT NULL
                );
            """)
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM registration WHERE id=1").fetchone()
            if row and json.loads(row[0]) != self.contract:
                raise ValueError("Cannot change a live cumulative Reader budget")
            db.execute("INSERT OR IGNORE INTO registration VALUES (1,?)", (json.dumps(self.contract, sort_keys=True),))

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA busy_timeout=30000")
        return db

    @staticmethod
    def _registered_contract(db):
        row = db.execute("SELECT payload FROM registration WHERE id=1").fetchone()
        if row is None:
            raise ValueError("The persistent Reader budget is not registered")
        return json.loads(row[0])

    def reserve_bundle(self, bundle_key, attempt_keys, tier, provenance):
        """Return True only for a newly reserved whole bundle; False means reconcile.

        Callers must not dispatch if False. Failed retries need distinct attempt
        keys and consume additional capacity. Mu's two members are one atomic
        reservation, so one remaining slot cannot launch half a pair.
        """
        keys = tuple(attempt_keys)
        if not bundle_key or not keys or len(set(keys)) != len(keys) or any(not isinstance(k, str) or not k for k in keys):
            raise ValueError("Require a nonempty bundle and unique nonempty attempt keys")
        encoded = json.dumps(provenance, sort_keys=True, allow_nan=False)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            # Public in-memory copies are informational. Only the registered
            # contract in this same write transaction authorizes new capacity.
            contract = self._registered_contract(db)
            if tier not in contract["tier_caps"]:
                raise ValueError("Unregistered budget tier")
            marks = ",".join("?" for _ in keys)
            old = db.execute(f"SELECT attempt_key,bundle_key,tier,provenance FROM attempts WHERE attempt_key IN ({marks})", keys).fetchall()
            if old:
                if len(old) != len(keys) or any(row[1:] != (bundle_key, tier, encoded) for row in old):
                    raise ValueError("Partial or inconsistent existing reservation; reconcile before dispatch")
                existing = {r[0] for r in db.execute("SELECT attempt_key FROM attempts WHERE bundle_key=?", (bundle_key,))}
                if existing != set(keys):
                    raise ValueError("Bundle membership changed")
                return False
            if db.execute("SELECT 1 FROM attempts WHERE bundle_key=?", (bundle_key,)).fetchone():
                raise ValueError("Existing bundle cannot be assigned new attempt keys")
            total = db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
            used = db.execute("SELECT COUNT(*) FROM attempts WHERE tier=?", (tier,)).fetchone()[0]
            if total + len(keys) > contract["total_cap"] or used + len(keys) > contract["tier_caps"][tier]:
                raise BudgetExhausted(f"Reader attempt budget exhausted: total={total}, tier={used}, requested={len(keys)}")
            db.executemany("INSERT INTO attempts VALUES (?,?,?,?,?,NULL,NULL,?)",
                           [(k, bundle_key, tier, "reserved", time.time(), encoded) for k in keys])
            return True

    def close(self, key, *, status, provider_response_id=None):
        if status not in {"returned", "failed"}:
            raise ValueError("Unknown dispatches remain reserved until reconciled")
        if status == "returned" and not provider_response_id:
            raise ValueError("Returned dispatch needs its actual provider response ID")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state,provider_response_id FROM attempts WHERE attempt_key=?", (key,)).fetchone()
            if row is None:
                raise ValueError("No reservation exists for the dispatch")
            if row[0] != "reserved":
                if row != (status, provider_response_id):
                    raise ValueError("Closed attempt cannot be overwritten")
                return
            if provider_response_id and db.execute("SELECT 1 FROM attempts WHERE provider_response_id=?", (provider_response_id,)).fetchone():
                raise ValueError("Provider response ID already closed another physical attempt")
            db.execute("UPDATE attempts SET state=?,closed_at=?,provider_response_id=? WHERE attempt_key=?",
                       (status, time.time(), provider_response_id, key))

    def summary(self):
        with closing(self._connect()) as db, db:
            contract = self._registered_contract(db)
            groups = db.execute("SELECT tier,state,COUNT(*) FROM attempts GROUP BY tier,state").fetchall()
        return {"contract": contract, "reservations": sum(n for _, _, n in groups),
                "counts": [{"tier": tier, "state": state, "count": count} for tier, state, count in groups],
                "note": "Reserved unknowns consume capacity; reservation count is not a measured physical request count."}
