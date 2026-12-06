from __future__ import annotations

from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dual_water_tank_mcp.data_io import load_full_cell_data
from dual_water_tank_mcp.model import load_electrode_curve, rmse


def main() -> int:
    root = ROOT
    test_case = root / "test_cases" / "25C_0.1C"
    data_file = next(test_case.glob("*.xlsx"))
    data = load_full_cell_data(data_file)
    anode = load_electrode_curve(str(test_case / "anode.txt"))
    cathode = load_electrode_curve(str(test_case / "cathode.txt"))
    current = 0.1 * (float(data.capacity.max()) - float(data.capacity.min()))

    reference = np.asarray([0.9750, 673.029, 0.0109, 750.0, 5.868e-4], dtype=float)
    print("Reference parameters from MATLAB-like answer:")
    print("  [y0, Cp, x0, Cn, R] =", reference.tolist())
    for direction in ("charge", "discharge"):
        score = rmse(reference, data.capacity, data.voltage, current, direction, cathode, anode)
        print(f"  direction={direction:<9} rmse={score:.8f}")
    for sign in (1.0, -1.0):
        score = rmse(
            reference,
            data.capacity,
            data.voltage,
            current,
            "charge",
            cathode,
            anode,
            resistance_sign=sign,
        )
        print(f"  charge r_sign={sign:+.0f} rmse={score:.8f}")

    y = reference[0] - data.capacity / reference[1]
    x = reference[2] + data.capacity / reference[3]
    print(f"  y=[{y.min():.4f}, {y.max():.4f}]")
    print(f"  x=[{x.min():.4f}, {x.max():.4f}]")
    print(f"  Q_Li={reference[2] * reference[3] + reference[0] * reference[1]:.4f}")
    print(f"  Qnx100={reference[3] * x[-1]:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
