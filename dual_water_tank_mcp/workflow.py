from __future__ import annotations

import csv
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from .data_io import (
    iter_data_files,
    list_workbook_sheets,
    load_full_cell_data,
    parse_current_from_name,
    preview_data,
    write_curve_csv,
)
from .model import (
    Direction,
    SOURCE_COMMENT_SIGNS,
    detect_direction,
    load_electrode_curve,
    model_arrays,
)
from .optimizer import FitConfig, adaptive_bounds, fit_ga

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parent
DEFAULT_TEST_CASE_DIR = PROJECT_ROOT / "test_cases" / "25C_0.1C"


def _default_electrode_path(filename: str, argument: str) -> Path:
    path = DEFAULT_TEST_CASE_DIR / filename
    if not path.is_file():
        raise ValueError(
            f"No bundled {filename} is available in this installation. "
            f"Provide an explicit {argument} path to your half-cell OCV file."
        )
    return path


def default_anode_path() -> Path:
    return _default_electrode_path("anode.txt", "anode_path")


def default_cathode_path() -> Path:
    return _default_electrode_path("cathode.txt", "cathode_path")


def default_output_dir() -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    configured = os.environ.get("DUAL_WATER_TANK_OUTPUT_DIR")
    if configured:
        root = Path(configured).expanduser()
    else:
        desktop_candidates = [Path("D:/desktop"), Path.home() / "Desktop"]
        desktop = next((path for path in desktop_candidates if path.exists()), Path.home())
        root = desktop / "dual water tank output"
    return root / f"run_{stamp}"


def _json_default(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default),
        encoding="utf-8",
    )


def _slug(text: str) -> str:
    cleaned = re.sub(r"[^\w.-]+", "_", text, flags=re.UNICODE).strip("_")
    return cleaned or "dataset"


def _resolve_direction(direction: str, capacity: np.ndarray, voltage: np.ndarray) -> Direction:
    if direction == "auto":
        return detect_direction(capacity, voltage)
    if direction not in {"charge", "discharge"}:
        raise ValueError("direction must be auto, charge, or discharge")
    return direction  # type: ignore[return-value]


def _resistance_sign_label(value: float) -> str:
    return "positive" if value >= 0 else "negative"


def _physics_resistance_sign(direction: Direction) -> float:
    return SOURCE_COMMENT_SIGNS[direction].r_sign


def _resolve_resistance_signs(mode: str, direction: Direction, current: float) -> list[float]:
    normalized = (mode or "auto").lower()
    physics = _physics_resistance_sign(direction)
    if normalized == "auto":
        if abs(float(current)) < 1e-15:
            return [physics]
        return [physics, -physics]
    if normalized == "physics":
        return [physics]
    if normalized in {"positive", "+", "+1", "plus"}:
        return [1.0]
    if normalized in {"negative", "-", "-1", "minus"}:
        return [-1.0]
    if normalized == "matlab":
        return [1.0]
    raise ValueError("resistance_sign must be auto, physics, positive, negative, or matlab")


def _parameter_dict(params: np.ndarray) -> dict[str, float]:
    return {
        "y0": float(params[0]),
        "Cp": float(params[1]),
        "x0": float(params[2]),
        "Cn": float(params[3]),
        "R": float(params[4]),
    }


def _fit_candidate_summary(candidate: dict[str, Any]) -> dict[str, Any]:
    params = np.asarray(candidate["fit"]["params"], dtype=float)
    sign = float(candidate["resistance_sign"])
    return {
        "r_sign": sign,
        "label": _resistance_sign_label(sign),
        "rmse_V": float(candidate["fit"]["rmse"]),
        "train_rmse_V": float(candidate["fit"]["train_rmse"]),
        "parameters": _parameter_dict(params),
    }


def _curve_rows(data: Any, arrays: dict[str, np.ndarray], residual: np.ndarray) -> list[dict[str, float]]:
    return [
        {
            "capacity_Ah": float(arrays["capacity"][i]),
            "voltage_measured_V": float(data.voltage[i]),
            "voltage_model_V": float(arrays["voltage"][i]),
            "residual_V": float(residual[i]),
            "positive_potential_V": float(arrays["positive_potential"][i]),
            "negative_potential_V": float(arrays["negative_potential"][i]),
            "y_cathode": float(arrays["y"][i]),
            "x_anode": float(arrays["x"][i]),
        }
        for i in range(data.voltage.size)
    ]


