"""Shared pieces: markets of 9 symbols, D1 regimes, bot and research trades, fast swap. Research only."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
PROP = REPO / "research" / "prop_strategies"
sys.path.append(str(PROP))
import engine  # noqa: E402
from analysis import metrics  # noqa: E402,F401
from backtesting.engine import rollover_charges, swap_amount  # noqa: E402

# EURJPY and XAGUSD are not in the 2026-11-08 study: same M15 build, from 2020 only.
engine.ENGINE_SYMBOL.update({"EURJPY": "EURJPY", "XAGUSD": "XAGUSD"})
BOT_TO_RESEARCH = {"EURUSD": "EURUSD", "GBPUSD": "GBPUSD", "USDJPY": "USDJPY", "EURJPY": "EURJPY", "GBPJPY": "GBPJPY",
                   "XAUUSD": "XAUUSD", "XAGUSD": "XAGUSD", "US100.cash": "US100"}
EXTRA = {"EURJPY": ("EURJPY", "EURJPY", "EURJPY_H1", 1e-3), "XAGUSD": ("XAGUSD", "XAGUSD", "XAGUSD_H1", 1e-3)}

BOT_IS = (pd.Timestamp("2020-01-02"), pd.Timestamp("2023-02-20"))
BOT_OOS = (pd.Timestamp("2023-07-29"), pd.Timestamp("2026-10-31"))
RES_IS = (pd.Timestamp("2012-01-02"), pd.Timestamp("2020-11-24"))
RES_OOS = (pd.Timestamp("2020-11-24"), pd.Timestamp("2026-10-31"))


def prepare_extra():
    """M15 bars and hourly spread of EURJPY and XAGUSD into the 2026-11-08 study's data folder (git-ignored)."""
    import data_prep
    from backtesting.engine import SYMBOL_EXECUTION
    path = PROP / "data" / "spread_by_hour.json"
    spreads = json.load(open(path))
    for name, (hd, folder, mt5, point) in EXTRA.items():
        if (PROP / "data" / f"{name}_M15.npz").exists() and name in spreads:
            continue
        bars = data_prep.m15(data_prep.load_m1(hd, folder))
        np.savez_compressed(PROP / "data" / f"{name}_M15.npz", t=bars.index.values.astype("datetime64[ns]").astype(np.int64),
                            o=bars["o"].to_numpy(), h=bars["h"].to_numpy(), l=bars["l"].to_numpy(), c=bars["c"].to_numpy())
        spec = SYMBOL_EXECUTION[name]
        base = spec["spread_pips"] * spec["pip_size"]
        d = pd.DataFrame(json.load(open(data_prep.OLD / "mt5data" / f"{mt5}.json")))
        mean = (d["spread"] * point).groupby(pd.to_datetime(d["time"], unit="s").dt.hour).mean()
        spreads[name] = [float(max(base, mean.get(h, base))) for h in range(24)]
        print(f"{name}: {len(bars):,} M15 bars from {bars.index[0]}", flush=True)
    json.dump(spreads, open(path, "w"), indent=1)


def market(name, start=None, end=None):
    return engine.Market(name, start, end)


def d1(m):
    s = pd.DataFrame({"o": m.o, "h": m.h, "l": m.l, "c": m.c}, index=m.t)
    r = s.resample("1D")
    return pd.DataFrame({"o": r["o"].first(), "h": r["h"].max(), "l": r["l"].min(), "c": r["c"].last()}).dropna()


def regimes(m):
    """Per server day, known at its open: trend (bull / bear / transition) and volatility (high / low)."""
    d = d1(m)
    c = d["c"]
    s50, s200 = c.rolling(50).mean(), c.rolling(200).mean()
    trend = np.where((c > s200) & (s50 > s200), "bull", np.where((c < s200) & (s50 < s200), "bear", "transition"))
    trend = pd.Series(trend, index=d.index).where(s200.notna())
    vol = np.log(c).diff().rolling(20).std()
    med = vol.rolling(252).median().shift(1)
    vreg = pd.Series(np.where(vol > med, "high", "low"), index=d.index).where(med.notna() & vol.notna())
    out = pd.DataFrame({"trend": trend, "vol": vreg}).shift(1)   # yesterday's close decides today's label
    return out


def label(times, reg):
    """Regime of the server day of each timestamp; NaN when unknown."""
    day = pd.DatetimeIndex(times).normalize()
    return reg.reindex(day).set_axis(range(len(day)))


def load_bot(name, sym):
    f = HERE / "data" / "bot_trades" / f"{name}__{sym}.json"
    if not f.exists():
        return None
    d = json.load(open(f))
    tr = pd.DataFrame(d["trades"])
    if tr.empty:
        return tr
    tr["signal_time"] = pd.to_datetime(tr["signal_time"]).dt.tz_localize(None)
    tr["exit_time"] = pd.to_datetime(tr["exit_time"]).dt.tz_localize(None)
    tr["entry_time"] = tr["signal_time"] + pd.Timedelta(minutes=15)
    tr["gross_r"] = tr["r"]
    return tr


def bot_pairs():
    return sorted({tuple(f.stem.split("__")) for f in (HERE / "data" / "bot_trades").glob("*.json")})


class Swap:
    """swap_amount of the bot, vectorised: dollars per lot per night fixed at entry, nights from the calendar."""

    def __init__(self, m):
        self.m = m
        self.eng = engine.ENGINE_SYMBOL[m.name]
        first, last = int(m.day_id.min()), int(m.day_id.max()) + 2
        days = pd.Timestamp("2000-01-01") + pd.to_timedelta(np.arange(first, last), unit="D")
        triple = 4 if self.eng.endswith(".cash") else 2   # same rule as rollover_charges
        w = np.where(days.weekday < 5, np.where(days.weekday == triple, 3, 1), 0)
        self.first = first
        self.cum = np.concatenate([[0], np.cumsum(w)])   # cum[k] = nights charged before day first + k

    def per_lot(self, e, d, price):
        """Dollars per lot per night of entries at bars e, side d, price: swap_amount over one charged night."""
        out = np.empty(len(e))
        for j, (ei, di, p) in enumerate(zip(e, d, price)):
            t = self.m.t[int(ei)].tz_localize("UTC")
            while rollover_charges(self.eng, t, t + pd.Timedelta(days=1)) == 0:
                t += pd.Timedelta(days=1)
            n = rollover_charges(self.eng, t, t + pd.Timedelta(days=1))
            out[j] = swap_amount(self.eng, "buy" if di > 0 else "sell", 100.0, t, t + pd.Timedelta(days=1), float(p)) / 100.0 / n
        return out

    def nights(self, e, x):
        return self.cum[self.m.day_id[x] - self.first] - self.cum[self.m.day_id[e] - self.first]


if __name__ == "__main__":
    prepare_extra()
