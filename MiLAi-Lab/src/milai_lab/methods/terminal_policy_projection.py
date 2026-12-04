"""Measured-panel policy projection, independent of PyTorch and the Reader.

This is a finite-action MPO/REPS-style operator, not a new RL theorem. It
maximizes measured expected utility minus beta * KL(q || p), with an additional
KL cap, while preserving p exactly outside the measured panel and preserving
the panel's total probability. No utility is imputed to unmeasured actions.
The improvement guarantee applies to the supplied utilities, not their unknown
true values or a subsequently fitted neural policy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np


@dataclass(frozen=True)
class ProjectionResult:
    target: np.ndarray
    eta: float
    kl: float
    selected: tuple[int, ...]
    panel_mass: float
    predicted_gain: float
    objective_gain: float


def categorical_kl(q: Sequence[float], p: Sequence[float]) -> float:
    """KL(q || p), including the zero-support convention."""
    qv, pv = np.asarray(q, dtype=np.float64), np.asarray(p, dtype=np.float64)
    if qv.shape != pv.shape or qv.ndim != 1:
        raise ValueError("KL expects equally sized one-dimensional arrays")
    if np.any(~np.isfinite(qv)) or np.any(~np.isfinite(pv)):
        raise ValueError("KL probabilities must be finite")
    if np.any(qv < 0) or np.any(pv < 0):
        raise ValueError("KL probabilities must be nonnegative")
    positive = qv > 0
    if np.any(pv[positive] == 0):
        return float("inf")
    value = float(np.sum(qv[positive] * (np.log(qv[positive]) - np.log(pv[positive]))))
    return max(0.0, value)  # cancellation at q == p can be slightly negative


def project_policy(
    reference_prob: Sequence[float],
    utilities: Sequence[float],
    selected: Sequence[int],
    *,
    beta: float = 0.05,
    kl_cap: float = 0.02,
    tolerance: float = 1e-12,
) -> ProjectionResult:
    """Return the exact measured-panel optimum up to scalar solve tolerance.

    ``utilities`` has one slot per legal action; unselected slots may be NaN.
    Selected actions with zero reference mass remain zero. The full-menu KL is
    panel_mass * conditional_panel_KL, not conditional_panel_KL alone.
    """
    p = np.asarray(reference_prob, dtype=np.float64).copy()
    values = np.asarray(utilities, dtype=np.float64)
    if p.ndim != 1 or p.size == 0 or values.shape != p.shape:
        raise ValueError("reference and utility must have equal nonempty 1D shape")
    if np.any(~np.isfinite(p)) or np.any(p < 0):
        raise ValueError("reference probabilities must be finite and nonnegative")
    if not np.isclose(float(p.sum()), 1.0, rtol=0.0, atol=1e-10):
        raise ValueError("reference probabilities must sum to one")
    if not np.isfinite(beta) or beta <= 0:
        raise ValueError("beta must be finite and positive")
    if not np.isfinite(kl_cap) or kl_cap < 0:
        raise ValueError("kl_cap must be finite and nonnegative")
    if tolerance <= 0 or not np.isfinite(tolerance):
        raise ValueError("tolerance must be finite and positive")
    raw_indices = list(selected)
    if any(isinstance(i, (bool, np.bool_)) or not isinstance(i, (int, np.integer)) for i in raw_indices):
        raise ValueError("selected must contain integer action indices")
    indices = tuple(sorted(set(int(i) for i in raw_indices)))
    if any(i < 0 or i >= p.size for i in indices):
        raise ValueError("selected action index out of range")
    ix = np.asarray(indices, dtype=np.int64)
    if np.any(~np.isfinite(values[ix])):
        raise ValueError("measured utilities must be finite")
    mass = float(p[ix].sum())
    positive = ix[p[ix] > 0]

    def finish(target: np.ndarray, eta: float) -> ProjectionResult:
        divergence = categorical_kl(target, p)
        gain = float(np.dot(target[ix] - p[ix], values[ix]))
        return ProjectionResult(target, float(eta), divergence, indices, mass,
                                gain, gain - beta * divergence)

    if positive.size < 2 or mass == 0 or np.ptp(values[positive]) == 0:
        return finish(p.copy(), beta)
    if kl_cap == 0:
        return finish(p.copy(), float("inf"))

    centered = values[positive] - np.max(values[positive])
    log_prior = np.log(p[positive])

    def at_temperature(eta: float) -> np.ndarray:
        logits = log_prior + centered / eta
        weights = np.exp(logits - np.max(logits))
        result = p.copy()
        result[positive] = mass * weights / weights.sum()
        return result

    target = at_temperature(beta)
    if categorical_kl(target, p) <= kl_cap:
        return finish(target, beta)
    low, high = beta, beta * 2.0
    while categorical_kl(at_temperature(high), p) > kl_cap:
        high *= 2.0
        if not np.isfinite(high):
            raise FloatingPointError("failed to bracket the KL temperature")
    for _ in range(100):
        mid = (low + high) / 2.0
        if categorical_kl(at_temperature(mid), p) > kl_cap:
            low = mid
        else:
            high = mid
        if high - low <= tolerance * max(1.0, high):
            break
    return finish(at_temperature(high), high)


def project_local_policy(
    reference_prob: Sequence[float],
    utilities: Mapping[int, float],
    beta: float = 0.05,
    kl_cap: float = 0.02,
) -> dict:
    """JSON-compatible adapter for R3/R4 measured-outcome records.

    Mapping keys are integer action indices (JSON decimal strings are accepted).
    Missing or invalid outcomes must be filtered by the caller, never assigned
    zero. An empty measured panel produces the unchanged reference policy.
    """
    full = np.full(len(reference_prob), np.nan, dtype=np.float64)
    selected: list[int] = []
    for key, value in utilities.items():
        if isinstance(key, (bool, np.bool_)):
            raise ValueError("boolean action indices are invalid")
        if isinstance(key, str):
            if not key.isdigit():
                raise ValueError("string action indices must be decimal integers")
            index = int(key)
        elif isinstance(key, (int, np.integer)):
            index = int(key)
        else:
            raise ValueError("action indices must be integers")
        if index < 0 or index >= len(reference_prob):
            raise ValueError("measured action index out of range")
        if index in selected:
            raise ValueError("duplicate action after integer conversion")
        full[index] = float(value)
        selected.append(index)
    result = project_policy(reference_prob, full, selected, beta=beta, kl_cap=kl_cap)
    return {
        "target": result.target.tolist(),
        "eta": result.eta if np.isfinite(result.eta) else None,
        "eta_is_infinite": not np.isfinite(result.eta), "kl": result.kl,
        "selected": list(result.selected), "panel_mass": result.panel_mass,
        "predicted_gain": result.predicted_gain,
        "objective_gain": result.objective_gain,
    }