def _write_batch_summary_csv(path: Path, results: list[dict]) -> None:
    fieldnames = [
        "source_path",
        "sheet_name",
        "direction",
        "r_sign",
        "current_A",
        "y0",
        "Cp",
        "x0",
        "Cn",
        "R",
        "rmse_V",
        "curve_csv",
        "result_json",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for result in results:
            params = result["parameters"]
            outputs = result.get("outputs", {})
            writer.writerow(
                {
                    "source_path": result["source_path"],
                    "sheet_name": result.get("sheet_name"),
                    "direction": result["direction"],
                    "r_sign": result["signs"]["r_sign"],
                    "current_A": result["current_A"],
                    "y0": params["y0"],
                    "Cp": params["Cp"],
                    "x0": params["x0"],
                    "Cn": params["Cn"],
                    "R": params["R"],
                    "rmse_V": result["rmse_V"],
                    "curve_csv": outputs.get("curve_csv", ""),
                    "result_json": outputs.get("result_json", ""),
                }
            )


def preview_file(
    data_file: str,
    sheet_name: str | int | None = None,
    voltage_col: int | str | None = None,
    capacity_col: int | str | None = None,
    current: float | None = None,
) -> dict:
    data = load_full_cell_data(data_file, sheet_name, voltage_col, capacity_col)
    info = preview_data(data)
    inferred = parse_current_from_name(data_file, info["capacity_span"])
    info["current_A"] = float(current if current is not None else (inferred if inferred is not None else 0.0))
    info["current_source"] = "argument" if current is not None else ("filename_c_rate" if inferred is not None else "default_zero")
    return info


def fit_file(
    data_file: str,
    sheet_name: str | int | None = None,
    direction: str = "auto",
    current: float | None = None,
    anode_path: str | None = None,
    cathode_path: str | None = None,
    output_dir: str | None = None,
    voltage_col: int | str | None = None,
    capacity_col: int | str | None = None,
    population_size: int = 300,
    generations: int = 60,
    seed: int | None = 42,
    max_points: int = 2500,
    capacity_lower_factor: float = 0.75,
    capacity_upper_factor: float = 1.15,
    capacity_bounds: list[float] | None = None,
    lower_bounds: list[float] | None = None,
    upper_bounds: list[float] | None = None,
    r_upper: float = 5e-3,
    penalty_weight: float = 0.0,
    resistance_sign: str = "auto",
    save_outputs: bool = True,
) -> dict:
    anode = load_electrode_curve(str(anode_path or default_anode_path()))
    cathode = load_electrode_curve(str(cathode_path or default_cathode_path()))
    data = load_full_cell_data(data_file, sheet_name, voltage_col, capacity_col)
    resolved_direction = _resolve_direction(direction, data.capacity, data.voltage)
    capacity_span = float(np.nanmax(data.capacity) - np.nanmin(data.capacity))
    inferred_current = parse_current_from_name(data_file, capacity_span)
    current_value = float(current if current is not None else (inferred_current if inferred_current is not None else 0.0))
    cap_bounds_tuple = tuple(capacity_bounds) if capacity_bounds is not None else None
    bounds = adaptive_bounds(
        resolved_direction,
        capacity_span,
        cathode,
        anode,
        capacity_lower_factor=capacity_lower_factor,
        capacity_upper_factor=capacity_upper_factor,
        r_upper=r_upper,
        capacity_bounds=cap_bounds_tuple,  # type: ignore[arg-type]
        explicit_lower=lower_bounds,
        explicit_upper=upper_bounds,
    )
    config = FitConfig(
        population_size=population_size,
        generations=generations,
        seed=seed,
        max_points=max_points,
        capacity_lower_factor=capacity_lower_factor,
        capacity_upper_factor=capacity_upper_factor,
        r_upper=r_upper,
        penalty_weight=penalty_weight,
    )
    candidate_signs = _resolve_resistance_signs(resistance_sign, resolved_direction, current_value)
    fit_candidates = []
    for sign in candidate_signs:
        fit_candidates.append(
            {
                "resistance_sign": float(sign),
                "fit": fit_ga(
                    data.capacity,
                    data.voltage,
                    current_value,
                    resolved_direction,
                    cathode,
                    anode,
                    bounds,
                    config,
                    resistance_sign=float(sign),
                ),
            }
        )
    physics_sign = _physics_resistance_sign(resolved_direction)
    selected = min(
        fit_candidates,
        key=lambda candidate: (
            float(candidate["fit"]["rmse"]),
            0 if float(candidate["resistance_sign"]) == physics_sign else 1,
        ),
    )
    fit = selected["fit"]
    selected_r_sign = float(selected["resistance_sign"])
    params = np.asarray(fit["params"], dtype=float)
    arrays = model_arrays(
        params,
        data.capacity,
        current_value,
        resolved_direction,
        cathode,
        anode,
        resistance_sign=selected_r_sign,
    )
    residual = data.voltage - arrays["voltage"]
    signs = SOURCE_COMMENT_SIGNS[resolved_direction]
    base_name = _slug(Path(data_file).stem)
    if data.sheet_name:
        base_name += "_" + _slug(str(data.sheet_name))
    out_dir = Path(output_dir) if output_dir else default_output_dir() / base_name

    result = {
        "source_path": data.source_path,
        "sheet_name": data.sheet_name,
        "direction": resolved_direction,
        "signs": {"y_sign": signs.y_sign, "x_sign": signs.x_sign, "r_sign": selected_r_sign},
        "resistance_sign_selection": {
            "mode": resistance_sign,
            "selected": selected_r_sign,
            "selected_label": _resistance_sign_label(selected_r_sign),
            "physical_default": physics_sign,
            "decision": "lowest_full_rmse" if len(fit_candidates) > 1 else "forced_or_single_candidate",
            "candidates": [_fit_candidate_summary(candidate) for candidate in fit_candidates],
        },
        "current_A": current_value,
        "current_source": "argument" if current is not None else ("filename_c_rate" if inferred_current is not None else "default_zero"),
        "columns": {"voltage": data.voltage_col, "capacity": data.capacity_col},
        "rows": int(data.voltage.size),
        "capacity_span_Ah": capacity_span,
        "bounds": bounds.as_dict(),
        "parameters": _parameter_dict(params),
        "rmse_V": float(fit["rmse"]),
        "train_rmse_V": float(fit["train_rmse"]),
        "train_points": int(fit["train_points"]),
        "stoich_ranges": {
            "y_cathode": [float(np.nanmin(arrays["y"])), float(np.nanmax(arrays["y"]))],
            "x_anode": [float(np.nanmin(arrays["x"])), float(np.nanmax(arrays["x"]))],
        },
        "derived": {
            "Cap0": capacity_span,
            "Q_Li": float(params[2] * params[3] + params[0] * params[1]),
            "Qnx100": float(params[3] * arrays["x"][-1]),
        },
        "voltage_range_V": [float(np.nanmin(data.voltage)), float(np.nanmax(data.voltage))],
        "outputs": {},
    }
    if result["current_source"] == "default_zero":
        result["warnings"] = [
            "Current was not provided and could not be inferred from the filename; using 0 A. "
            "R is not identifiable in this fit and must not be interpreted as a fitted resistance."
        ]
    if save_outputs:
        out_dir.mkdir(parents=True, exist_ok=True)
        curve_path = out_dir / "fitted_curve.csv"
        result_path = out_dir / "result.json"
        write_curve_csv(curve_path, _curve_rows(data, arrays, residual))
        result["outputs"] = {
            "output_dir": str(out_dir),
            "curve_csv": str(curve_path),
            "result_json": str(result_path),
        }
        _write_json(result_path, result)
    return result


def batch_fit(
    input_dir: str | None = None,
    files: list[str] | None = None,
    all_sheets: bool = True,
    direction: str = "auto",
    current: float | None = None,
    anode_path: str | None = None,
    cathode_path: str | None = None,
    output_dir: str | None = None,
    voltage_col: int | str | None = None,
    capacity_col: int | str | None = None,
    population_size: int = 300,
    generations: int = 60,
    seed: int | None = 42,
    max_points: int = 2500,
    capacity_lower_factor: float = 0.75,
    capacity_upper_factor: float = 1.15,
    r_upper: float = 5e-3,
    penalty_weight: float = 0.0,
    resistance_sign: str = "auto",
) -> dict:
    if files:
        data_files = [Path(p) for p in files]
    else:
        data_files = iter_data_files(input_dir or str(Path.cwd()))
    root_out = Path(output_dir) if output_dir else default_output_dir()
    root_out.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    errors: list[dict] = []
    for file_index, data_path in enumerate(data_files):
        sheets = list_workbook_sheets(data_path) if all_sheets else [None]
        for sheet in sheets:
            try:
                result = fit_file(
                    str(data_path),
                    sheet_name=sheet,
                    direction=direction,
                    current=current,
                    anode_path=anode_path,
                    cathode_path=cathode_path,
                    output_dir=str(root_out / _slug(data_path.stem + (f"_{sheet}" if sheet else ""))),
                    voltage_col=voltage_col,
                    capacity_col=capacity_col,
                    population_size=population_size,
                    generations=generations,
                    seed=None if seed is None else seed + file_index,
                    max_points=max_points,
                    capacity_lower_factor=capacity_lower_factor,
                    capacity_upper_factor=capacity_upper_factor,
                    r_upper=r_upper,
                    penalty_weight=penalty_weight,
                    resistance_sign=resistance_sign,
                    save_outputs=True,
                )
                results.append(result)
            except Exception as exc:  # Keep batch jobs moving.
                errors.append({"source_path": str(data_path), "sheet_name": sheet, "error": str(exc)})
    summary = {
        "input_dir": str(input_dir or Path.cwd()),
        "output_dir": str(root_out),
        "count": len(results),
        "error_count": len(errors),
        "results": results,
        "errors": errors,
    }
    summary_csv = root_out / "batch_summary.csv"
    _write_batch_summary_csv(summary_csv, results)
    summary["summary_csv"] = str(summary_csv)
    _write_json(root_out / "batch_summary.json", summary)
    return summary
