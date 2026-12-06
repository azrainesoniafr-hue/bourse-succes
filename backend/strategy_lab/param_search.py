"""Parameter search of a lab strategy, judged by strategy_validation/validator.py only (no other backtest engine).

1. Every setting of the sheet's grid (ingest.MAX_CONFIGS at most) is simulated by the validator on every market of
   the sheet, on the bars before HOLDOUT_START (FTMO data, costs, swaps, live's entry rules). One trial = one
   setting on one market; every trial is counted, and kept in the registry.
2. Walk-forward as optimizer.py: on each 24-month window a setting is chosen, then traded unchanged on the next
   6 months. Chosen = the best mean return per trade, markets pooled, 30 trades or more, among the settings whose
   neighbours one step away on each parameter all reach PLATEAU of it; the sheet's own setting when none does. "No
   better setting, keep the sheet's" is a valid result.
3. Rejected when (judge): a test window under 30 trades; a market under 30 test trades; the test record not above 0
   with a bootstrap p under 0.05; profitable on fewer than 2 markets or 2 years; not above 0 with costs x1.5; a
   Deflated Sharpe under the validator's threshold counting every trial ever made; the best setting of half the
   weeks losing on the other half too often (MAX_BEST_LOSES); one CPCV path not profitable (cpcv: the same choice
   on 15 purged and embargoed splits, 5 full paths); the setting kept on the whole period not on a plateau; its p-value dropped by Benjamini-Hochberg among every lab trial and the pairs
   best_per_symbol picks from. Then (run): random entries, the validator's control, reach the result on all but
   one market or more.
4. Last, once per strategy and never again: the final period, HOLDOUT_START to FORWARD_START.
"""
from __future__ import annotations

import itertools
import json
import logging
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from backtesting.engine import commission_per_lot
from strategy_validation import optimizer
from strategy_validation.data_loader import CSVDataLoader
from strategy_validation.forward_test import FORWARD_START
from strategy_validation.performance_calculator import (
    N_PERMUTATIONS_DEFAULT, compute_pbo, deflated_sharpe, run_permutation_test,
)
from strategy_validation.validator import (
    _DEFAULT_SPEC, _SYMBOL_SPECS, INITIAL_CAPITAL, THRESHOLD_DEFLATED_SHARPE, StrategyValidator, validation_trials,
)

from . import ingest, registry

logger = logging.getLogger("strategy_lab.param_search")

HOLDOUT_START = pd.Timestamp("2025-11-07", tz="UTC")
HOLDOUT_END = pd.Timestamp(FORWARD_START)
RUNS_DIR = Path(__file__).with_name("runs")   # trades of each setting and market: a stopped run resumes (gitignored)
MIN_TRADES = 30          # a test window (markets pooled), a market over the test windows, the final period
MIN_YEAR_TRADES = 10
PLATEAU = 0.8
P_MAX = 0.05
BH_Q = 0.10
MIN_GOOD = 2             # profitable markets, profitable years, markets where random entries fall short
# compute_pbo's splits (audit 2026-12-06 §3, owner 2026-12-06): refused when the best setting of half the weeks loses
# money on the other half in more than this share of them. Not the PBO itself: on a plateau of equal settings it is a
# coin toss (0.30, 0.53, 0.80 on the tests' steady +0.5 % edge, seeds 1-3; this share 0.00 there, 0.995+ without edge).
MAX_BEST_LOSES = 0.5
# Combinatorial purged cross-validation (Lopez de Prado, Advances in Financial ML ch. 12; audit 2026-12-06 §3): the
# search period in CPCV_GROUPS blocks, CPCV_TEST_GROUPS of them tested at a time, C(6, 2) = 15 choices, 5 full paths.
CPCV_GROUPS = 6
CPCV_TEST_GROUPS = 2
COLUMNS = ["config", "symbol", "entry", "exit", "ret", "stress"]


