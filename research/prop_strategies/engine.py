"""Backtest engine on M15 bars (server clock), no look-ahead, costs included. Research only.

A strategy hands the engine, per M15 bar i:
  entry[i]      +1 / -1 to open at bar i (decided on bars closed before i), 0 otherwise
  entry_px[i]   NaN for a market order at the open of i, else the price of a stop or limit order filled in bar i
  sl[i], tp[i]  stop and target levels on the bid chart (tp NaN = none); a stop is required
  exit_at[i]    index of the bar at whose open the trade is closed at the latest (time exit)
  exit_long[j], exit_short[j]  close at the open of bar j (signal decided on bar j-1)
  max_per_day   entries per server day
Fills: long buys the ask (bid + spread of the hour) plus half the slippage, sells the bid minus half the
slippage; short the other way. Stops and targets of a short are checked on the ask. Stop first when both
are inside a bar; a gap through the stop fills at the open. A stop or limit entry inside a bar can only be
stopped in that same bar, never reach its target (the order of prices inside the bar is unknown).
Output: one row per trade with the R multiple net of spread, slippage, commission and swap.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from numba import njit

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE.parent.parent / "backend"))
from backtesting.engine import SYMBOL_EXECUTION, commission_per_lot, swap_amount  # noqa: E402

ENGINE_SYMBOL = {"EURUSD": "EURUSD", "GBPUSD": "GBPUSD", "USDJPY": "USDJPY", "GBPJPY": "GBPJPY",
                 "XAUUSD": "XAUUSD", "US100": "US100.cash", "US500": "US500.cash", "EURJPY": "EURJPY", "XAGUSD": "XAGUSD",
                 "AUDUSD": "AUDUSD", "USDCAD": "USDCAD", "USDCHF": "USDCHF", "NZDUSD": "NZDUSD", "AUDJPY": "AUDJPY",
                 "USOIL": "USOIL.cash", "UKOIL": "UKOIL.cash", "US30": "US30.cash", "BTCUSD": "BTCUSD"}
NS_MIN = 60 * 1_000_000_000

# Last day of each scheduled FOMC meeting (federalreserve.gov, read 2026-11-08), statement at 14:00 New York.
FOMC_2012 = ["2012-01-25", "2012-03-13", "2012-04-25", "2012-06-20", "2012-08-01", "2012-09-13", "2012-10-24", "2012-12-12"]
FOMC = FOMC_2012 + """
2013-01-30 2013-03-20 2013-05-01 2013-06-19 2013-07-31 2013-09-18 2013-10-30 2013-12-18
2014-01-29 2014-03-19 2014-04-30 2014-06-18 2014-07-30 2014-09-17 2014-10-29 2014-12-17
2015-01-28 2015-03-18 2015-04-29 2015-06-17 2015-07-29 2015-09-17 2015-10-28 2015-12-16
2016-01-27 2016-03-16 2016-04-27 2016-06-15 2016-07-27 2016-09-21 2016-11-02 2016-12-14
2017-02-01 2017-03-15 2017-05-03 2017-06-14 2017-07-26 2017-09-20 2017-11-01 2017-12-13
2018-01-31 2018-03-21 2018-05-02 2018-06-13 2018-08-01 2018-09-26 2018-11-08 2018-12-19
2019-01-30 2019-03-20 2019-05-01 2019-06-19 2019-07-31 2019-09-18 2019-10-30 2019-12-11
2020-01-29 2020-04-29 2020-06-10 2020-07-29 2020-09-16 2020-11-05 2020-12-16
2021-01-27 2021-03-17 2021-04-28 2021-06-16 2021-07-28 2021-09-22 2021-11-03 2021-12-15
2022-01-26 2022-03-16 2022-05-04 2022-06-15 2022-07-27 2022-09-21 2022-11-02 2022-12-14
2023-02-01 2023-03-22 2023-05-03 2023-06-14 2023-07-26 2023-09-20 2023-11-01 2023-12-13
2024-01-31 2024-03-20 2024-05-01 2024-06-12 2024-07-31 2024-09-18 2024-11-07 2024-12-18
2025-01-29 2025-03-19 2025-05-07 2025-06-18 2025-07-30 2025-09-17 2025-10-29 2025-12-10
2026-01-28 2026-03-18 2026-04-29 2026-06-17 2026-07-29 2026-09-16 2026-10-28
""".split()


class Market:
    """M15 bars of one symbol with calendar helpers. Times are server clock (New York + 7 h), naive."""

    def __init__(self, name: str, start=None, end=None, tf="M15"):
        z = np.load(HERE / "data" / f"{name}_{tf}.npz")
        t = pd.DatetimeIndex(z["t"].astype("datetime64[ns]"))
        keep = np.ones(len(t), dtype=bool)
        if start is not None:
            keep &= t >= pd.Timestamp(start)
        if end is not None:
            keep &= t < pd.Timestamp(end)
        self.name = name
        self.t = t[keep]
        self.o, self.h, self.l, self.c = (z[k][keep].astype(np.float64) for k in ("o", "h", "l", "c"))
        self.n = len(self.t)
        self.spec = SYMBOL_EXECUTION[ENGINE_SYMBOL[name]]
        self.pip = self.spec["pip_size"]
        prof = json.load(open(HERE / "data" / "spread_by_hour.json"))[name]
        self.hour = self.t.hour.to_numpy()
        self.minute = self.t.minute.to_numpy()
        self.spread = np.array(prof)[self.hour]
        self.slip = self.spec["slippage_pips"] * self.pip           # per round trip, as the bot's validator
        # price units per dollar per lot: pip_size / pip value of one lot
        self.usd_to_px = self.pip / self.spec["pip_value_per_lot"]
        self.comm_px = commission_per_lot(ENGINE_SYMBOL[name]) * self.usd_to_px
        day = self.t.normalize()
        self.day_id = ((day - pd.Timestamp("2000-01-01")).days).to_numpy().astype(np.int64)
        ny = self.t - pd.Timedelta(hours=7)
        self.ny_min = (ny.hour * 60 + ny.minute).to_numpy()
        self.ny_date = ny.normalize()
        self.weekday = self.t.weekday.to_numpy()

    def news_block(self) -> np.ndarray:
        """Entries refused in bars that open within 2 min of 08:30 or 10:00 New York, or 14:00 on FOMC days."""
        block = (self.ny_min == 8 * 60 + 30) | (self.ny_min == 10 * 60)
        fomc = np.isin(self.ny_date.values.astype("datetime64[D]"), np.array(FOMC, dtype="datetime64[D]"))
        return block | (fomc & (self.ny_min == 14 * 60))


@njit(cache=True)
def _simulate(o, h, l, spread, slip, entry, entry_px, sl, tp, exit_at, exit_long, exit_short,
              day_id, max_per_day, block):
    n = len(o)
    out_e = np.empty(n, np.int64)
    out_x = np.empty(n, np.int64)
    out_d = np.empty(n, np.int8)
    out_ep = np.empty(n)
    out_xp = np.empty(n)
    out_risk = np.empty(n)
    out_mae = np.empty(n)
    out_why = np.empty(n, np.int8)        # 1 stop, 2 target, 3 time, 4 signal, 5 end of data
    k = 0
    pos = 0
    e_i = 0
    e_px = 0.0
    p_sl = 0.0
    p_tp = np.nan
    p_exit = 0
    mae = 0.0
    cur_day = -1
    taken = 0
    half = slip / 2.0
    for i in range(n):
        # 1) exits at the open of bar i
        if pos != 0:
            if i >= p_exit or (pos > 0 and exit_long[i]) or (pos < 0 and exit_short[i]):
                xp = o[i] - half if pos > 0 else o[i] + spread[i] + half
                out_e[k] = e_i; out_x[k] = i; out_d[k] = pos; out_ep[k] = e_px; out_xp[k] = xp
                out_risk[k] = abs(e_px - p_sl); out_mae[k] = mae
                out_why[k] = 3 if i >= p_exit else 4
                k += 1
                pos = 0
        # 2) entry in bar i
        fresh_intrabar = False
        if pos == 0 and entry[i] != 0 and not block[i]:
            if day_id[i] != cur_day:
                cur_day = day_id[i]
                taken = 0
            if taken < max_per_day and exit_at[i] > i:
                d = entry[i]
                if np.isnan(entry_px[i]):
                    px = o[i] + spread[i] + half if d > 0 else o[i] - half
                else:
                    fresh_intrabar = True
                    px = entry_px[i] + spread[i] + half if d > 0 else entry_px[i] - half
                risk = (px - sl[i]) if d > 0 else (sl[i] - px)
                ok_tp = np.isnan(tp[i]) or ((tp[i] > px) if d > 0 else (tp[i] < px))
                if risk > 0 and ok_tp:
                    pos = d; e_i = i; e_px = px; p_sl = sl[i]; p_tp = tp[i]; p_exit = exit_at[i]; mae = 0.0
                    taken += 1
        # 3) stop and target inside bar i
        if pos != 0:
            if pos > 0:
                adverse = e_px - l[i]
                hit_sl = l[i] <= p_sl
                hit_tp = (not fresh_intrabar) and (not np.isnan(p_tp)) and h[i] >= p_tp
            else:
                adverse = (h[i] + spread[i]) - e_px
                hit_sl = h[i] + spread[i] >= p_sl
                hit_tp = (not fresh_intrabar) and (not np.isnan(p_tp)) and l[i] + spread[i] <= p_tp
            mae_prev = mae
            if adverse > mae:
                mae = adverse
            if hit_sl or hit_tp:
                if hit_sl:
                    if pos > 0:
                        xp = min(o[i], p_sl) - half if i > e_i else p_sl - half
                    else:
                        xp = max(o[i] + spread[i], p_sl) + half if i > e_i else p_sl + half
                    why = 1
                    # the position is gone at the stop fill: the rest of the bar beyond it is not a loss taken
                    loss = (e_px - xp) if pos > 0 else (xp - e_px)
                    mae = max(mae_prev, loss)
                else:
                    xp = (max(o[i], p_tp) if i > e_i else p_tp) - half if pos > 0 else \
                         (min(o[i] + spread[i], p_tp) if i > e_i else p_tp) + half
                    why = 2
                out_e[k] = e_i; out_x[k] = i; out_d[k] = pos; out_ep[k] = e_px; out_xp[k] = xp
                out_risk[k] = abs(e_px - p_sl); out_mae[k] = mae; out_why[k] = why
                k += 1
                pos = 0
    if pos != 0:
        i = n - 1
        out_e[k] = e_i; out_x[k] = i; out_d[k] = pos; out_ep[k] = e_px
        out_xp[k] = o[i] - half if pos > 0 else o[i] + spread[i] + half
        out_risk[k] = abs(e_px - p_sl); out_mae[k] = mae; out_why[k] = 5
        k += 1
    return out_e[:k], out_x[:k], out_d[:k], out_ep[:k], out_xp[:k], out_risk[:k], out_mae[:k], out_why[:k]


def run(m: Market, sig: dict, spread_mult=1.0, slip_mult=1.0, swap=True, delay=0) -> pd.DataFrame:
    n = m.n
    if delay:   # robustness: every entry one M15 bar late, at market, same stop, target and time exit
        late = {}
        for k in ("entry", "sl", "tp", "exit_at"):
            if k in sig:
                v = np.roll(sig[k], delay)
                v[:delay] = 0 if k == "entry" else (n if k == "exit_at" else np.nan)
                late[k] = v
        sig = dict(sig, **late, entry_px=np.full(n, np.nan))
    entry = sig["entry"].astype(np.int8)
    get = lambda k, default: sig.get(k, default)  # noqa: E731
    res = _simulate(m.o, m.h, m.l, m.spread * spread_mult, m.slip * slip_mult, entry,
                    get("entry_px", np.full(n, np.nan)), sig["sl"], get("tp", np.full(n, np.nan)),
                    get("exit_at", np.full(n, n, dtype=np.int64)).astype(np.int64),
                    get("exit_long", np.zeros(n, dtype=np.bool_)), get("exit_short", np.zeros(n, dtype=np.bool_)),
                    m.day_id, int(get("max_per_day", 1)), sig["block"] if "block" in sig else m.news_block())
    return frame(m, res, swap)


def frame(m: Market, res, swap=True) -> pd.DataFrame:
    """One row per trade from a simulator's output arrays, R net of spread, slippage, commission and swap."""
    e, x, d, ep, xp, risk, mae, why = res
    df = pd.DataFrame({"e": e, "x": x, "dir": d, "entry": ep, "exit": xp, "risk": risk, "mae": mae, "why": why})
    if df.empty:
        return df
    df["gross_r"] = df["dir"] * (df["exit"] - df["entry"]) / df["risk"]
    df["comm_r"] = m.comm_px / df["risk"]
    df["swap_r"] = 0.0
    if swap:
        cross = m.day_id[df["x"].to_numpy()] != m.day_id[df["e"].to_numpy()]
        eng = ENGINE_SYMBOL[m.name]
        for j in np.flatnonzero(cross):
            row = df.iloc[j]
            usd = swap_amount(eng, "buy" if row["dir"] > 0 else "sell", 1.0,
                              m.t[int(row["e"])].tz_localize("UTC"), m.t[int(row["x"])].tz_localize("UTC"), row["entry"])
            df.iat[j, df.columns.get_loc("swap_r")] = usd * m.usd_to_px / row["risk"]
    df["r"] = df["gross_r"] - df["comm_r"] + df["swap_r"]
    df["mae_r"] = df["mae"] / df["risk"]
    df["entry_time"] = m.t[df["e"].to_numpy()]
    df["exit_time"] = m.t[df["x"].to_numpy()]
    return df


