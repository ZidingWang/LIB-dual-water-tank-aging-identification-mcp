from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

from .model import FullCellData, detect_direction, normalize_capacity


def column_to_index(value: int | str | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, int):
        if value <= 0:
            raise ValueError("Column numbers are 1-based. Use 1 for column A.")
        return value - 1
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        number = int(text)
        if number <= 0:
            raise ValueError("Column numbers are 1-based. Use 1 for column A.")
        return number - 1
    if re.fullmatch(r"[A-Za-z]+", text):
        index = 0
        for ch in text.upper():
            index = index * 26 + (ord(ch) - ord("A") + 1)
        return index - 1
    raise ValueError(f"Unsupported column value: {value!r}")


def read_table(path: str | Path, sheet_name: str | int | None = None) -> tuple[pd.DataFrame, str | None]:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xlsm", ".xls"}:
        xl = pd.ExcelFile(path)
        selected = sheet_name if sheet_name is not None else xl.sheet_names[0]
        return pd.read_excel(path, sheet_name=selected, header=None), str(selected)
    if suffix in {".csv", ".txt", ".tsv"}:
        sep = "\t" if suffix == ".tsv" else None
        if suffix == ".txt":
            return pd.read_csv(path, sep=r"[\s,\t]+", engine="python", header=None), None
        return pd.read_csv(path, sep=sep, engine="python", header=None), None
    raise ValueError(f"Unsupported data file type: {path.suffix}")


def list_workbook_sheets(path: str | Path) -> list[str | None]:
    path = Path(path)
    if path.suffix.lower() in {".xlsx", ".xlsm", ".xls"}:
        return [str(name) for name in pd.ExcelFile(path).sheet_names]
    return [None]


def _numeric_columns(df: pd.DataFrame) -> dict[int, np.ndarray]:
    cols: dict[int, np.ndarray] = {}
    for col in df.columns:
        series = pd.to_numeric(df[col], errors="coerce")
        arr = series.to_numpy(dtype=float)
        if np.isfinite(arr).sum() >= 10:
            cols[int(col)] = arr
    return cols


def _monotonic_score(values: np.ndarray) -> float:
    finite = values[np.isfinite(values)]
    if finite.size < 3:
        return 0.0
    diffs = np.diff(finite)
    nonzero = diffs[np.abs(diffs) > 1e-12]
    if nonzero.size == 0:
        return 0.0
    inc = float(np.mean(nonzero > 0))
    dec = float(np.mean(nonzero < 0))
    return max(inc, dec)


def _looks_like_voltage(values: np.ndarray) -> float:
    finite = values[np.isfinite(values)]
    if finite.size < 10:
        return -1.0
    p05, p50, p95 = np.nanpercentile(finite, [5, 50, 95])
    span = p95 - p05
    if not (1.5 <= p50 <= 5.0):
        return -1.0
    if span < 0.02 or span > 3.0:
        return -1.0
    return float(finite.size + 1000.0 - abs(p50 - 3.4) * 50.0)


def _looks_like_capacity(values: np.ndarray) -> float:
    finite = values[np.isfinite(values)]
    if finite.size < 10:
        return -1.0
    p05, p95 = np.nanpercentile(finite, [5, 95])
    span = p95 - p05
    if span <= 0.05:
        return -1.0
    score = float(finite.size + _monotonic_score(finite) * 1000.0)
    if np.nanmin(finite) >= -1e-9:
        score += 200.0
    return score


def choose_columns(
    df: pd.DataFrame,
    voltage_col: int | str | None = None,
    capacity_col: int | str | None = None,
) -> tuple[int, int]:
    numeric = _numeric_columns(df)
    if not numeric:
        raise ValueError("No numeric columns found.")
    requested_v = column_to_index(voltage_col)
    requested_q = column_to_index(capacity_col)
    if requested_v is not None and requested_q is not None:
        return requested_v, requested_q
    if requested_v is not None:
        candidates = [
            (col, _looks_like_capacity(arr) + (2000.0 if col == requested_v + 1 else 0.0))
            for col, arr in numeric.items()
            if col != requested_v
        ]
        if not candidates:
            raise ValueError("Could not infer capacity column.")
        return requested_v, max(candidates, key=lambda item: item[1])[0]
    if requested_q is not None:
        candidates = [
            (col, _looks_like_voltage(arr) + (2000.0 if col == requested_q - 1 else 0.0))
            for col, arr in numeric.items()
            if col != requested_q
        ]
        if not candidates:
            raise ValueError("Could not infer voltage column.")
        return max(candidates, key=lambda item: item[1])[0], requested_q

    best: tuple[float, int, int] | None = None
    for v_col, v_arr in numeric.items():
        v_score = _looks_like_voltage(v_arr)
        if v_score < 0:
            continue
        for q_col, q_arr in numeric.items():
            if q_col == v_col:
                continue
            q_score = _looks_like_capacity(q_arr)
            if q_score < 0:
                continue
            finite = np.isfinite(v_arr) & np.isfinite(q_arr)
            shared = int(finite.sum())
            if shared < 10:
                continue
            adjacent_bonus = 3000.0 if q_col == v_col + 1 else 0.0
            score = v_score + q_score + shared + adjacent_bonus
            if best is None or score > best[0]:
                best = (score, v_col, q_col)
    if best is None:
        raise ValueError("Could not infer voltage/capacity columns.")
    return best[1], best[2]