class CutLoader(CSVDataLoader):
    """The validator's bars before `end`, every symbol and timeframe. Full bars stay in the shared cache, read by a
    plain loader; only copies are cut. _load_m1 and _load_ftmo are cut too: the shuffled-prices control shuffles
    its base loader's bars and must not see the final period either."""

    def __init__(self, end: pd.Timestamp):
        self.end = end

    def _cut(self, df: Optional[pd.DataFrame]) -> Optional[pd.DataFrame]:
        return None if df is None else df[df.index < self.end]

    def load(self, symbol: str, timeframe: str = "M15") -> Optional[pd.DataFrame]:
        return self._cut(CSVDataLoader().load(symbol, timeframe))

    def m1_extremes(self, symbol: str, start: pd.Timestamp, end: pd.Timestamp):
        return CSVDataLoader().m1_extremes(symbol, start, min(end, self.end))

    def _load_m1(self, symbol: str) -> Optional[pd.DataFrame]:
        return self._cut(super()._load_m1(symbol))

    def _load_ftmo(self, symbol: str, timeframe: str) -> Optional[pd.DataFrame]:
        return self._cut(super()._load_ftmo(symbol, timeframe))


# ── settings ──────────────────────────────────────────────────────────────────

def settings(sheet: Dict[str, Any]) -> List[Dict[str, float]]:
    names = sorted(sheet["parameters"])
    grids = [ingest.grid(sheet["parameters"][n]) for n in names]
    return [dict(zip(names, map(float, values))) for values in itertools.product(*grids)]


def key(setting: Dict[str, float]) -> str:
    return ",".join(f"{k}={setting[k]:g}" for k in sorted(setting))


def neighbours(setting: Dict[str, float], sheet: Dict[str, Any]) -> List[str]:
    """Settings one step away on one parameter, inside its grid."""
    out = []
    for name, p in sheet["parameters"].items():
        for d in (-1, 1):
            v = setting[name] + d * p["step"]
            if p["min"] - 1e-9 <= v <= p["max"] + 1e-9:
                out.append(key({**setting, name: v}))
    return out


def defaults(sheet: Dict[str, Any]) -> Dict[str, float]:
    return {k: float(v["default"]) for k, v in sheet["parameters"].items()}


# ── trades, through the validator ─────────────────────────────────────────────

def _trades(validator: StrategyValidator, name: str, symbol: str, start: Optional[pd.Timestamp] = None) -> List[dict]:
    prepared = validator._prepare(name, symbol)
    if isinstance(prepared, str):
        logger.warning(f"[Lab] {name} x {symbol}: {prepared}")
        return []
    df, context, strategy = prepared
    first = 0 if start is None else int(df.index.searchsorted(start))
    return validator._simulate(strategy=strategy, df_m15=df, strategy_name=name, runtime_context=context,
                               symbol=symbol, start_idx=first)


def _row(trade: Dict[str, Any], symbol: str) -> list:
    """symbol, entry, exit, return % of capital, and the same with spread, slippage and commission x1.5."""
    spec = _SYMBOL_SPECS.get(symbol, _DEFAULT_SPEC)
    lots = float(trade["lot_size"])
    extra = (optimizer.COST_STRESS - 1) * lots * (
        (spec["spread"] + spec["slippage"]) * spec["pip_val"] + commission_per_lot(symbol, float(trade["entry_price"])))
    return [symbol, pd.Timestamp(trade["entry_time"]).isoformat(), pd.Timestamp(trade["exit_time"]).isoformat(),
            float(trade["return_pct"]), (float(trade["pnl"]) - extra) / INITIAL_CAPITAL * 100.0]


def frame(rows: Iterable[list]) -> pd.DataFrame:
    df = pd.DataFrame(list(rows), columns=COLUMNS)
    for col in ("entry", "exit"):
        df[col] = pd.to_datetime(df[col], utc=True)
    return df


def cache_path(record: Dict[str, Any], setting: Dict[str, float], symbol: str) -> Path:
    sheet = record["versions"][-1]["sheet"]
    return RUNS_DIR / sheet["name"] / f"v{len(record['versions'])}" / f"{registry.fingerprint(setting)[:12]}_{symbol}.json"


