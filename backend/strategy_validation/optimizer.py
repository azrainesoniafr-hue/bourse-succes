"""Entry, stop and target optimiser (research/optimizer/PLAN.md, written before any run, 2026-11-26).

Takes a strategy's validation trades (signal bar, side, stop and target price levels) and the M15 bars, replays the
signals under other entries, stops, targets and management, chooses a setting on each 24-month window one axis at a
time with plateau rules, trades it on the next 6 months, and says whether that walk-forward record beats the
strategy's own setting out of sample. The usual answer is expected to be "keep": the exits study of 2026-11-09 found
no help, and tuned settings often do worse afterwards. Pure numpy: no database, no broker, no strategy touched.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

ENTRIES = ("market", "limit_0.25", "limit_0.5", "confirm")
STOPS = (0.75, 1.0, 1.25, 1.5, 2.0)
TARGETS = ("own", 1.0, 1.5, 2.0, 3.0)
MANAGEMENT = ("none", "breakeven_1r", "trail_1r")
AXES = {"stop": STOPS, "target": TARGETS, "mgmt": MANAGEMENT, "entry": ENTRIES}
ORDER = ("stop", "target", "mgmt", "entry")   # PLAN: S, T, M, E
OWN = {"entry": "market", "stop": 1.0, "target": "own", "mgmt": "none"}

LIMIT_BARS = 4              # a limit lives one hour on M15
TRAIN_MONTHS, TEST_MONTHS = 24, 6
MIN_GAIN = 0.02             # R per signal a change must add
MIN_TRADES = 30
HALF_YEAR_SHARE = 2 / 3
HALF_YEAR_MIN_SIGNALS = 10
MIN_TEST_SIGNALS, MIN_SEGMENTS = 100, 4
BOOTSTRAP = 1_000
P_MAX = 0.05
SEGMENTS_BETTER = 0.6
PLACEBO_DRAWS = 200
COST_STRESS = 1.5
TRANSFER_MIN_SIGNALS = 30
CELLS = 1_000_000           # trades x bars held per block of the replay


@dataclass(frozen=True)
class Market:
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    unusable: np.ndarray    # bars no trade may use (none since the validation reads FTMO's bars, 2026-11-28)
    index: pd.DatetimeIndex
    cost: float             # price, per side: half of spread + slippage, as the validator
    cap: int                # bars a trade may be held


@dataclass(frozen=True)
class Signals:
    f: np.ndarray           # fill bar of a market entry (the bar after the signal)
    d: np.ndarray           # +1 buy, -1 sell
    stop_level: np.ndarray
    target_level: np.ndarray
    comm: np.ndarray        # round-trip commission in price, per trade
    time: pd.DatetimeIndex  # signal bar


def prepare(trades: Sequence[Dict[str, Any]], df: pd.DataFrame, cost: float,
            commission: Callable[[float], float], unusable: Optional[np.ndarray] = None) -> Tuple[Market, Signals]:
    """Market and signals from validator trades. commission(price) -> round-trip commission in price units."""
    index = df.index
    bad = np.zeros(len(index), bool) if unusable is None else np.asarray(unusable, bool)
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    if not trades:
        return Market(o, h, l, c, bad, index, cost, 16), Signals(*(np.array([]),) * 5, pd.DatetimeIndex([]))
    f = index.get_indexer(pd.DatetimeIndex([t["entry_time"] for t in trades])) + 1
    d = np.array([1 if t["direction"] == "buy" else -1 for t in trades])
    entry = np.array([float(t["entry_price"]) for t in trades])
    stop = np.array([float(t.get("initial_stop", t.get("stop_loss"))) for t in trades])
    target = np.array([float(t.get("take_profit", np.nan)) for t in trades])
    held = index.get_indexer(pd.DatetimeIndex([t["exit_time"] for t in trades])) - f + 1
    ok = (f > 0) & (f < len(index)) & (d * (entry - stop) > 0) & (d * (target - entry) > 0)   # NaN compares False
    ok[ok] &= ~bad[f[ok] - 1]
    cap = int(np.clip(held[ok].max(), 16, 2880)) if ok.any() else 16
    comm = np.array([commission(p) for p in entry])
    sig = Signals(f[ok], d[ok], stop[ok], target[ok], comm[ok], index[f[ok] - 1])
    return Market(o, h, l, c, bad, index, cost, cap), sig


def _first(mask: np.ndarray, none: int) -> np.ndarray:
    return np.where(mask.any(1), mask.argmax(1), none)


def replay(setting: Dict[str, Any], m: Market, s: Signals, cost_mult: float = 1.0) -> Tuple[np.ndarray, np.ndarray]:
    """(R per signal, exit bar) of the signals under one setting; a signal not taken has R 0 and exit bar -1.

    R = (side x (exit - fill) - exit cost - commission) / the setting's stop distance. One position at a time: an
    entry filled at or before the previous trade's exit bar is dropped."""
    n, k = len(m.o), len(s.d)
    r, exit_bar = np.zeros(k), np.full(k, -1)
    if k == 0:
        return r, exit_bar
    cost = m.cost * cost_mult
    d = s.d.astype(float)
    mk = np.clip(s.f, 0, n - 1)
    ref = m.o[mk] + d * cost                       # a market fill, as validator._simulate
    fb, fp, limit = np.where((s.f >= 0) & (s.f < n), mk, -1), ref.copy(), False
    entry = setting["entry"]
    if entry.startswith("limit"):
        q = float(entry.split("_")[1])
        limit_price = ref - d * q * (d * (ref - s.stop_level))   # q of the stop distance better than the market fill
        span = mk[:, None] + np.arange(LIMIT_BARS)
        idx = np.minimum(span, n - 1)
        usable = (span < n) & ~m.unusable[idx]
        dd = d[:, None]
        through = np.where(dd > 0, m.l[idx] <= (limit_price - 2 * cost)[:, None],
                           m.h[idx] >= (limit_price + 2 * cost)[:, None])
        seen = np.where(dd > 0, m.h[idx] >= s.target_level[:, None], m.l[idx] <= s.target_level[:, None])
        k_bad = _first(~usable, LIMIT_BARS)
        k_fill = _first(through & usable, LIMIT_BARS)
        k_seen = _first(seen & usable, LIMIT_BARS)
        filled = (fb >= 0) & (k_fill < k_bad) & (k_fill <= k_seen)   # cancelled once the target traded first
        fb = np.where(filled, mk + k_fill, -1)
        fp = limit_price + d * cost
        limit = True
    elif entry == "confirm":
        nxt = np.minimum(mk + 1, n - 1)
        ok = (fb >= 0) & (mk + 1 < n) & (d * (m.c[mk] - m.o[mk]) > 0) & ~m.unusable[mk]
        fb, fp = np.where(ok, nxt, -1), m.o[nxt] + d * cost
    take = fb >= 0
    fbc = np.clip(fb, 0, n - 1)
    take &= ~m.unusable[fbc]
    level_dist = d * (fp - s.stop_level)
    take &= level_dist > 0
    dist = setting["stop"] * level_dist
    stop0 = fp - d * dist
    if setting["target"] == "own":
        target = s.target_level
        take &= d * (target - fp) > 0
    else:
        target = fp + d * float(setting["target"]) * dist
    mgmt = setting["mgmt"]

    rows = np.flatnonzero(take)
    span = np.arange(m.cap)
    step = max(1, CELLS // m.cap)
    for a in range(0, len(rows), step):
        j = rows[a:a + step]
        start = fbc[j]
        pos = start[:, None] + span
        idx = np.minimum(pos, n - 1)
        bad = (pos >= n) | m.unusable[idx]
        end = _first(bad, m.cap)
        dd, p0, dj, s0 = d[j][:, None], fp[j][:, None], dist[j][:, None], stop0[j][:, None]
        buy = dd > 0
        hi, lo, op = m.h[idx], m.l[idx], m.o[idx]
        if mgmt == "none":
            stop_path = np.broadcast_to(s0, hi.shape)
        else:
            ext = np.where(buy, hi, lo)
            if limit:
                ext[:, 0] = p0[:, 0]   # the fill bar's extreme may come before the limit filled
            best = np.where(buy, np.maximum.accumulate(ext, axis=1), np.minimum.accumulate(ext, axis=1))
            best_prev = np.concatenate([p0, best[:, :-1]], axis=1)   # known at the bar's open
            reached = np.where(buy, best_prev >= p0 + dj, best_prev <= p0 - dj)
            moved = np.broadcast_to(p0, hi.shape) if mgmt == "breakeven_1r" else best_prev - dd * dj
            stop_path = np.where(reached, moved, s0)
        hit_stop = np.where(buy, lo <= stop_path, hi >= stop_path)
        hit_target = np.where(buy, hi >= target[j][:, None], lo <= target[j][:, None])
        if limit:
            hit_target[:, 0] = False   # on a limit's fill bar the target may have traded before the fill
        k_s, k_t = _first(hit_stop, m.cap), _first(hit_target, m.cap)
        rr = np.arange(len(j))
        exit_k = np.maximum(end - 1, 0)
        exit_p = m.c[idx[rr, exit_k]]
        first_t = (k_t < k_s) & (k_t < end)
        exit_p, exit_k = np.where(first_t, target[j], exit_p), np.where(first_t, k_t, exit_k)
        ks = np.minimum(k_s, m.cap - 1)
        at, gap = stop_path[rr, ks], op[rr, ks]
        stop_fill = np.where(d[j] > 0, np.minimum(gap, at), np.maximum(gap, at))
        first_s = (k_s <= k_t) & (k_s < end)
        exit_p, exit_k = np.where(first_s, stop_fill, exit_p), np.where(first_s, k_s, exit_k)
        used = end > 0
        r[j] = np.where(used, (d[j] * (exit_p - fp[j]) - cost - s.comm[j] * cost_mult) / dist[j], 0.0)
        exit_bar[j] = np.where(used, start + exit_k, -1)

    last_exit = -1
    for j in np.flatnonzero(exit_bar >= 0):   # signals are in time order
        if fb[j] <= last_exit:
            r[j], exit_bar[j] = 0.0, -1
        else:
            last_exit = exit_bar[j]
    return r, exit_bar


def moved_signals(s: Signals, m: Market, new_f: np.ndarray) -> Signals:
    """The same signals filled on other bars, stop and target at the same distances relative to the fill price."""
    n = len(m.o)
    keep = (new_f > 0) & (new_f < n)
    old = m.o[np.clip(s.f, 0, n - 1)] + s.d * m.cost
    stop_frac, target_frac = s.d * (old - s.stop_level) / old, s.d * (s.target_level - old) / old
    order = np.argsort(new_f[keep], kind="stable")   # moved by a modulo, so no longer in time order
    new_f, d = new_f[keep][order], s.d[keep][order]
    ref = m.o[new_f] + d * m.cost
    return Signals(new_f, d, ref - d * stop_frac[keep][order] * ref, ref + d * target_frac[keep][order] * ref,
                   s.comm[keep][order], m.index[new_f - 1])


def _key(setting: Dict[str, Any]) -> Tuple:
    return tuple(setting[a] for a in ("entry", "stop", "target", "mgmt"))


def label(setting: Dict[str, Any]) -> str:
    target = "own target" if setting["target"] == "own" else f"target {setting['target']} R"
    return f"{setting['entry']} / stop x{setting['stop']} / {target} / {setting['mgmt']}"


def _mean(x: np.ndarray) -> float:
    return float(x.mean()) if len(x) else float("nan")


def _smoothed(axis: str, plain: Dict[Any, float]) -> Dict[Any, float]:
    """Ordered values scored with their neighbours on the axis: a plateau, not a peak."""
    ordered = {"stop": list(STOPS), "target": [t for t in TARGETS if t != "own"]}.get(axis)
    if not ordered:
        return dict(plain)
    out = dict(plain)
    for i, v in enumerate(ordered):
        near = [plain[ordered[k]] for k in (i - 1, i, i + 1) if 0 <= k < len(ordered)]
        out[v] = float(np.nanmean(near)) if np.isfinite(near).any() else float("nan")
    return out


def _halves_share(new: np.ndarray, cur: np.ndarray, halves: List[np.ndarray]) -> float:
    eligible = [h for h in halves if h.sum() >= HALF_YEAR_MIN_SIGNALS]
    if not eligible:
        return 0.0
    return float(np.mean([new[h].mean() > cur[h].mean() for h in eligible]))


class _Cache:
    def __init__(self, m: Market, s: Signals):
        self.m, self.s, self.store = m, s, {}

    def __call__(self, setting: Dict[str, Any], cost_mult: float = 1.0) -> Tuple[np.ndarray, np.ndarray]:
        key = (_key(setting), cost_mult)
        if key not in self.store:
            r, exit_bar = replay(setting, self.m, self.s, cost_mult)
            self.store[key] = (r, exit_bar >= 0)
        return self.store[key]

    def settings_evaluated(self) -> int:
        return sum(1 for (_, mult) in self.store if mult == 1.0)


def choose(evaluate: _Cache, train: np.ndarray, halves: List[np.ndarray]) -> Dict[str, Any]:
    """One setting from a training window: one axis at a time, a change kept only if it clears every rule."""
    cur = dict(OWN)
    for axis in ORDER:
        values = AXES[axis]
        res = {v: evaluate({**cur, axis: v}) for v in values}
        plain = {v: _mean(res[v][0][train]) for v in values}
        smooth = _smoothed(axis, plain)
        now = cur[axis]
        best, bar = None, smooth[now] + MIN_GAIN
        for v in values:
            if v == now or not np.isfinite(smooth[v]) or not smooth[v] >= bar:
                continue
            if res[v][1][train].sum() < MIN_TRADES or _halves_share(res[v][0], res[now][0], halves) < HALF_YEAR_SHARE:
                continue
            best, bar = v, smooth[v]
        if best is not None:
            cur[axis] = best
    return cur


def _windows(index: pd.DatetimeIndex) -> List[Tuple[pd.Timestamp, pd.Timestamp, pd.Timestamp]]:
    out, a = [], index[0]
    while a + pd.DateOffset(months=TRAIN_MONTHS) < index[-1]:
        t0 = a + pd.DateOffset(months=TRAIN_MONTHS)
        out.append((a, t0, t0 + pd.DateOffset(months=TEST_MONTHS)))
        a = a + pd.DateOffset(months=TEST_MONTHS)
    return out


def _month_bootstrap(diff: np.ndarray, months: np.ndarray, seed: int = 5) -> float:
    """One-sided p that the mean difference per signal is not above 0, resampling calendar months."""
    if not len(diff) or not np.any(diff):
        return 1.0
    labels, inv = np.unique(months, return_inverse=True)
    sums, counts = np.bincount(inv, diff), np.bincount(inv)
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, len(labels), (BOOTSTRAP, len(labels)))
    means = sums[pick].sum(1) / np.maximum(counts[pick].sum(1), 1)
    return float((np.sum(means <= 0) + 1) / (BOOTSTRAP + 1))


