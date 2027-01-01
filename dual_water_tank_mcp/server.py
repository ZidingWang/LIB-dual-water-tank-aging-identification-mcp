from __future__ import annotations

import json
import sys
import traceback
from typing import Any, Callable

from .workflow import batch_fit, fit_file, preview_file

PROTOCOL_VERSION = "2025-11-25"


def _field(kind: str | list[str], description: str, **options: Any) -> dict:
    return {"type": kind, "description": description, **options}


def _object(properties: dict, required: tuple[str, ...] | None = None) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties if required is None else required),
        "additionalProperties": False,
    }


_FILE = {
    "data_file": _field("string", "Local full-cell XLSX/XLSM/XLS, CSV, TSV or TXT with at least 10 valid V/Ah pairs."),
    "sheet_name": _field(["string", "integer"], "Excel sheet name or zero-based index. Defaults to the first sheet."),
}
_COLUMNS = {
    "voltage_col": _field(["string", "integer"], "Voltage (V), letter or 1-based index. Inferred by default."),
    "capacity_col": _field(["string", "integer"], "Capacity (Ah), letter or 1-based index. Inferred by default."),
    "current": _field("number", "Current magnitude (A). Defaults to filename C-rate times capacity span, then 0 A."),
}
_FIT = {
    **_COLUMNS,
    "direction": _field("string", "Cycle direction. Auto uses the voltage trend.",
                        enum=["auto", "charge", "discharge"], default="auto"),
    "anode_path": _field("string", "Anode TXT (stoichiometry, V). Required without the source tree's sample anode.txt."),
    "cathode_path": _field("string", "Cathode TXT (stoichiometry, V). Required without the source tree's sample cathode.txt."),
    "output_dir": _field("string", "Defaults to a timestamped run under DUAL_WATER_TANK_OUTPUT_DIR "
                         "or Desktop/dual water tank output. Matching files are overwritten."),
    "population_size": _field("integer", "Candidates per genetic algorithm generation.", default=300, minimum=20),
    "generations": _field("integer", "Number of genetic algorithm generations.", default=60, minimum=1),
    "seed": _field(["integer", "null"], "Random seed, incremented per batch file. Null randomizes.", default=42),
    "max_points": _field("integer", "Training point limit. Final RMSE uses all valid rows.", default=2500, minimum=100),
    "capacity_lower_factor": _field("number", "Capacity span multiplier for the lower Cp/Cn bound.", default=0.75),
    "capacity_upper_factor": _field("number", "Capacity span multiplier for the upper Cp/Cn bound.", default=1.15),
    "r_upper": _field("number", "Upper resistance bound (ohms).", default=0.005),
    "penalty_weight": _field("number", "Penalty (V) per unit of stoichiometry outside the OCV range. Zero disables it.", default=0.0),
    "resistance_sign": _field("string", "I*R sign. Auto minimizes full-data RMSE. Physics follows direction, matlab uses +.",
                              enum=["auto", "physics", "positive", "negative", "matlab"], default="auto"),
}

_NUMBER = {"type": "number"}
_TEXT = {"type": "string"}
_INDEX = {"type": "integer"}
_PAIR = {"type": "array", "items": _NUMBER, "minItems": 2, "maxItems": 2}
_VECTOR = {"type": "array", "items": _NUMBER, "minItems": 5, "maxItems": 5}
_SOURCE = {"source_path": _TEXT, "sheet_name": {"type": ["string", "null"]}}
_DATA = {
    **_SOURCE, "rows": _INDEX, "current_A": _NUMBER,
    "current_source": {"type": "string", "enum": ["argument", "filename_c_rate", "default_zero"]},
}
_PARAMETERS = _object({"y0": _NUMBER, "Cp": _NUMBER, "x0": _NUMBER, "Cn": _NUMBER, "R": _NUMBER})
_METRICS = {"parameters": _PARAMETERS, "rmse_V": _NUMBER, "train_rmse_V": _NUMBER}
_CANDIDATE = _object({"r_sign": _NUMBER, "label": _TEXT, **_METRICS})
_FIT_RESULT = {
    **_DATA, **_METRICS, "direction": _TEXT, "capacity_span_Ah": _NUMBER, "train_points": _INDEX,
    "columns": _object({"voltage": _INDEX, "capacity": _INDEX}),
    "signs": _object({"y_sign": _NUMBER, "x_sign": _NUMBER, "r_sign": _NUMBER}),
    "resistance_sign_selection": _object({
        "mode": _TEXT, "selected": _NUMBER, "selected_label": _TEXT, "physical_default": _NUMBER,
        "decision": _TEXT, "candidates": {"type": "array", "items": _CANDIDATE},
    }),
    "bounds": _object({"lower": _VECTOR, "upper": _VECTOR, "parameters": {"type": "array", "items": _TEXT}}),
    "stoich_ranges": _object({"y_cathode": _PAIR, "x_anode": _PAIR}),
    "derived": _object({"Cap0": _NUMBER, "Q_Li": _NUMBER, "Qnx100": _NUMBER}),
    "voltage_range_V": _PAIR,
    "outputs": _object({"output_dir": _TEXT, "curve_csv": _TEXT, "result_json": _TEXT}, ()),
}
_FIT_OUTPUT = _object({**_FIT_RESULT, "warnings": {"type": "array", "items": _TEXT}}, tuple(_FIT_RESULT))
_WRITES = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False}