def simulate_one(validator: StrategyValidator, record: Dict[str, Any], setting: Dict[str, float], symbol: str) -> None:
    """One setting on one market before HOLDOUT_START, its trades saved; nothing to do when already saved."""
    path = cache_path(record, setting, symbol)
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    name = ingest.register(record["versions"][-1]["sheet"], setting)
    got = [_row(t, symbol) for t in _trades(validator, name, symbol)]
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(got), encoding="utf-8")
    tmp.replace(path)   # a simulation killed at its time limit leaves no half file


def collect(record: Dict[str, Any], markets: Optional[Sequence[str]] = None) -> pd.DataFrame:
    """Trades of every setting on every market before HOLDOUT_START; read back when already simulated."""
    sheet = record["versions"][-1]["sheet"]
    validator = StrategyValidator(CutLoader(HOLDOUT_START))
    rows = []
    for setting in settings(sheet):
        for symbol in markets or sheet["markets"]:
            simulate_one(validator, record, setting, symbol)
            got = json.loads(cache_path(record, setting, symbol).read_text(encoding="utf-8"))
            rows += [[key(setting), *r] for r in got]
    return frame(rows)


# ── choice and judgement (pure) ───────────────────────────────────────────────

def choose(trades: pd.DataFrame, near: Dict[str, List[str]], mask: pd.Series, default: str) -> Tuple[str, bool]:
    """(setting, on a plateau): the best mean of mask's trades among the settings with MIN_TRADES or more whose
    neighbours all reach PLATEAU of it; the sheet's own setting, not on a plateau, when none qualifies."""
    stats = trades[mask].groupby("config")["ret"].agg(["mean", "size"])
    mean, size = stats["mean"].to_dict(), stats["size"].to_dict()
    best, best_mean = None, -np.inf
    for k, m in mean.items():
        if size[k] >= MIN_TRADES and m > 0 and m > best_mean \
                and all(mean.get(nb, -np.inf) >= PLATEAU * m for nb in near.get(k, ())):
            best, best_mean = k, m
    return (best, True) if best is not None else (default, False)


def walk_forward(trades: pd.DataFrame, near: Dict[str, List[str]], default: str,
                 start: pd.Timestamp) -> Tuple[pd.DataFrame, List[Dict[str, Any]]]:
    """Test trades of the setting chosen on each training window, and the windows. Full test windows only."""
    parts, windows = [], []
    for a, t0, t1 in optimizer._windows(pd.DatetimeIndex([start, HOLDOUT_START])):
        if t1 > HOLDOUT_START:
            break
        chosen, plateau = choose(trades, near, (trades["entry"] >= a) & (trades["exit"] < t0), default)
        test = trades[(trades["config"] == chosen) & (trades["entry"] >= t0) & (trades["entry"] < t1)]
        windows.append({"train_start": str(a.date()), "test_start": str(t0.date()), "test_end": str(t1.date()),
                        "setting": chosen, "own": chosen == default, "plateau": plateau, "trades": int(len(test)),
                        "mean_pct": _r(test["ret"].mean())})
        parts.append(test)
    return (pd.concat(parts) if parts else trades.iloc[:0]), windows


def cpcv(pick: Callable[[Callable[[pd.DataFrame], pd.Series]], pd.DataFrame], start: pd.Timestamp,
         embargo: pd.Timedelta) -> Dict[str, Any]:
    """The setting choice replayed on every CPCV split of start..HOLDOUT_START.

    pick(train) returns the trades of the setting chosen on the trades train(df) keeps. A training trade is left out
    when it overlaps a test block (purge) or starts within `embargo` after one ends, so no trade seen in training
    shares a moment with the test. Block g is tested C(N-1, k-1) times; path j gathers the j-th test of every block:
    each path is one full out-of-sample record of the search period."""
    edges = pd.to_datetime(np.linspace(start.value, HOLDOUT_START.value, CPCV_GROUPS + 1).astype("int64"), utc=True)
    n_paths = len(list(itertools.combinations(range(CPCV_GROUPS - 1), CPCV_TEST_GROUPS - 1)))
    paths: List[List[pd.DataFrame]] = [[] for _ in range(n_paths)]
    seen = [0] * CPCV_GROUPS
    for test in itertools.combinations(range(CPCV_GROUPS), CPCV_TEST_GROUPS):
        def train(df: pd.DataFrame, test=test) -> pd.Series:
            keep = (df["entry"] >= edges[0]) & (df["exit"] < HOLDOUT_START)
            for g in test:
                keep &= ~((df["entry"] < edges[g + 1] + embargo) & (df["exit"] >= edges[g]))
            return keep

        chosen = pick(train)
        for g in test:
            paths[seen[g]].append(chosen[(chosen["entry"] >= edges[g]) & (chosen["entry"] < edges[g + 1])])
            seen[g] += 1
    records = [pd.concat(p) if p else pd.DataFrame(columns=["ret"]) for p in paths]
    means = [float(p["ret"].mean()) if len(p) else float("nan") for p in records]
    return {"paths": [[int(len(p)), _r(m)] for p, m in zip(records, means)],
            "profitable": int(sum(m > 0 for m in means)), "embargo_hours": round(embargo / pd.Timedelta(hours=1), 1)}


