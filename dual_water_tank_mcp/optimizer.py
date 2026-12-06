from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from .data_io import downsample_xy
from .model import Direction, ElectrodeCurve, rmse


@dataclass(frozen=True)
class Bounds:
    lower: np.ndarray
    upper: np.ndarray

    def as_dict(self) -> dict[str, list[float]]:
        return {
            "lower": [float(v) for v in self.lower],
            "upper": [float(v) for v in self.upper],
            "parameters": ["y0", "Cp", "x0", "Cn", "R"],
        }


@dataclass(frozen=True)
class FitConfig:
    population_size: int = 300
    generations: int = 60
    seed: int | None = 42
    max_points: int = 2500
    capacity_lower_factor: float = 0.75
    capacity_upper_factor: float = 1.15
    r_upper: float = 5e-3
    penalty_weight: float = 0.0
    refine_rounds: int = 24
    endpoint_candidates: int = 6000
    endpoint_refine_rounds: int = 80


def adaptive_bounds(
    direction: Direction,
    capacity_span: float,
    cathode: ElectrodeCurve,
    anode: ElectrodeCurve,
    capacity_lower_factor: float = 0.75,
    capacity_upper_factor: float = 1.15,
    r_upper: float = 5e-3,
    capacity_bounds: tuple[float, float] | None = None,
    explicit_lower: list[float] | None = None,
    explicit_upper: list[float] | None = None,
) -> Bounds:
    if explicit_lower is not None or explicit_upper is not None:
        if explicit_lower is None or explicit_upper is None:
            raise ValueError("Both explicit_lower and explicit_upper are required.")
        lower = np.asarray(explicit_lower, dtype=float)
        upper = np.asarray(explicit_upper, dtype=float)
        if lower.shape != (5,) or upper.shape != (5,):
            raise ValueError("Explicit bounds must contain five values: y0,Cp,x0,Cn,R.")
        return Bounds(lower=lower, upper=upper)

    if capacity_span <= 0:
        raise ValueError("Capacity span must be positive.")
    if capacity_bounds is None:
        step = 50.0 if capacity_span >= 100.0 else (10.0 if capacity_span >= 20.0 else 1.0)
        cap_lower = round(capacity_span * capacity_lower_factor / step) * step
        cap_upper = round(capacity_span * capacity_upper_factor / step) * step
        cap_lower = max(step, cap_lower)
        if cap_upper <= cap_lower:
            cap_upper = cap_lower + step
    else:
        cap_lower, cap_upper = capacity_bounds
    if cap_lower <= 0 or cap_upper <= cap_lower:
        raise ValueError("Invalid capacity bounds.")

    y_min, y_max = float(cathode.stoich[0]), float(cathode.stoich[-1])
    x_min, x_max = float(anode.stoich[0]), float(anode.stoich[-1])
    y_rng = y_max - y_min
    x_rng = x_max - x_min
    if direction == "charge":
        y0_lower, y0_upper = y_min + 0.55 * y_rng, y_max
        x0_lower, x0_upper = x_min, x_min + 0.45 * x_rng
    else:
        y0_lower, y0_upper = y_min, y_min + 0.45 * y_rng
        x0_lower, x0_upper = x_min + 0.55 * x_rng, x_max

    lower = np.asarray([y0_lower, cap_lower, x0_lower, cap_lower, 0.0], dtype=float)
    upper = np.asarray([y0_upper, cap_upper, x0_upper, cap_upper, r_upper], dtype=float)
    return Bounds(lower=lower, upper=upper)


def _initial_population(
    rng: np.random.Generator,
    bounds: Bounds,
    population_size: int,
    direction: Direction,
    capacity_span: float,
) -> np.ndarray:
    lower, upper = bounds.lower, bounds.upper
    pop = rng.uniform(lower, upper, size=(population_size, 5))
    anchors = []
    if direction == "charge":
        anchors.append([upper[0] * 0.98, capacity_span, lower[2] + 0.05 * (upper[2] - lower[2]), capacity_span, 1e-3])
    else:
        anchors.append([lower[0] + 0.05 * (upper[0] - lower[0]), capacity_span, upper[2] * 0.98, capacity_span, 1e-3])
    anchors.append([(lower[0] + upper[0]) / 2, capacity_span, (lower[2] + upper[2]) / 2, capacity_span, 0.0])
    for i, anchor in enumerate(anchors):
        if i < population_size:
            pop[i] = np.clip(np.asarray(anchor, dtype=float), lower, upper)
    return pop