def _placebo(setting: Dict[str, Any], m: Market, s: Signals, observed: float,
             tests: List[Tuple[pd.Timestamp, pd.Timestamp]]) -> Tuple[float, int]:
    """Share of random-entry draws reaching the observed test mean: entries moved by a random whole number of weeks."""
    weeks = int((m.index[-1] - m.index[0]) / pd.Timedelta(weeks=1))
    if weeks <= 8:
        return 1.0, 0
    rng = np.random.default_rng(7)
    since = m.index[np.clip(s.f, 0, len(m.index) - 1)] - m.index[0]
    total, hits, draws = pd.Timedelta(weeks=weeks), 0, 0
    for _ in range(PLACEBO_DRAWS):
        shift = pd.Timedelta(weeks=int(rng.integers(4, weeks - 4)))
        new_f = m.index.get_indexer(m.index[0] + (since + shift) % total)
        moved = moved_signals(s, m, new_f)
        if not len(moved.d):
            continue
        r, _ = replay(setting, m, moved)
        in_test = np.zeros(len(moved.d), bool)
        for t0, t1 in tests:
            in_test |= (moved.time >= t0) & (moved.time < t1)
        if in_test.sum():
            draws += 1
            hits += r[in_test].mean() >= observed
    return (float((hits + 1) / (draws + 1)) if draws else 1.0), draws


