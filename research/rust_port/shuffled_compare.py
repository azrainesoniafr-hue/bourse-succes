"""Rust's shuffled-prices control against Python's (py_shuffled.py), on the pairs both ran.

python shuffled_compare.py <rust out dir> <python out dir>
Prints, per symbol, how many shuffled M1 prices are bit-identical and the largest gap in ULPs; per pair, the
p-values, the trade counts, the trades entered at the same time with the same P&L, and the first difference."""
import json, sys
from pathlib import Path
import numpy as np
import pandas as pd

rust, py = Path(sys.argv[1]), Path(sys.argv[2])
for f in sorted(py.glob("*_shuffled.npy")):
    symbol = f.name[: -len("_shuffled.npy")]
    a = np.load(f)
    b = np.fromfile(rust / f"{symbol}_shuffled.bin", dtype="<f8").reshape(-1, 5)
    if a.shape != b.shape or not np.array_equal(a[:, 0], b[:, 0]):
        print(symbol, "bars: different times or counts", a.shape, b.shape)
        continue
    ulps = np.abs(a[:, 1:].view(np.int64) - b[:, 1:].view(np.int64))
    print(f"{symbol} bars: {a.shape[0]} M1, {(ulps == 0).mean():.4%} of prices bit-identical, largest gap {ulps.max()} ULP")
ref = json.loads((py / "shuffled.json").read_text())
for key, p in ref.items():
    r = rust / f"{key}_shuffled.json"
    if p is None or not r.exists():
        print(key, "python" if p is None else "rust", "has no result")
        continue
    q = json.loads(r.read_text())
    pt = [(pd.Timestamp(e), x) for e, x in zip(p["entry"], p["pnl"])]
    rt = [(pd.Timestamp(e), x) for e, x in q["trades"]]
    same = sum(1 for x, y in zip(pt, rt) if x[0] == y[0] and x[1] == y[1])
    first = next((i for i, (x, y) in enumerate(zip(pt, rt)) if x != y), None)
    where = "" if first is None else f", first difference at trade {first}: python {pt[first]} rust {rt[first]}"
    print(f"{key}: p python {p['p']} rust {q['p']}, trades {len(pt)} / {len(rt)}, {same} identical{where}")
