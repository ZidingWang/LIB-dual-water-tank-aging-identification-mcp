from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from .workflow import batch_fit, fit_file, preview_file


def _add_common_fit_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--direction", choices=["auto", "charge", "discharge"], default="auto")
    parser.add_argument("--current", type=float, default=None, help="Current magnitude in A. Defaults to C-rate parsed from filename, then 0.")
    parser.add_argument("--anode-path", default=None, help="Anode half-cell OCV file. Required for installed packages; source checkout defaults to test_cases/25C_0.1C/anode.txt when present.")
    parser.add_argument("--cathode-path", default=None, help="Cathode half-cell OCV file. Required for installed packages; source checkout defaults to test_cases/25C_0.1C/cathode.txt when present.")
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--voltage-col", default=None, help="1-based column number or Excel letter. Auto by default.")
    parser.add_argument("--capacity-col", default=None, help="1-based column number or Excel letter. Auto by default.")
    parser.add_argument("--population-size", type=int, default=300)
    parser.add_argument("--generations", type=int, default=60)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-points", type=int, default=2500)
    parser.add_argument("--capacity-lower-factor", type=float, default=0.75)
    parser.add_argument("--capacity-upper-factor", type=float, default=1.15)
    parser.add_argument("--r-upper", type=float, default=5e-3)
    parser.add_argument("--penalty-weight", type=float, default=0.0)
    parser.add_argument(
        "--resistance-sign",
        choices=["auto", "physics", "positive", "negative", "matlab"],
        default="auto",
        help="How to choose the I*R sign. Auto fits both signs and keeps the lower RMSE.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Dual water tank full-cell model fitting and MCP utilities.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    preview = subparsers.add_parser("preview", help="Read one data file and report inferred columns/direction/current.")
    preview.add_argument("data_file")
    preview.add_argument("--sheet-name", default=None)
    preview.add_argument("--voltage-col", default=None)
    preview.add_argument("--capacity-col", default=None)
    preview.add_argument("--current", type=float, default=None)

    fit = subparsers.add_parser("fit", help="Fit one data file.")
    fit.add_argument("data_file")
    fit.add_argument("--sheet-name", default=None)
    _add_common_fit_args(fit)
    fit.add_argument("--capacity-bounds", nargs=2, type=float, default=None, metavar=("LOWER", "UPPER"))
    fit.add_argument("--lower-bounds", nargs=5, type=float, default=None, metavar=("Y0", "CP", "X0", "CN", "R"))
    fit.add_argument("--upper-bounds", nargs=5, type=float, default=None, metavar=("Y0", "CP", "X0", "CN", "R"))
    fit.add_argument("--no-save", action="store_true")

    batch = subparsers.add_parser("batch", help="Fit all supported files in a directory.")
    batch.add_argument("input_dir", nargs="?", default=None)
    batch.add_argument("--file", dest="files", action="append", default=None, help="Specific file to include. Can be repeated.")
    batch.add_argument("--first-sheet-only", action="store_true")
    _add_common_fit_args(batch)
    return parser


def _dump(payload: dict[str, Any]) -> None:
    json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "preview":
            _dump(
                preview_file(
                    args.data_file,
                    sheet_name=args.sheet_name,
                    voltage_col=args.voltage_col,
                    capacity_col=args.capacity_col,
                    current=args.current,
                )
            )
            return 0
        if args.command == "fit":
            _dump(
                fit_file(
                    args.data_file,
                    sheet_name=args.sheet_name,
                    direction=args.direction,
                    current=args.current,
                    anode_path=args.anode_path,
                    cathode_path=args.cathode_path,
                    output_dir=args.output_dir,
                    voltage_col=args.voltage_col,
                    capacity_col=args.capacity_col,
                    population_size=args.population_size,
                    generations=args.generations,
                    seed=args.seed,
                    max_points=args.max_points,
                    capacity_lower_factor=args.capacity_lower_factor,
                    capacity_upper_factor=args.capacity_upper_factor,
                    capacity_bounds=args.capacity_bounds,
                    lower_bounds=args.lower_bounds,
                    upper_bounds=args.upper_bounds,
                    r_upper=args.r_upper,
                    penalty_weight=args.penalty_weight,
                    resistance_sign=args.resistance_sign,
                    save_outputs=not args.no_save,
                )
            )
            return 0
        if args.command == "batch":
            _dump(
                batch_fit(
                    input_dir=args.input_dir,
                    files=args.files,
                    all_sheets=not args.first_sheet_only,
                    direction=args.direction,
                    current=args.current,
                    anode_path=args.anode_path,
                    cathode_path=args.cathode_path,
                    output_dir=args.output_dir,
                    voltage_col=args.voltage_col,
                    capacity_col=args.capacity_col,
                    population_size=args.population_size,
                    generations=args.generations,
                    seed=args.seed,
                    max_points=args.max_points,
                    capacity_lower_factor=args.capacity_lower_factor,
                    capacity_upper_factor=args.capacity_upper_factor,
                    r_upper=args.r_upper,
                    penalty_weight=args.penalty_weight,
                    resistance_sign=args.resistance_sign,
                )
            )
            return 0
    except Exception as exc:
        print(f"dual-water-tank error: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