def _round(x: Any, k: int = 4) -> Optional[float]:
    return round(float(x), k) if x is not None and np.isfinite(x) else None


def axis_response(evaluate: _Cache, s: Signals) -> Dict[str, Any]:
    """One axis at a time around the own setting, whole history and year by year (description, in sample)."""
    years = np.asarray(s.time.year)
    out = {}
    for axis, values in AXES.items():
        rows = {}
        for v in values:
            r, taken = evaluate({**OWN, axis: v})
            rows[str(v)] = {"mean_r": _round(_mean(r)), "trades": int(taken.sum()),
                            "years": {str(y): _round(r[years == y].mean()) for y in np.unique(years)}}
        out[axis] = rows
    return out


def optimise(m: Market, s: Signals, placebo: bool = True) -> Dict[str, Any]:
    """Walk-forward choice of entry, stop, target and management, and the verdict of PLAN.md."""
    if len(s.d) == 0:
        return {"verdict": "no_trades", "signals": 0, "reasons": ["no trade to replay"]}
    evaluate = _Cache(m, s)
    own_r, _ = evaluate(OWN)
    segments, opt_parts, def_parts, month_parts, stress_parts, rhos = [], [], [], [], [], []
    test_mask, tests = np.zeros(len(s.d), bool), []
    for a, t0, t1 in _windows(m.index):
        # Training signals stop early enough for every training trade to be closed before t0: none is judged on
        # bars of its test segment.
        cut = m.index[max(int(m.index.searchsorted(t0)) - m.cap - LIMIT_BARS - 1, 0)]
        train = (s.time >= a) & (s.time < cut)
        test = (s.time >= t0) & (s.time < t1)
        halves = [train & (s.time >= a + pd.DateOffset(months=6 * i)) & (s.time < a + pd.DateOffset(months=6 * (i + 1)))
                  for i in range(TRAIN_MONTHS // 6)]
        chosen = choose(evaluate, train, halves)
        opt_r, _ = evaluate(chosen)
        if test.sum() >= TRANSFER_MIN_SIGNALS:
            grid = [{"entry": "market", "stop": st, "target": tg, "mgmt": "none"} for st in STOPS for tg in TARGETS]
            tr = [_mean(evaluate(g)[0][train]) for g in grid]
            te = [_mean(evaluate(g)[0][test]) for g in grid]
            if np.isfinite(tr).all() and np.ptp(tr) > 0 and np.ptp(te) > 0:
                rhos.append(float(spearmanr(tr, te).statistic))
        segments.append({"train_start": str(a.date()), "test_start": str(t0.date()), "test_end": str(t1.date()),
                         "setting": label(chosen), "own": chosen == OWN, "signals": int(test.sum()),
                         "optimised_mean_r": _round(_mean(opt_r[test])), "own_mean_r": _round(_mean(own_r[test])),
                         "_chosen": chosen})
        if test.sum():
            opt_parts.append(opt_r[test])
            def_parts.append(own_r[test])
            month_parts.append(np.asarray(s.time[test].strftime("%Y-%m")))
            stress_parts.append(evaluate(chosen, COST_STRESS)[0][test])
            test_mask |= test
            tests.append((t0, t1))

    opt = np.concatenate(opt_parts) if opt_parts else np.array([])
    own = np.concatenate(def_parts) if def_parts else np.array([])
    stress = np.concatenate(stress_parts) if stress_parts else np.array([])
    months = np.concatenate(month_parts) if month_parts else np.array([])
    used = [g for g in segments if g["signals"]]
    differ = [g for g in used if not g["own"]]
    better = float(np.mean([g["optimised_mean_r"] > g["own_mean_r"] for g in differ])) if differ else 0.0
    p_value = _month_bootstrap(opt - own, months)
    rho = float(np.mean(rhos)) if rhos else float("nan")
    last = segments[-1]["_chosen"] if segments else dict(OWN)

    reasons = []
    if len(opt) < MIN_TEST_SIGNALS or len(used) < MIN_SEGMENTS:
        reasons.append(f"V1: {len(opt)} test signals in {len(used)} segments (needs {MIN_TEST_SIGNALS} and {MIN_SEGMENTS})")
    if not differ:
        reasons.append("the strategy's own setting was kept in every window")
    if not (_mean(opt) > _mean(own) and p_value < P_MAX):
        reasons.append(f"V2: optimised {_round(_mean(opt))} vs own {_round(_mean(own))} R per signal, p {p_value:.3f}")
    if not (_mean(opt) > 0 and _mean(stress) > 0):
        reasons.append(f"V3: optimised mean {_round(_mean(opt))} R, {_round(_mean(stress))} with costs x{COST_STRESS}")
    if not rho > 0:
        reasons.append(f"V4: selection transfer rho {_round(rho, 3)}")
    if differ and better < SEGMENTS_BETTER:
        reasons.append(f"V5: better in {better:.0%} of the segments where the setting changed")
    placebo_p, draws = None, 0
    if not reasons and placebo:
        observed = _mean(evaluate(last)[0][test_mask])
        placebo_p, draws = _placebo(last, m, s, observed, tests)
        if placebo_p >= P_MAX:
            reasons.append(f"V6: random entries reach the result in {placebo_p:.1%} of {draws} draws")
    for g in segments:
        g.pop("_chosen")
    return {
        "verdict": "candidate" if not reasons else "keep",
        "reasons": reasons,
        "signals": int(len(s.d)),
        "test_signals": int(len(opt)),
        "segments": segments,
        "own_mean_r": _round(_mean(own)),
        "optimised_mean_r": _round(_mean(opt)),
        "optimised_mean_r_costs_x1_5": _round(_mean(stress)),
        "p_value": round(p_value, 4),
        "selection_transfer_rho": _round(rho, 3),
        "segments_better_share": round(better, 3),
        "placebo_p": placebo_p,
        "placebo_draws": draws,
        "last_setting": label(last),
        "settings_evaluated": evaluate.settings_evaluated(),
        "axis_response": axis_response(evaluate, s),
    }


def benjamini_hochberg(p_values: Sequence[float], q: float = 0.10) -> List[bool]:
    """Which p-values survive a false discovery rate of q across the pairs of one night."""
    p = np.asarray(p_values, float)
    if not len(p):
        return []
    order = np.argsort(p)
    ranked = p[order] <= q * (np.arange(1, len(p) + 1) / len(p))
    keep = np.zeros(len(p), bool)
    if ranked.any():
        keep[order[: np.flatnonzero(ranked).max() + 1]] = True
    return keep.tolist()