def cpcv_reason(result: Dict[str, Any]) -> Optional[str]:
    n = len(result["paths"])
    if result["profitable"] == n:
        return None
    return f"CPCV: {result['profitable']} of {n} out-of-sample paths profitable (needs all {n})"


def _r(x: Any) -> Optional[float]:
    return round(float(x), 5) if x is not None and np.isfinite(x) else None


def pbo(trades: pd.DataFrame, configs: Sequence[str]) -> Dict[str, Any]:
    """compute_pbo of the settings tried on their weekly returns (% of capital), markets pooled. A setting without a
    trade counts as a flat line. Its pbo and best_loses_out_of_sample are None when it cannot be measured (one
    setting, or too few weeks)."""
    if trades.empty:
        return {"pbo": None, "best_loses_out_of_sample": None}
    week = trades["exit"].dt.tz_convert(None).dt.to_period("W")
    weekly = trades.assign(week=week).pivot_table(index="week", columns="config", values="ret", aggfunc="sum",
                                                  fill_value=0.0)
    return compute_pbo(weekly.reindex(columns=list(configs), fill_value=0.0).to_numpy())


def overfit_reason(result: Dict[str, Any], settings_tried: int) -> Optional[str]:
    loses = result.get("best_loses_out_of_sample")
    if loses is None or loses <= MAX_BEST_LOSES:
        return None
    return (f"the best of {settings_tried} settings on half the weeks loses on the other half in {loses:.0%} of the "
            f"splits (needs {MAX_BEST_LOSES:.0%} or less; PBO {result.get('pbo')})")


def _p(returns: Sequence[float]) -> float:
    """The validator's bootstrap p as (hits + 1) / (draws + 1): its own share can be 0, which BH would always keep."""
    if len(returns) < 2:
        return 1.0
    share = float(run_permutation_test(list(returns), N_PERMUTATIONS_DEFAULT)["p_value"])
    return (round(share * N_PERMUTATIONS_DEFAULT) + 1) / (N_PERMUTATIONS_DEFAULT + 1)