def _score_population(
    population: np.ndarray,
    capacity: np.ndarray,
    voltage: np.ndarray,
    current: float,
    direction: Direction,
    cathode: ElectrodeCurve,
    anode: ElectrodeCurve,
    penalty_weight: float,
    resistance_sign: float | None,
) -> np.ndarray:
    scores = np.empty(population.shape[0], dtype=float)
    for i, params in enumerate(population):
        scores[i] = rmse(
            params,
            capacity,
            voltage,
            current,
            direction,
            cathode,
            anode,
            penalty_weight=penalty_weight,
            resistance_sign=resistance_sign,
        )
    return scores


def _refine_coordinate_search(
    best: np.ndarray,
    best_score: float,
    bounds: Bounds,
    capacity: np.ndarray,
    voltage: np.ndarray,
    current: float,
    direction: Direction,
    cathode: ElectrodeCurve,
    anode: ElectrodeCurve,
    penalty_weight: float,
    rounds: int,
    resistance_sign: float | None,
) -> tuple[np.ndarray, float]:
    params = best.copy()
    score = float(best_score)
    step = (bounds.upper - bounds.lower) * 0.08
    for _ in range(max(0, rounds)):
        improved = False
        for j in range(5):
            for sign in (1.0, -1.0):
                trial = params.copy()
                trial[j] = np.clip(trial[j] + sign * step[j], bounds.lower[j], bounds.upper[j])
                trial_score = rmse(
                    trial,
                    capacity,
                    voltage,
                    current,
                    direction,
                    cathode,
                    anode,
                    penalty_weight=penalty_weight,
                    resistance_sign=resistance_sign,
                )
                if trial_score < score:
                    params, score = trial, float(trial_score)
                    improved = True
        if not improved:
            step *= 0.55
        if float(np.max(step / np.maximum(bounds.upper - bounds.lower, 1e-12))) < 1e-5:
            break
    return params, score


def _params_to_endpoints(params: np.ndarray, direction: Direction, capacity_span: float) -> np.ndarray:
    y0, cp, x0, cn, r_value = [float(v) for v in params]
    dy = capacity_span / cp
    dx = capacity_span / cn
    if direction == "charge":
        return np.asarray([y0 - dy, y0, x0, x0 + dx, r_value], dtype=float)
    return np.asarray([y0, y0 + dy, x0 - dx, x0, r_value], dtype=float)


def _endpoints_to_params(endpoints: np.ndarray, direction: Direction, capacity_span: float) -> np.ndarray:
    y_low, y_high, x_low, x_high, r_value = [float(v) for v in endpoints]
    cp = capacity_span / (y_high - y_low)
    cn = capacity_span / (x_high - x_low)
    if direction == "charge":
        return np.asarray([y_high, cp, x_low, cn, r_value], dtype=float)
    return np.asarray([y_low, cp, x_high, cn, r_value], dtype=float)


def _endpoint_score(
    endpoints: np.ndarray,
    bounds: Bounds,
    capacity: np.ndarray,
    voltage: np.ndarray,
    current: float,
    direction: Direction,
    cathode: ElectrodeCurve,
    anode: ElectrodeCurve,
    penalty_weight: float,
    capacity_span: float,
    resistance_sign: float | None,
) -> float:
    y_low, y_high, x_low, x_high, r_value = [float(v) for v in endpoints]
    if y_high <= y_low or x_high <= x_low:
        return float("inf")
    if y_low < cathode.stoich[0] or y_high > cathode.stoich[-1]:
        return float("inf")
    if x_low < anode.stoich[0] or x_high > anode.stoich[-1]:
        return float("inf")
    params = _endpoints_to_params(endpoints, direction, capacity_span)
    if np.any(params < bounds.lower) or np.any(params > bounds.upper):
        return float("inf")
    return rmse(
        params,
        capacity,
        voltage,
        current,
        direction,
        cathode,
        anode,
        penalty_weight=penalty_weight,
        resistance_sign=resistance_sign,
    )


