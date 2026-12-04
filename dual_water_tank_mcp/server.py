from __future__ import annotations

import json
import sys
import traceback
from typing import Any, Callable

from .workflow import batch_fit, fit_file, preview_file

PROTOCOL_VERSION = "2025-11-25"


def _schema_common_fit_properties() -> dict[str, Any]:
    return {
        "direction": {"type": "string", "enum": ["auto", "charge", "discharge"], "default": "auto"},
        "current": {"type": "number", "description": "Current magnitude in A. If omitted, parse C-rate from filename or use 0."},
        "anode_path": {"type": "string", "description": "Anode half-cell OCV file. Required for installed packages; source checkout defaults to test_cases/25C_0.1C/anode.txt when present."},
        "cathode_path": {"type": "string", "description": "Cathode half-cell OCV file. Required for installed packages; source checkout defaults to test_cases/25C_0.1C/cathode.txt when present."},
        "output_dir": {"type": "string"},
        "voltage_col": {"oneOf": [{"type": "string"}, {"type": "integer"}], "description": "1-based column number or Excel letter."},
        "capacity_col": {"oneOf": [{"type": "string"}, {"type": "integer"}], "description": "1-based column number or Excel letter."},
        "population_size": {"type": "integer", "default": 300, "minimum": 20},
        "generations": {"type": "integer", "default": 60, "minimum": 1},
        "seed": {"type": ["integer", "null"], "default": 42},
        "max_points": {"type": "integer", "default": 2500, "minimum": 100},
        "capacity_lower_factor": {"type": "number", "default": 0.75},
        "capacity_upper_factor": {"type": "number", "default": 1.15},
        "r_upper": {"type": "number", "default": 0.005},
        "penalty_weight": {"type": "number", "default": 0.0},
        "resistance_sign": {
            "type": "string",
            "enum": ["auto", "physics", "positive", "negative", "matlab"],
            "default": "auto",
            "description": "How to choose the I*R sign. Auto fits both +I*R and -I*R and keeps the lower full-data RMSE.",
        },
    }


TOOLS: list[dict[str, Any]] = [
    {
        "name": "preview_dual_water_tank_data",
        "title": "Preview dual water tank data",
        "description": "Read one full-cell data file and infer voltage/capacity columns, charge/discharge direction, capacity span, and current.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "data_file": {"type": "string"},
                "sheet_name": {"oneOf": [{"type": "string"}, {"type": "integer"}]},
                "voltage_col": {"oneOf": [{"type": "string"}, {"type": "integer"}]},
                "capacity_col": {"oneOf": [{"type": "string"}, {"type": "integer"}]},
                "current": {"type": "number"},
            },
            "required": ["data_file"],
            "additionalProperties": False,
        },
    },
    {
        "name": "fit_dual_water_tank",
        "title": "Fit dual water tank model",
        "description": "Fit one file/sheet with the dual water tank model. Direction, signs, and Cp/Cn bounds can be inferred automatically.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "data_file": {"type": "string"},
                "sheet_name": {"oneOf": [{"type": "string"}, {"type": "integer"}]},
                "capacity_bounds": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "lower_bounds": {"type": "array", "items": {"type": "number"}, "minItems": 5, "maxItems": 5},
                "upper_bounds": {"type": "array", "items": {"type": "number"}, "minItems": 5, "maxItems": 5},
                "save_outputs": {"type": "boolean", "default": True},
                **_schema_common_fit_properties(),
            },
            "required": ["data_file"],
            "additionalProperties": False,
        },
    },
    {
        "name": "batch_fit_dual_water_tank",
        "title": "Batch fit dual water tank model",
        "description": "Fit all supported files in a directory, or a supplied file list. Writes per-file curves plus batch summaries.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "input_dir": {"type": "string"},
                "files": {"type": "array", "items": {"type": "string"}},
                "all_sheets": {"type": "boolean", "default": True},
                **_schema_common_fit_properties(),
            },
            "additionalProperties": False,
        },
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
                    "version": "0.1.1",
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