def judge(trades: pd.DataFrame, sheet: Dict[str, Any], prior_trials: int, family: Sequence[float]) -> Dict[str, Any]:
    """Verdict of the walk-forward and of the selection; reasons empty when every criterion passes.

    prior_trials: every trial made before this run (validator.validation_trials(), the lab's included)."""
    all_settings = settings(sheet)
    near = {key(s): neighbours(s, sheet) for s in all_settings}
    default = key(defaults(sheet))
    start = trades["entry"].min() if len(trades) else HOLDOUT_START
    oos, windows = walk_forward(trades, near, default, start)
    reasons = [f"test window {w['test_start']} to {w['test_end']}: {w['trades']} trades (needs {MIN_TRADES})"
               for w in windows if w["trades"] < MIN_TRADES]
    if not windows:
        reasons.append("not one full walk-forward window before the final period")

    by_symbol = oos.groupby("symbol")["ret"].agg(["size", "mean"]).reindex(sheet["markets"])
    by_symbol["size"] = by_symbol["size"].fillna(0).astype(int)
    reasons += [f"{s}: {n} test trades (needs {MIN_TRADES})" for s, n in by_symbol["size"].items() if n < MIN_TRADES]
    mean, p = float(oos["ret"].mean()) if len(oos) else float("nan"), _p(oos["ret"])
    if not (mean > 0 and p < P_MAX):
        reasons.append(f"test record {_r(mean)} % a trade, bootstrap p {p:.3f} (needs above 0 and p under {P_MAX})")
    good_symbols = int(((by_symbol["size"] >= MIN_TRADES) & (by_symbol["mean"] > 0)).sum())
    if good_symbols < MIN_GOOD:
        reasons.append(f"profitable on {good_symbols} market(s) of {len(by_symbol)} (needs {MIN_GOOD})")
    by_year = oos.groupby(oos["entry"].dt.year)["ret"].agg(["size", "mean"])
    good_years = int(((by_year["size"] >= MIN_YEAR_TRADES) & (by_year["mean"] > 0)).sum())
    if good_years < MIN_GOOD:
        reasons.append(f"profitable in {good_years} year(s) (needs {MIN_GOOD}, years of {MIN_YEAR_TRADES} trades or more)")
    stress = float(oos["stress"].mean()) if len(oos) else float("nan")
    if not stress > 0:
        reasons.append(f"with costs x{optimizer.COST_STRESS}: {_r(stress)} % a trade")

    trials = len(all_settings) * len(sheet["markets"])
    total_trials = prior_trials + trials
    dsr = float(deflated_sharpe(oos["ret"].tolist(), total_trials)) if len(oos) >= MIN_TRADES else 0.0
    if dsr < THRESHOLD_DEFLATED_SHARPE:
        reasons.append(f"Deflated Sharpe {dsr:.3f} at {total_trials} trials (needs {THRESHOLD_DEFLATED_SHARPE})")
    overfit = pbo(trades, [key(s) for s in all_settings])
    if why := overfit_reason(overfit, len(all_settings)):
        reasons.append(why)

    held = (trades["exit"] - trades["entry"]).max() if len(trades) else pd.Timedelta(0)   # embargo: longest trade
    folds = cpcv(lambda train: trades[trades["config"] == choose(trades, near, train(trades), default)[0]],
                 start, held)
    if why := cpcv_reason(folds):
        reasons.append(why)

    final, plateau = choose(trades, near, pd.Series(True, index=trades.index), default)
    if not plateau:
        reasons.append("no setting on a plateau over the whole search period (the sheet's own setting kept)")
    p_values = {k: _p(g["ret"]) for k, g in trades.groupby("config")}
    p_values.update({key(s): 1.0 for s in all_settings if key(s) not in p_values})   # no trade: nothing found
    kept = optimizer.benjamini_hochberg([*family, *p_values.values()], BH_Q)
    if not kept[len(family) + list(p_values).index(final)]:
        reasons.append(f"p {p_values[final]:.4f} of {final} dropped by Benjamini-Hochberg (q {BH_Q}) among "
                       f"{len(family) + len(p_values)} p-values")
    return {
        "reasons": reasons, "final": final, "kept_default": final == default, "plateau": plateau,
        "windows": windows, "cpcv": folds, "trials": trials, "total_trials": total_trials, "p_values": p_values,
        "oos": {"trades": int(len(oos)), "mean_pct": _r(mean), "p_value": round(p, 4), "stress_mean_pct": _r(stress),
                "deflated_sharpe": round(dsr, 4), "pbo": overfit.get("pbo"),
                "best_loses_out_of_sample": overfit.get("best_loses_out_of_sample"),
                "good_markets": good_symbols, "good_years": good_years,
                "by_market": {s: [int(r["size"]), _r(r["mean"])] for s, r in by_symbol.iterrows()},
                "by_year": {str(y): [int(r["size"]), _r(r["mean"])] for y, r in by_year.iterrows()}},
    }


# ── run ───────────────────────────────────────────────────────────────────────

