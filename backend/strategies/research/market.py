"""The research engine's Market, built from bot bars instead of research files.

Same attributes as research/prop_strategies/engine.py Market, which the rules read. resample and to_m15 are
copied from there unchanged. Spread and slippage are the bot's fixed ones (SYMBOL_EXECUTION): the rules only
use them to estimate a fill when they set a stop.
"""
import numpy as np
import pandas as pd

# Last day of each scheduled FOMC meeting, copied from research/prop_strategies/engine.py (read 2026-11-08).
FOMC = """
2012-01-25 2012-03-13 2012-04-25 2012-06-20 2012-08-01 2012-09-13 2012-10-24 2012-12-12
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
    """Bars of one symbol on the server clock (New York + 7 h), naive, from arrays."""

    def __init__(self, name: str, t, o, h, l, c):
        from backtesting.engine import SYMBOL_EXECUTION  # here: backtesting.engine imports the strategies

        self.name = name
        self.t = pd.DatetimeIndex(t)
        self.o, self.h, self.l, self.c = (np.asarray(x, dtype=np.float64) for x in (o, h, l, c))
        self.n = len(self.t)
        spec = SYMBOL_EXECUTION.get(name) or SYMBOL_EXECUTION.get(name.replace(".cash", "")) or {}
        self.pip = spec.get("pip_size", 0.0001)
        self.spread = np.full(self.n, spec.get("spread_pips", 0.0) * self.pip)
        self.slip = spec.get("slippage_pips", 0.0) * self.pip
        self.comm_px = 0.0
        self.hour = self.t.hour.to_numpy()
        self.minute = self.t.minute.to_numpy()
        day = self.t.normalize()
        self.day_id = ((day - pd.Timestamp("2000-01-01")).days).to_numpy().astype(np.int64)
        ny = self.t - pd.Timedelta(hours=7)
        self.ny_min = (ny.hour * 60 + ny.minute).to_numpy()
        self.ny_date = ny.normalize()
        self.weekday = self.t.day_of_week.to_numpy()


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
