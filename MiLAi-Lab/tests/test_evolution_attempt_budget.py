"""Physical-attempt budget invariants; fixtures are not actual Reader receipts."""
import importlib.util
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

FILE = Path(__file__).resolve().parents[1] / "src/milai_lab/runners/evolution_attempt_budget.py"
SPEC = importlib.util.spec_from_file_location("attempt_budget", FILE)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class BudgetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "budget.sqlite"

    def tearDown(self):
        self.tmp.cleanup()

    def test_recovery_does_not_reset_or_reauthorize(self):
        first = MODULE.AttemptBudget(self.path, 2, {"startup": 2})
        self.assertTrue(first.reserve_bundle("pair", ["a", "b"], "startup", {"task": 1}))
        resumed = MODULE.AttemptBudget(self.path, 2, {"startup": 2})
        self.assertFalse(resumed.reserve_bundle("pair", ["a", "b"], "startup", {"task": 1}))
        with self.assertRaises(MODULE.BudgetExhausted):
            resumed.reserve_bundle("another", ["c"], "startup", {})
        self.assertEqual(resumed.summary()["reservations"], 2)

    def test_whole_pair_atomicity(self):
        budget = MODULE.AttemptBudget(self.path, 3, {"startup": 3})
        budget.reserve_bundle("first", ["a", "b"], "startup", {})
        with self.assertRaises(MODULE.BudgetExhausted):
            budget.reserve_bundle("second", ["c", "d"], "startup", {})
        self.assertEqual(budget.summary()["reservations"], 2)

    def test_concurrent_writers_do_not_overspend(self):
        budget = MODULE.AttemptBudget(self.path, 10, {"startup": 10})
        def reserve(i):
            try:
                return budget.reserve_bundle(str(i), [str(i)], "startup", {})
            except MODULE.BudgetExhausted:
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(reserve, range(32)))
        self.assertEqual(sum(results), 10)
        self.assertEqual(budget.summary()["reservations"], 10)

    def test_cap_cannot_be_raised_on_resume(self):
        MODULE.AttemptBudget(self.path, 2, {"startup": 2})
        with self.assertRaises(ValueError):
            MODULE.AttemptBudget(self.path, 20, {"startup": 20})

    def test_unknown_and_failed_attempts_stay_charged(self):
        budget = MODULE.AttemptBudget(self.path, 2, {"startup": 2})
        budget.reserve_bundle("first", ["a"], "startup", {})
        budget.close("a", status="failed")
        budget.reserve_bundle("retry", ["b"], "startup", {})
        with self.assertRaises(MODULE.BudgetExhausted):
            budget.reserve_bundle("third", ["c"], "startup", {})
        with self.assertRaises(ValueError):
            budget.close("b", status="unknown")

    def test_mutable_copies_cannot_raise_persistent_caps(self):
        caps = {"startup": 2}
        budget = MODULE.AttemptBudget(self.path, 2, caps)
        caps["startup"] = 100
        self.assertEqual(budget.contract["tier_caps"]["startup"], 2)
        budget.contract["tier_caps"]["startup"] = 100
        budget.contract["tier_caps"]["invented"] = 100
        budget.contract["total_cap"] = 100
        budget.reserve_bundle("pair", ["a", "b"], "startup", {})
        with self.assertRaises(MODULE.BudgetExhausted):
            budget.reserve_bundle("extra", ["c"], "startup", {})
        with self.assertRaises(ValueError):
            budget.reserve_bundle("new-tier", ["d"], "invented", {})
        summary = budget.summary()
        self.assertEqual(summary["contract"], {"total_cap": 2, "tier_caps": {"startup": 2}})
        summary["contract"]["total_cap"] = 200
        self.assertEqual(budget.summary()["contract"]["total_cap"], 2)

    def test_relative_path_stays_bound_after_working_directory_changes(self):
        first = self.path.parent / "first"
        second = self.path.parent / "second"
        first.mkdir()
        second.mkdir()
        with chdir(first):
            budget = MODULE.AttemptBudget("budget.sqlite", 1, {"startup": 1})
            budget.reserve_bundle("one", ["a"], "startup", {})
        with chdir(second):
            self.assertFalse(budget.reserve_bundle("one", ["a"], "startup", {}))
            with self.assertRaises(MODULE.BudgetExhausted):
                budget.reserve_bundle("two", ["b"], "startup", {})
            self.assertEqual(budget.summary()["reservations"], 1)
        self.assertFalse((second / "budget.sqlite").exists())

    def test_empty_tiers_do_not_silently_enable_default_budget(self):
        with self.assertRaises(ValueError):
            MODULE.AttemptBudget(self.path, 2, {})

    def test_connections_are_closed_after_every_operation(self):
        connect = MODULE.AttemptBudget._connect
        opened = []

        def tracked(instance):
            db = connect(instance)
            opened.append(db)
            return db

        with patch.object(MODULE.AttemptBudget, "_connect", tracked):
            budget = MODULE.AttemptBudget(self.path, 1, {"startup": 1})
            budget.reserve_bundle("one", ["a"], "startup", {})
            budget.close("a", status="returned", provider_response_id="fixture-provider-id")
            budget.summary()
        self.assertEqual(len(opened), 4)
        for db in opened:
            with self.assertRaises(sqlite3.ProgrammingError):
                db.execute("SELECT 1")


if __name__ == "__main__":
    unittest.main()