def lab_p_values(records: Iterable[Dict[str, Any]]) -> List[float]:
    return [float(p) for r in records for h in r["history"] for p in (h["details"].get("p_values") or {}).values()]


def holdout_seen(record: Dict[str, Any]) -> Optional[int]:
    """The version that used the final period, if one did."""
    return next((h["version"] for h in record["history"] if h["details"].get("holdout") is not None), None)


def _holdout(sheet: Dict[str, Any], setting: Dict[str, float]) -> Dict[str, Any]:
    """The final period, warmed up on the bars before it (the validator itself stops at FORWARD_START)."""
    validator, name = StrategyValidator(), ingest.register(sheet, setting)
    rows = [_row(t, s) for s in sheet["markets"] for t in _trades(validator, name, s, start=HOLDOUT_START)]
    got = frame([[key(setting), *r] for r in rows])
    got = got[got["entry"] >= HOLDOUT_START]
    return {"trades": int(len(got)), "mean_pct": _r(got["ret"].mean()) if len(got) else None,
            "stress_mean_pct": _r(got["stress"].mean()) if len(got) else None,
            "by_market": {s: [int(len(g)), _r(g["ret"].mean())] for s, g in got.groupby("symbol")}}


def run(name: str, family: Sequence[float] = (), markets: Optional[Sequence[str]] = None,
        collect_fn: Callable[..., pd.DataFrame] = collect) -> Dict[str, Any]:
    """Search, judge and record a candidate's verdict. family: the p-values best_per_symbol picks from."""
    record = registry.load(name)
    if record["status"] != "candidate":
        raise ValueError(f"{name} is {record['status']}: only a candidate is searched")
    sheet = record["versions"][-1]["sheet"]
    others = registry.all_records()   # every earlier run, this strategy's older versions included
    trades = collect_fn(record, markets)
    verdict = judge(trades, sheet, validation_trials(), [*family, *lab_p_values(others)])
    reasons = verdict["reasons"]
    chosen = next(s for s in settings(sheet) if key(s) == verdict["final"])

    if not reasons:   # the validator's own controls on the kept setting, search period only
        validator = StrategyValidator(CutLoader(HOLDOUT_START))
        final_name = ingest.register(sheet, chosen)
        results = {s: validator.validate(final_name, s) for s in sheet["markets"]}
        verdict["validation"] = {s: {k: r["tests"].get(k) for k in (
            "in_sample_trades", "in_sample_sharpe", "walk_forward_p_value", "deflated_sharpe",
            "random_entries_p_value", "years_positive_share", "exits_20pct_positive_share", "approved")}
            for s, r in results.items()}
        beat_random = [s for s, r in results.items()
                       if (r["tests"].get("random_entries_p_value") or 1.0) < P_MAX
                       and (verdict["oos"]["by_market"][s][1] or 0) > 0]
        if len(beat_random) < MIN_GOOD:
            reasons.append(f"random entries reach the result: beaten on {len(beat_random)} market(s) (needs {MIN_GOOD})")

    if not reasons:   # once, never again
        seen = holdout_seen(record)
        if seen is not None:
            reasons.append(f"the final period was already used by version {seen}")
        else:
            hold = verdict["holdout"] = _holdout(sheet, chosen)
            if hold["trades"] < MIN_TRADES or not (hold["mean_pct"] or 0) > 0 or not (hold["stress_mean_pct"] or 0) > 0:
                reasons.append(f"final period: {hold['trades']} trades, {hold['mean_pct']} % a trade, "
                               f"{hold['stress_mean_pct']} with costs x{optimizer.COST_STRESS}")

    status = "rejected" if reasons else "validated"
    text = ("; ".join(reasons) if reasons else
            f"every criterion passed with {verdict['final']}"
            + (" (the sheet's own setting)" if verdict["kept_default"] else "")
            + f"; final period {verdict['holdout']['mean_pct']} % a trade on {verdict['holdout']['trades']} trades")
    details = json.loads(json.dumps(verdict, default=lambda o: o.item()))   # numpy scalars -> JSON
    registry.record_verdict(name, "search", text, status=status, details=details)
    logger.info(f"[Lab] {name}: {status} — {text}")
    return details
