from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

Direction = Literal["charge", "discharge"]


@dataclass(frozen=True)
class ElectrodeCurve:
    stoich: np.ndarray
    voltage: np.ndarray
    path: str


@dataclass(frozen=True)
class FullCellData:
    capacity: np.ndarray
    voltage: np.ndarray
    source_path: str
    sheet_name: str | None
    voltage_col: int
    capacity_col: int
    raw_rows: int


@dataclass(frozen=True)
class SignConvention:
    y_sign: float
    x_sign: float
    r_sign: float


SOURCE_COMMENT_SIGNS: dict[Direction, SignConvention] = {
    "charge": SignConvention(y_sign=-1.0, x_sign=1.0, r_sign=1.0),
    "discharge": SignConvention(y_sign=1.0, x_sign=-1.0, r_sign=-1.0),
}


def load_electrode_curve(path: str) -> ElectrodeCurve:
    data = np.loadtxt(path, dtype=float)
    if data.ndim != 2 or data.shape[1] < 2:
        raise ValueError(f"Electrode file must have at least two columns: {path}")
    stoich = np.asarray(data[:, 0], dtype=float)
    voltage = np.asarray(data[:, 1], dtype=float)
    order = np.argsort(stoich)
    stoich = stoich[order]
    voltage = voltage[order]
    keep = np.isfinite(stoich) & np.isfinite(voltage)
    stoich = stoich[keep]
    voltage = voltage[keep]
    if stoich.size < 3:
        raise ValueError(f"Electrode file has too few numeric rows: {path}")
    return ElectrodeCurve(stoich=stoich, voltage=voltage, path=path)


def _pchip_slopes(xp: np.ndarray, fp: np.ndarray) -> np.ndarray:
    h = np.diff(xp)
    delta = np.diff(fp) / h
    n = xp.size
    d = np.zeros(n, dtype=float)
    for k in range(1, n - 1):
        if delta[k - 1] == 0 or delta[k] == 0 or np.sign(delta[k - 1]) != np.sign(delta[k]):
            d[k] = 0.0
        else:
            w1 = 2.0 * h[k] + h[k - 1]
            w2 = h[k] + 2.0 * h[k - 1]
            d[k] = (w1 + w2) / (w1 / delta[k - 1] + w2 / delta[k])

    def edge_slope(h0: float, h1: float, delta0: float, delta1: float) -> float:
        value = ((2.0 * h0 + h1) * delta0 - h0 * delta1) / (h0 + h1)
        if np.sign(value) != np.sign(delta0):
            return 0.0
        if np.sign(delta0) != np.sign(delta1) and abs(value) > abs(3.0 * delta0):
            return 3.0 * delta0
        return value

    d[0] = edge_slope(float(h[0]), float(h[1]), float(delta[0]), float(delta[1]))
    d[-1] = edge_slope(float(h[-1]), float(h[-2]), float(delta[-1]), float(delta[-2]))
    return d


def interp_pchip_extrap(xp: np.ndarray, fp: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Shape-preserving cubic Hermite interpolation with endpoint extrapolation."""
    xp = np.asarray(xp, dtype=float)
    fp = np.asarray(fp, dtype=float)
    x = np.asarray(x, dtype=float)
    d = _pchip_slopes(xp, fp)
    idx = np.searchsorted(xp, x, side="right") - 1
    idx = np.clip(idx, 0, xp.size - 2)
    h = xp[idx + 1] - xp[idx]
    t = (x - xp[idx]) / h
    y = (
        (2.0 * t**3 - 3.0 * t**2 + 1.0) * fp[idx]
        + (t**3 - 2.0 * t**2 + t) * h * d[idx]
        + (-2.0 * t**3 + 3.0 * t**2) * fp[idx + 1]
        + (t**3 - t**2) * h * d[idx + 1]
    )
    left = x < xp[0]
    right = x > xp[-1]
    if np.any(left):
        y[left] = fp[0] + (x[left] - xp[0]) * d[0]
    if np.any(right):
        y[right] = fp[-1] + (x[right] - xp[-1]) * d[-1]
    return y


def normalize_capacity(capacity: np.ndarray) -> np.ndarray:
    cap = np.asarray(capacity, dtype=float)
    if cap.size == 0:
        return cap
    idx = np.arange(cap.size, dtype=float)
    finite = np.isfinite(cap)
    if finite.sum() < 2:
        return cap - np.nanmin(cap)
    slope = np.polyfit(idx[finite], cap[finite], 1)[0]
    q = cap - cap[finite][0] if slope >= 0 else cap[finite][0] - cap
    q = q - np.nanmin(q)
    return q


def detect_direction(capacity: np.ndarray, voltage: np.ndarray) -> Direction:
    q = normalize_capacity(capacity)
    v = np.asarray(voltage, dtype=float)
    finite = np.isfinite(q) & np.isfinite(v)
    q = q[finite]
    v = v[finite]
    if q.size < 3:
        raise ValueError("Need at least three finite voltage/capacity points.")
    n_edge = max(3, min(q.size // 10, 200))
    delta_v = float(np.nanmedian(v[-n_edge:]) - np.nanmedian(v[:n_edge]))
    if delta_v > 0.01:
        return "charge"
    if delta_v < -0.01:
        return "discharge"
    slope = float(np.polyfit(q, v, 1)[0])
    return "charge" if slope >= 0 else "discharge"


def model_arrays(
    params: np.ndarray,
    capacity: np.ndarray,
    current: float,
    direction: Direction,
    cathode: ElectrodeCurve,
    anode: ElectrodeCurve,
    resistance_sign: float | None = None,
) -> dict[str, np.ndarray]:
    y0, cp, x0, cn, r_value = [float(v) for v in params]
    signs = SOURCE_COMMENT_SIGNS[direction]
    r_sign = signs.r_sign if resistance_sign is None else float(resistance_sign)
    q = normalize_capacity(capacity)
    y = y0 + signs.y_sign * q / cp
    x = x0 + signs.x_sign * q / cn
    pos = interp_pchip_extrap(cathode.stoich, cathode.voltage, y)
    neg = interp_pchip_extrap(anode.stoich, anode.voltage, x)
    voltage = pos - neg + r_sign * abs(float(current)) * r_value
    return {
        "capacity": q,
        "y": y,
        "x": x,
        "positive_potential": pos,
        "negative_potential": neg,
        "voltage": voltage,
    }


def rmse(
    params: np.ndarray,
    capacity: np.ndarray,
    voltage: np.ndarray,
    current: float,
    direction: Direction,
    cathode: ElectrodeCurve,
    anode: ElectrodeCurve,
    penalty_weight: float = 0.0,
    resistance_sign: float | None = None,
) -> float:
    y0, cp, x0, cn, r_value = [float(v) for v in params]
    if cp <= 0 or cn <= 0 or r_value < 0:
        return float("inf")
    arrays = model_arrays(params, capacity, current, direction, cathode, anode, resistance_sign=resistance_sign)
    diff = np.asarray(voltage, dtype=float) - arrays["voltage"]
    value = float(np.sqrt(np.mean(diff * diff)))
    if penalty_weight > 0:
        y = arrays["y"]
        x = arrays["x"]
        y_low = np.maximum(cathode.stoich[0] - y, 0.0)
        y_high = np.maximum(y - cathode.stoich[-1], 0.0)
        x_low = np.maximum(anode.stoich[0] - x, 0.0)
        x_high = np.maximum(x - anode.stoich[-1], 0.0)
        value += float(penalty_weight * np.mean(y_low + y_high + x_low + x_high))
    return value
