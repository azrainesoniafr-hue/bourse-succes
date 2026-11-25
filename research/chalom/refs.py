"""Reference prices (mean close 2025-10 to 2026-10) used only to scale trading costs by price. Research only."""
import json
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "prop_strategies"))
from engine import Market  # noqa: E402

if __name__ == "__main__":
    out = {}
    for s in ("XAUUSD", "XAGUSD", "US100", "US500"):
        m = Market(s)
        out[s] = float(m.c[m.t >= pd.Timestamp("2025-10-01")].mean())
    m = Market("US30", tf="M15MT5")
    out["US30"] = float(m.c[m.t >= pd.Timestamp("2025-10-01")].mean())
    json.dump(out, open(HERE / "refs.json", "w"), indent=1)
    print(out)