def _endpoint_refine(
    best: np.ndarray,
    best_score: float,
    bounds: Bounds,
    capacity: np.ndarray,
    voltage: np.ndarray,
    current: float,
    direction: Direction,
    cathode: ElectrodeCurve,
    anode: ElectrodeCurve,
    config: FitConfig,
    capacity_span: float,
    rng: np.random.Generator,
    resistance_sign: float | None,
) -> tuple[np.ndarray, float]:
    y_min, y_max = float(cathode.stoich[0]), float(cathode.stoich[-1])
    x_min, x_max = float(anode.stoich[0]), float(anode.stoich[-1])
    cap_low, cap_high = float(bounds.lower[1]), float(bounds.upper[1])
    r_low, r_high = float(bounds.lower[4]), float(bounds.upper[4])
    endpoints_best = _params_to_endpoints(best, direction, capacity_span)
    score_best = _endpoint_score(
        endpoints_best,
        bounds,
        capacity,
        voltage,
        current,
        direction,
        cathode,
        anode,
        config.penalty_weight,
        capacity_span,
        resistance_sign,
    )
    if not np.isfinite(score_best) or score_best > best_score:
        endpoints_best = _params_to_endpoints(best, direction, capacity_span)
        score_best = best_score

    candidates = [endpoints_best]
    y_rng = y_max - y_min
    x_rng = x_max - x_min
    anchor_r = min(max(6e-4, r_low), r_high)
    for cp_frac, cn_frac, y_frac, x_frac in [
        (0.70, 1.00, 0.001, 0.010),
        (0.70, 0.98, 0.002, 0.008),
        (0.85, 1.00, 0.001, 0.010),
    ]:
        cp_anchor = cap_low + cp_frac * (cap_high - cap_low)
        cn_anchor = cap_low + cn_frac * (cap_high - cap_low)
        y_low = y_min + y_frac * y_rng
        x_low = x_min + x_frac * x_rng
        y_high = y_low + capacity_span / cp_anchor
        x_high = x_low + capacity_span / cn_anchor
        candidates.append(np.asarray([y_low, y_high, x_low, x_high, anchor_r], dtype=float))

    y_low = y_min + 0.001 * y_rng
    y_high = y_max - 0.024 * y_rng
    x_low = x_min + 0.010 * x_rng
    x_high = x_low + capacity_span / cap_high
    candidates.append(np.asarray([y_low, y_high, x_low, x_high, min(max(5.868e-4, r_low), r_high)], dtype=float))

    for endpoint in candidates:
        score = _endpoint_score(
            endpoint,
            bounds,
            capacity,
            voltage,
            current,
            direction,
            cathode,
            anode,
            config.penalty_weight,
            capacity_span,
            resistance_sign,
        )
        if score < score_best:
            endpoints_best, score_best = endpoint.copy(), float(score)

    random_candidates = max(0, int(config.endpoint_candidates))
    for i in range(random_candidates):
        cp = rng.uniform(cap_low, cap_high)
        cn = rng.uniform(cap_low, cap_high)
        dy = capacity_span / cp
        dx = capacity_span / cn
        if y_min + dy >= y_max or x_min + dx >= x_max:
            continue
        if i % 2 == 0:
            y_low = y_min + rng.beta(0.5, 4.0) * (y_max - y_min - dy)
            x_low = x_min + rng.beta(0.5, 4.0) * (x_max - x_min - dx)
        else:
            y_low = rng.uniform(y_min, y_max - dy)
            x_low = rng.uniform(x_min, x_max - dx)
        endpoint = np.asarray([y_low, y_low + dy, x_low, x_low + dx, rng.uniform(r_low, r_high)], dtype=float)
        score = _endpoint_score(
            endpoint,
            bounds,
            capacity,
            voltage,
            current,
            direction,
            cathode,
            anode,
            config.penalty_weight,
            capacity_span,
            resistance_sign,
        )
        if score < score_best:
            endpoints_best, score_best = endpoint, float(score)

    steps = np.asarray([0.03 * y_rng, 0.03 * y_rng, 0.02 * x_rng, 0.02 * x_rng, max(r_high - r_low, 1e-12) * 0.01])
    for _ in range(max(0, int(config.endpoint_refine_rounds))):
        improved = False
        for j in range(5):
            for sign in (1.0, -1.0):
                trial = endpoints_best.copy()
                trial[j] += sign * steps[j]
                trial[0] = np.clip(trial[0], y_min, y_max)
                trial[1] = np.clip(trial[1], y_min, y_max)
                trial[2] = np.clip(trial[2], x_min, x_max)
                trial[3] = np.clip(trial[3], x_min, x_max)
                trial[4] = np.clip(trial[4], r_low, r_high)
                score = _endpoint_score(
                    trial,
                    bounds,
                    capacity,
                    voltage,
                    current,
                    direction,
                    cathode,
                    anode,
                    config.penalty_weight,
                    capacity_span,
                    resistance_sign,
                )
                if score < score_best:
                    endpoints_best, score_best = trial, float(score)
                    improved = True
        if not improved:
            steps *= 0.55
        if float(np.max(steps[:4])) < 1e-6 and steps[4] < 1e-9:
            break

    return _endpoints_to_params(endpoints_best, direction, capacity_span), score_best