def load_full_cell_data(
    path: str | Path,
    sheet_name: str | int | None = None,
    voltage_col: int | str | None = None,
    capacity_col: int | str | None = None,
) -> FullCellData:
    df, selected_sheet = read_table(path, sheet_name)
    v_col, q_col = choose_columns(df, voltage_col=voltage_col, capacity_col=capacity_col)
    voltage = pd.to_numeric(df.iloc[:, v_col], errors="coerce").to_numpy(dtype=float)
    capacity_raw = pd.to_numeric(df.iloc[:, q_col], errors="coerce").to_numpy(dtype=float)
    finite = np.isfinite(voltage) & np.isfinite(capacity_raw)
    voltage = voltage[finite]
    capacity = normalize_capacity(capacity_raw[finite])
    if voltage.size < 10:
        raise ValueError(f"Too few valid voltage/capacity rows in {path}")
    return FullCellData(
        capacity=capacity,
        voltage=voltage,
        source_path=str(Path(path)),
        sheet_name=selected_sheet,
        voltage_col=v_col + 1,
        capacity_col=q_col + 1,
        raw_rows=int(df.shape[0]),
    )


def downsample_xy(
    capacity: np.ndarray,
    voltage: np.ndarray,
    max_points: int | None,
) -> tuple[np.ndarray, np.ndarray]:
    if max_points is None or capacity.size <= max_points:
        return capacity, voltage
    idx = np.linspace(0, capacity.size - 1, int(max_points)).round().astype(int)
    idx = np.unique(idx)
    return capacity[idx], voltage[idx]


def parse_current_from_name(path: str | Path, capacity_span: float) -> float | None:
    name = Path(path).name
    matches = list(re.finditer(r"(?<![0-9.])([0-9]+(?:\.[0-9]+)?)\s*[cC](?![A-Za-z])", name))
    if not matches:
        return None
    values = [float(match.group(1)) for match in matches]
    plausible_rates = [value for value in values if value <= 10.0]
    rate = plausible_rates[-1] if plausible_rates else values[-1]
    return rate * float(capacity_span)


def iter_data_files(input_dir: str | Path, patterns: Iterable[str] | None = None) -> list[Path]:
    root = Path(input_dir)
    pats = list(patterns or ["*.xlsx", "*.xls", "*.xlsm", "*.csv", "*.txt", "*.tsv"])
    files: list[Path] = []
    for pattern in pats:
        files.extend(root.glob(pattern))
    skipped = {"anode.txt", "cathode.txt"}
    return sorted(
        p
        for p in set(files)
        if p.is_file()
        and p.name.lower() not in skipped
        and "original resource" not in str(p).lower()
    )


def preview_data(data: FullCellData) -> dict:
    direction = detect_direction(data.capacity, data.voltage)
    return {
        "source_path": data.source_path,
        "sheet_name": data.sheet_name,
        "rows": int(data.voltage.size),
        "raw_rows": data.raw_rows,
        "voltage_col": data.voltage_col,
        "capacity_col": data.capacity_col,
        "capacity_span": float(np.nanmax(data.capacity) - np.nanmin(data.capacity)),
        "voltage_start": float(data.voltage[0]),
        "voltage_end": float(data.voltage[-1]),
        "voltage_min": float(np.nanmin(data.voltage)),
        "voltage_max": float(np.nanmax(data.voltage)),
        "detected_direction": direction,
    }


def write_curve_csv(path: str | Path, rows: list[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "capacity_Ah",
        "voltage_measured_V",
        "voltage_model_V",
        "residual_V",
        "positive_potential_V",
        "negative_potential_V",
        "y_cathode",
        "x_anode",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
