"""Tests of mathematical contracts; no external data or Reader calls."""
from pathlib import Path
import json
import sys
import unittest

import numpy as np

LAB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB_ROOT / "src"))
sys.path.insert(0, str(LAB_ROOT / "tools"))
from milai_lab.methods.terminal_policy_projection import categorical_kl, project_local_policy, project_policy
from verify_terminal_policy_projection import direct_loss_gradient, projection_loss_gradient, softmax, one_seed


class ProjectionContractTests(unittest.TestCase):
    def test_partial_panel_preserves_outside_and_mass(self):
        p = np.array([0.1, 0.2, 0.3, 0.4])
        r = project_policy(p, [0.9, np.nan, 0.2, np.nan], [0, 2])
        np.testing.assert_array_equal(r.target[[1, 3]], p[[1, 3]])
        self.assertAlmostEqual(float(r.target[[0, 2]].sum()), 0.4)
        conditional = categorical_kl(r.target[[0, 2]] / 0.4, p[[0, 2]] / 0.4)
        self.assertAlmostEqual(r.kl, 0.4 * conditional, places=12)

    def test_zero_or_constant_utility_is_zero_step(self):
        p = [0.2, 0.3, 0.5]
        for q in ([0, 0, 0], [5, 5, 5]):
            r = project_policy(p, q, [0, 1, 2])
            np.testing.assert_array_equal(r.target, p)
            self.assertEqual(r.kl, 0.0)

    def test_equal_terminal_utility_preserves_conditional_odds(self):
        p = [0.1, 0.3, 0.2, 0.4]
        r = project_policy(p, [0.8, 0.8, 0.1, 0.3], [0, 1, 2, 3])
        self.assertAlmostEqual(r.target[0] / r.target[1], p[0] / p[1], places=12)

    def test_cost_difference_only_tilts_alias_odds(self):
        p = [0.1, 0.3, 0.6]
        r = project_policy(p, [0.78, 0.75, 0.1], [0, 1, 2])
        expected = p[0] / p[1] * np.exp(0.03 / r.eta)
        self.assertAlmostEqual(r.target[0] / r.target[1], expected, places=12)

    def test_tiny_gap_does_not_saturate_hard_kl_cap(self):
        r = project_policy([0.5, 0.5], [0.0, 1e-6], [0, 1])
        self.assertEqual(r.eta, 0.05)
        self.assertLess(r.kl, 1e-8)
        self.assertGreater(r.predicted_gain, 0)

    def test_large_gap_hits_cap_and_improves_measured_objective(self):
        r = project_policy([0.5, 0.5], [0, 1], [0, 1])
        self.assertLessEqual(r.kl, 0.02 + 1e-12)
        self.assertAlmostEqual(r.kl, 0.02, places=9)
        self.assertGreaterEqual(r.predicted_gain, 0.05 * r.kl - 1e-12)

    def test_single_action_and_zero_cap(self):
        np.testing.assert_array_equal(project_policy([1], [8], [0]).target, [1])
        np.testing.assert_array_equal(project_policy([0.2, 0.8], [0, 1], [0, 1], kl_cap=0).target, [0.2, 0.8])
        adapter = project_local_policy([0.2, 0.8], {0: 0, 1: 1}, kl_cap=0)
        self.assertTrue(adapter["eta_is_infinite"])
        json.dumps(adapter, allow_nan=False)

    def test_empty_panel_and_zero_reference_support(self):
        r = project_local_policy([0.2, 0.8], {})
        self.assertEqual(r["target"], [0.2, 0.8])
        r = project_policy([0, 0.4, 0.6], [1e5, 0.8, 0.1], [0, 1, 2])
        self.assertEqual(r.target[0], 0)
        self.assertAlmostEqual(float(r.target.sum()), 1)

    def test_shift_invariance_and_json_adapter(self):
        a = project_local_policy([0.2, 0.3, 0.5], {"0": 0.9, "2": 0.2})
        b = project_local_policy([0.2, 0.3, 0.5], {0: 2.9, 2: 2.2})
        np.testing.assert_allclose(a["target"], b["target"], atol=1e-12, rtol=0)
        self.assertEqual(a["selected"], [0, 2])

    def test_invalid_inputs_fail_instead_of_fabricating_feedback(self):
        for args in (([0.2, 0.2], [0, 1], [0, 1]),
                     ([0.5, 0.5], [0, np.nan], [0, 1]),
                     ([0.5, 0.5], [0, 1], [2]),
                     ([0.5, 0.5], [0, 1], [True])):
            with self.assertRaises(ValueError):
                project_policy(*args)
        with self.assertRaises(ValueError):
            project_local_policy([0.5, 0.5], {"bad": 1})

    def test_two_action_solution_agrees_with_feasible_grid(self):
        p = np.array([0.3, 0.7])
        utility = np.array([0.7, 0.2])
        result = project_policy(p, utility, [0, 1])
        for first in np.linspace(0.001, 0.999, 5000):
            q = np.array([first, 1 - first])
            divergence = categorical_kl(q, p)
            if divergence <= 0.02:
                gain = float(np.dot(q - p, utility)) - 0.05 * divergence
                self.assertLessEqual(gain, result.objective_gain + 1e-9)


class TrainingContractTests(unittest.TestCase):
    def test_analytic_gradients_match_finite_difference(self):
        rng = np.random.default_rng(9)
        x, base, w = rng.normal(size=(5, 4, 3)), rng.normal(size=(5, 4)), rng.normal(size=3) * 0.1
        p, q = softmax(base), softmax(rng.normal(size=(5, 4)))
        estimates = rng.uniform(size=(5, 4))
        for objective in (
            lambda weights: projection_loss_gradient(x, base, weights, q),
            lambda weights: direct_loss_gradient(x, base, weights, p, estimates, 0.05),
        ):
            _, gradient = objective(w)
            numeric = []
            for index in range(3):
                offset = np.zeros(3)
                offset[index] = 1e-6
                numeric.append((objective(w + offset)[0] - objective(w - offset)[0]) / 2e-6)
            np.testing.assert_allclose(gradient, numeric, atol=1e-8, rtol=1e-5)

    def test_real_updates_and_feedback_accounting_on_small_synthetic_run(self):
        result = one_seed(13, train_count=24, test_count=16, steps=12)
        self.assertEqual(result["real_reader_calls"], 0)
        self.assertEqual(result["synthetic_feedback_draws_shared_by_all_measured_arms"], 24 * 16)
        self.assertEqual(result["alias_artifact"]["mean_abs_alias_utility_gap_with_pool"], 0)
        for arm in result["arms"].values():
            self.assertGreater(arm["accepted_updates"], 0)
            self.assertNotEqual(arm["initial_checkpoint_sha256"], arm["checkpoint_sha256"])
            self.assertTrue(np.isfinite(arm["unseen_synthetic_test"]["exact_expected_utility"]))


if __name__ == "__main__":
    unittest.main()