# ── higher timeframes without look-ahead ──────────────────────────────────

def resample(m: Market, rule: str):
    """Bars of a higher timeframe, and for each of them the M15 index where the next one starts (entry bar)."""
    s = pd.DataFrame({"o": m.o, "h": m.h, "l": m.l, "c": m.c}, index=m.t)
    r = s.resample(rule, label="left", closed="left")
    b = pd.DataFrame({"o": r["o"].first(), "h": r["h"].max(), "l": r["l"].min(), "c": r["c"].last()}).dropna()
    step = pd.Timedelta(rule)
    nxt = np.searchsorted(m.t.values, (b.index + step).values, side="left")  # first M15 bar after the close
    return b, nxt


def to_m15(n: int, nxt: np.ndarray, values: np.ndarray, fill=0):
    """Place each higher-timeframe decision on the M15 bar where it becomes tradable."""
    out = np.full(n, fill, dtype=np.asarray(values).dtype if fill == 0 else np.float64)
    ok = nxt < n
    out[nxt[ok]] = np.asarray(values)[ok]
    return out


def self_check():
    t = pd.date_range("2024-01-02 10:00", periods=8, freq="15min")
    m = Market.__new__(Market)
    m.name, m.t, m.n = "EURUSD", t, 8
    m.o = np.array([1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0])
    m.h = np.array([1.0, 1.0, 1.02, 1.0, 1.0, 1.0, 1.0, 1.0])
    m.l = np.array([1.0, 1.0, 1.0, 0.98, 1.0, 1.0, 1.0, 1.0])
    m.c = m.o.copy()
    m.spread = np.zeros(8); m.slip = 0.0; m.comm_px = 0.0; m.usd_to_px = 1e-5
    m.day_id = np.zeros(8, dtype=np.int64)
    blank = np.zeros(8, dtype=np.int8)
    # long at bar 1, stop 0.99, target 1.01: bar 2 reaches 1.02 first -> target, +1 R
    sig = {"entry": blank.copy(), "sl": np.full(8, 0.99), "tp": np.full(8, 1.01), "block": np.zeros(8, dtype=bool)}
    sig["entry"][1] = 1
    df = run(m, sig, swap=False)
    assert len(df) == 1 and df["why"].iloc[0] == 2 and abs(df["r"].iloc[0] - 1.0) < 1e-12, df
    # short at bar 1: bar 2 high 1.02 >= stop 1.01 -> -1 R
    sig2 = {"entry": blank.copy(), "sl": np.full(8, 1.01), "tp": np.full(8, 0.99), "block": np.zeros(8, dtype=bool)}
    sig2["entry"][1] = -1
    df = run(m, sig2, swap=False)
    assert df["why"].iloc[0] == 1 and abs(df["r"].iloc[0] + 1.0) < 1e-12, df
    # both inside one bar: stop first
    m.h[2], m.l[2] = 1.02, 0.98
    df = run(m, sig, swap=False)
    assert df["why"].iloc[0] == 1, df
    # a spike far through the stop: out at the stop, so the worst loss taken is 1 R, not the spike
    m.h[2], m.l[2] = 1.0, 0.90
    df = run(m, sig, swap=False)
    assert df["why"].iloc[0] == 1 and abs(df["mae_r"].iloc[0] - 1.0) < 1e-12, df
    # spread: a long pays it at entry, R measured from the ask
    m.h[2], m.l[2] = 1.0, 1.0
    m.spread = np.full(8, 0.001)
    sig3 = {"entry": blank.copy(), "sl": np.full(8, 0.99), "exit_at": np.full(8, 3, dtype=np.int64), "block": np.zeros(8, dtype=bool)}
    sig3["entry"][1] = 1
    df = run(m, sig3, swap=False)
    assert df["why"].iloc[0] == 3 and abs(df["r"].iloc[0] - (1.0 - 1.001) / 0.011) < 1e-9, df
    # news block and daily cap
    sig4 = dict(sig3, block=np.ones(8, dtype=bool))
    assert run(m, sig4, swap=False).empty
    sig5 = {"entry": np.ones(8, dtype=np.int8), "sl": np.full(8, 0.99), "exit_at": np.arange(8) + 1,
            "block": np.zeros(8, dtype=bool), "max_per_day": 2}
    assert len(run(m, sig5, swap=False)) == 2
    # higher timeframe: a 1 h bar closing at 11:00 is tradable at the 11:00 M15 bar, not before
    m2 = Market.__new__(Market)
    m2.t = pd.date_range("2024-01-02 10:00", periods=12, freq="15min")
    m2.o = m2.h = m2.l = m2.c = np.arange(12, dtype=float)
    b, nxt = resample(m2, "1h")
    assert b.index[0] == pd.Timestamp("2024-01-02 10:00") and m2.t[nxt[0]] == pd.Timestamp("2024-01-02 11:00")
    assert b["c"].iloc[0] == 3.0
    print("engine checks ok")


if __name__ == "__main__":
    self_check()