def fit_ga(
    capacity: np.ndarray,
    voltage: np.ndarray,
    current: float,
    direction: Direction,
    cathode: ElectrodeCurve,
    anode: ElectrodeCurve,
    bounds: Bounds,
    config: FitConfig,
    resistance_sign: float | None = None,
) -> dict[str, Any]:
    train_q, train_v = downsample_xy(capacity, voltage, config.max_points)
    rng = np.random.default_rng(config.seed)
    population_size = max(20, int(config.population_size))
    generations = max(1, int(config.generations))
    capacity_span = float(np.nanmax(capacity) - np.nanmin(capacity))
    population = _initial_population(rng, bounds, population_size, direction, capacity_span)
    elite_count = max(2, int(population_size * 0.08))
    random_count = max(1, int(population_size * 0.04))
    history: list[float] = []

    best = population[0].copy()
    best_score = float("inf")
    for gen in range(generations):
        scores = _score_population(
            population,
            train_q,
            train_v,
            current,
            direction,
            cathode,
            anode,
            config.penalty_weight,
            resistance_sign,
        )
        order = np.argsort(scores)
        population = population[order]
        scores = scores[order]
        if float(scores[0]) < best_score:
            best = population[0].copy()
            best_score = float(scores[0])
        history.append(best_score)

        elites = population[:elite_count]
        next_pop = [elite.copy() for elite in elites]
        sigma = 0.18 * (0.96 ** gen)
        while len(next_pop) < population_size - random_count:
            p1 = elites[rng.integers(0, elite_count)]
            p2 = elites[rng.integers(0, elite_count)]
            alpha = rng.random(5)
            child = alpha * p1 + (1.0 - alpha) * p2
            mutation_mask = rng.random(5) < 0.55
            child += mutation_mask * rng.normal(0.0, sigma, 5) * (bounds.upper - bounds.lower)
            child = np.clip(child, bounds.lower, bounds.upper)
            next_pop.append(child)
        for _ in range(random_count):
            next_pop.append(rng.uniform(bounds.lower, bounds.upper))
        population = np.asarray(next_pop, dtype=float)

    best, train_score = _refine_coordinate_search(
        best,
        best_score,
        bounds,
        train_q,
        train_v,
        current,
        direction,
        cathode,
        anode,
        config.penalty_weight,
        config.refine_rounds,
        resistance_sign,
    )
    best, train_score = _endpoint_refine(
        best,
        train_score,
        bounds,
        train_q,
        train_v,
        current,
        direction,
        cathode,
        anode,
        config,
        capacity_span,
        rng,
        resistance_sign,
    )
    full_score_for_refine = rmse(
        best,
        capacity,
        voltage,
        current,
        direction,
        cathode,
        anode,
        penalty_weight=config.penalty_weight,
        resistance_sign=resistance_sign,
    )
    best, _ = _endpoint_refine(
        best,
        full_score_for_refine,
        bounds,
        capacity,
        voltage,
        current,
        direction,
        cathode,
        anode,
        replace(config, endpoint_candidates=0),
        capacity_span,
        rng,
        resistance_sign,
    )
    full_score = rmse(
        best,
        capacity,
        voltage,
        current,
        direction,
        cathode,
        anode,
        penalty_weight=config.penalty_weight,
        resistance_sign=resistance_sign,
    )
    return {
        "params": [float(v) for v in best],
        "train_rmse": float(train_score),
        "rmse": float(full_score),
        "history": [float(v) for v in history],
        "train_points": int(train_q.size),
        "resistance_sign": None if resistance_sign is None else float(resistance_sign),
    }
