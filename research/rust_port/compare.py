"""Python against Rust, trade by trade: every field must be the same value (floats compared exactly).

python research/rust_port/compare.py <python dir> <rust dir>
Each dir holds <STRATEGY>_<SYMBOL>.json from py_ref.py (Python, isolated container) and rust/ `simulate` (Rust).
With <STRATEGY>_<SYMBOL>_cols.npz / _cols.bin present it also compares the bars and indicator columns, and with
"signals" in both (--days runs) every answer of the strategy, in the order asked.
Exit code 1 on any difference.
"""
import json
import struct
import sys
from pathlib import Path

FIELDS = ("entry_time", "exit_time", "entry_price", "exit_price", "pnl", "return_pct", "exit_reason", "lot_size",
          "symbol", "direction", "stop_loss", "initial_stop", "take_profit", "spread")


def same(a, b) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        return float(a) == float(b) or (a != a and b != b)
    return a == b


def compare_signals(py: list, rs: list) -> list:
    diffs = []
    if len(py) != len(rs):
        diffs.append(f"answer count {len(py)} (Python) vs {len(rs)} (Rust)")
    for k, (a, b) in enumerate(zip(py, rs)):
        if not all(same(x, y) for x, y in zip(a, b)):
            diffs.append(f"answer {k}: {a!r} vs {b!r}")
            if len(diffs) > 5:
                break
    return diffs


def compare_trades(py: dict, rs: dict) -> list:
    diffs = []
    if len(py["trades"]) != len(rs["trades"]):
        diffs.append(f"trade count {len(py['trades'])} (Python) vs {len(rs['trades'])} (Rust)")
    for k, (a, b) in enumerate(zip(py["trades"], rs["trades"])):
        bad = [f for f in FIELDS if not same(a.get(f), b.get(f))]
        if bad:
            diffs.append(f"trade {k}: " + ", ".join(f"{f} {a.get(f)!r} vs {b.get(f)!r}" for f in bad))
            if len(diffs) > 5:
                break
    if py["bars"] != rs["bars"]:
        diffs.append(f"bars {py['bars']} vs {rs['bars']}")
    return diffs


def read_bin(path: Path) -> list:
    data, cols, off = path.read_bytes(), [], 0
    for kind in "ddddddd" + "qq":
        (n,) = struct.unpack_from("<Q", data, off)
        off += 8
        cols.append(struct.unpack_from(f"<{n}{kind}", data, off))
        off += 8 * n
    return cols


def compare_columns(npz: Path, binfile: Path) -> list:
    import numpy as np
    py = np.load(npz)
    rs = read_bin(binfile)
    names = ["o", "h", "l", "c", "rsi", "atr", "h4c", "t", "h4t"]
    diffs = []
    for name, col in zip(names, rs):
        a = py[name]
        b = np.array(col)
        if a.shape != b.shape:
            diffs.append(f"column {name}: {a.shape} vs {b.shape}")
            continue
        both_nan = np.isnan(a) & np.isnan(b) if a.dtype.kind == "f" else np.zeros(a.shape, bool)
        bad = np.flatnonzero(~((a == b) | both_nan))
        if len(bad):
            k = bad[0]
            diffs.append(f"column {name}: {len(bad)} values differ, first at {k}: {a[k]!r} vs {b[k]!r}")
    return diffs


def main() -> int:
    py_dir, rs_dir = Path(sys.argv[1]), Path(sys.argv[2])
    failed = 0
    total_py = total_rs = 0.0
    for py_file in sorted(py_dir.glob("*.json")):
        rs_file = rs_dir / py_file.name
        if not rs_file.exists():
            continue
        py, rs = json.loads(py_file.read_text()), json.loads(rs_file.read_text())
        diffs = compare_trades(py, rs)
        npz, binfile = py_dir / (py_file.stem + "_cols.npz"), rs_dir / (py_file.stem + "_cols.bin")
        if npz.exists() and binfile.exists():
            diffs += compare_columns(npz, binfile)
        if "signals" in py and "signals" in rs:
            diffs += compare_signals(py["signals"], rs["signals"])
        total_py += py["simulate_s"]
        total_rs += rs["simulate_s"]
        status = "IDENTICAL" if not diffs else "DIFFERENT"
        failed += bool(diffs)
        answers = py.get("signals")
        entries = f", {sum(a[1] != 'HOLD' for a in answers)}/{len(answers)} answers BUY or SELL" if answers else ""
        print(f"{py_file.stem}: {status}, {len(py['trades'])} trades{entries}, simulate {py['simulate_s']:.1f} s "
              f"(Python) vs {rs['simulate_s']:.3f} s (Rust)")
        for d in diffs:
            print("   ", d)
    if total_rs:
        print(f"total simulate: {total_py:.0f} s (Python) vs {total_rs:.2f} s (Rust), x{total_py / total_rs:.0f}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