TOOLS: list[dict[str, Any]] = [
    {
        "name": "preview_dual_water_tank_data",
        "title": "Preview dual water tank data",
        "description": (
            "Check one full-cell file or sheet before fitting. Returns columns, direction, voltage (V), "
            "capacity span (Ah) and current (A). Reads only. If detection fails, specify both columns."
        ),
        "inputSchema": _object({**_FILE, **_COLUMNS}, ("data_file",)),
        "outputSchema": _object({
            **_DATA, "raw_rows": _INDEX, "voltage_col": _INDEX, "capacity_col": _INDEX,
            "capacity_span": _NUMBER, "voltage_start": _NUMBER, "voltage_end": _NUMBER,
            "voltage_min": _NUMBER, "voltage_max": _NUMBER, "detected_direction": _TEXT,
        }),
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    },
    {
        "name": "fit_dual_water_tank",
        "title": "Fit dual water tank model",
        "description": (
            "Fit one full-cell file or sheet using both half-cell OCV curves. Returns parameters and RMSE (V). "
            "At 0 A, R is unidentifiable. Writes CSV and JSON by default. Invalid bounds or files raise an error."
        ),
        "inputSchema": _object({
            **_FILE, **_FIT,
            "capacity_bounds": {**_PAIR, "description": "Cp/Cn [min, max] in Ah. Defaults to scaled capacity span."},
            "lower_bounds": {**_VECTOR, "description": "Min [y0, Cp (Ah), x0, Cn (Ah), R (ohms)]. Requires upper_bounds. Default is adaptive."},
            "upper_bounds": {**_VECTOR, "description": "Max [y0, Cp (Ah), x0, Cn (Ah), R (ohms)]. Requires lower_bounds. Default is adaptive."},
            "save_outputs": _field("boolean", "Write fitted_curve.csv and result.json. False skips file writes.", default=True),
        }, ("data_file",)),
        "outputSchema": _FIT_OUTPUT,
        "annotations": _WRITES,
    },
    {
        "name": "batch_fit_dual_water_tank",
        "title": "Batch fit dual water tank model",
        "description": (
            "Fit multiple files or sheets with shared half-cell OCV curves. Writes per-fit CSV/JSON and "
            "batch summaries. Check errors for failed fits. Unreadable workbooks can stop sheet discovery."
        ),
        "inputSchema": _object({
            "input_dir": _field("string", "Scan Excel, CSV, TSV or TXT here only. Defaults to the working directory."),
            "files": _field("array", "Full-cell paths. Omit or leave empty to scan input_dir.", items=_TEXT),
            "all_sheets": _field("boolean", "Fit every Excel sheet. False selects only the first.", default=True),
            **_FIT,
        }, ()),
        "outputSchema": _object({
            "input_dir": _TEXT, "output_dir": _TEXT, "summary_csv": _TEXT,
            "count": _INDEX, "error_count": _INDEX,
            "results": {"type": "array", "items": _FIT_OUTPUT},
            "errors": {"type": "array", "items": _object({**_SOURCE, "error": _TEXT})},
        }),
        "annotations": _WRITES,
    },
]

TOOL_HANDLERS: dict[str, Callable[..., dict]] = {
    "preview_dual_water_tank_data": preview_file,
    "fit_dual_water_tank": fit_file,
    "batch_fit_dual_water_tank": batch_fit,
}


def _write(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _result(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str, data: Any | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}
    if data is not None:
        payload["error"]["data"] = data
    return payload


def _tool_result(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
        "structuredContent": payload,
    }


def handle_request(request: dict[str, Any]) -> dict[str, Any] | None:
    request_id = request.get("id")
    method = request.get("method")
    params = request.get("params") or {}
    if method == "initialize":
        return _result(
            request_id,
            {
                "protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": "dual-water-tank-model",
                    "title": "Dual Water Tank Battery Model",
                    "version": "1.1.1",
                    "description": "Automatic charge/discharge sign handling and adaptive GA bounds for the dual water tank full-cell model.",
                },
                "instructions": "Use preview_dual_water_tank_data before fitting when column mapping is uncertain.",
            },
        )
    if method == "notifications/initialized":
        return None
    if method == "ping":
        return _result(request_id, {})
    if method == "tools/list":
        return _result(request_id, {"tools": TOOLS})
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        handler = TOOL_HANDLERS.get(name)
        if handler is None:
            return _error(request_id, -32602, f"Unknown tool: {name}")
        try:
            payload = handler(**arguments)
            return _result(request_id, _tool_result(payload))
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            return _error(request_id, -32000, str(exc))
    if method in {"resources/list", "prompts/list"}:
        key = "resources" if method == "resources/list" else "prompts"
        return _result(request_id, {key: []})
    if request_id is None:
        return None
    return _error(request_id, -32601, f"Method not found: {method}")


def serve() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
            if isinstance(message, list):
                responses = [handle_request(item) for item in message]
                responses = [item for item in responses if item is not None]
                if responses:
                    _write(responses)  # type: ignore[arg-type]
            else:
                response = handle_request(message)
                if response is not None:
                    _write(response)
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            _write(_error(None, -32700, f"Parse or dispatch error: {exc}"))
    return 0


def main() -> int:
    return serve()


if __name__ == "__main__":
    raise SystemExit(main())
