"""Tuning of the bot's own strategies, one setting a symbol, judged by strategy_validation/validator.py only.

The original strategy files are never changed. A setting gives values to a strategy's tuning parameters
(tune_params.json: named constants of its file, or a literal on one exact line of it). A setting is tried as a
variant: the original file's text with those values, loaded in memory under NAME__<hash>. A setting that wins and
passes every rule becomes a CHALOM copy: that text written to strategies/implementations/<name>_chalom_<symbol>.py
and registered as NAME_CHALOM_SYMBOL; the nightly validation runs it on its symbol and best_per_symbol may pick it
(owner, 2026-12-02).

For each symbol (owner's rules of 2026-12-02):
1. Search: from the file's own setting, one parameter at a time, every value tried with the others fixed; the best
   mean return a trade, smoothed with its neighbours on the axis (a plateau, not a peak), is kept if it beats the
   current setting by one standard error of its mean (MIN_GAIN at least);
   passes until nothing moves. Run first on the whole period before HOLDOUT_START: if the file's own setting stays,
   that is the result ("kept") and nothing else runs.
2. Walk-forward: the same search on each 24-month window alone, its setting traded on the next 6 months.
3. Rejected unless: MIN_TRADES test trades or more; profitable in 2 years or more; a mean above 0 with a bootstrap
   p under 0.05 and above the file's own setting on the same months; above 0 with costs x1.5; a Deflated Sharpe at
   every trial ever made; the best setting of half the weeks not losing on the other half too often
   (param_search.MAX_BEST_LOSES); the kept setting on a plateau (every neighbour at PLATEAU of it); its p kept by
   Benjamini-Hochberg among every lab trial and the pairs best_per_symbol picks from; then every CPCV path
   profitable (param_search.cpcv, the same search on 15 purged splits); random entries beaten (the validator's
   control).
4. The final period, once per strategy and symbol; then the copy.
"""
from __future__ import annotations

import ast
import importlib
import importlib.util
import inspect
import json
import logging
import re
import sys
import types
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import numpy as np
import pandas as pd

import strategies.implementations as _impls
from strategies.strategy_factory import StrategyFactory
from strategy_validation import optimizer
from strategy_validation.performance_calculator import deflated_sharpe
from strategy_validation.validator import THRESHOLD_DEFLATED_SHARPE, StrategyValidator, validation_trials

from . import param_search, registry, rust_rows

logger = logging.getLogger("strategy_lab.tune")

PARAMS_FILE = Path(__file__).with_name("tune_params.json")
MARKETS_FILE = Path(__file__).with_name("tune_markets.json")   # each symbol's own market (owner, 2026-12-16)
STORE_DIR = registry.TUNE_DIR
RUNS_DIR = param_search.RUNS_DIR / "tune"   # trades of each setting and symbol, so a stopped search resumes
IMPL_DIR = Path(_impls.__file__).parent
MAX_PASSES = 4
MIN_GAIN = 0.005          # % of the capital a trade a change must add at least (and one standard error)
MIN_TRADES = 30           # trades a setting needs on a training window, and test trades in all
HOLDOUT_MIN_TRADES = 10   # one symbol, twelve months
DONE = ("kept", "rejected", "copied")
REGISTER = re.compile(r'@StrategyFactory\.register\(\s*["\']([A-Za-z0-9_]+)["\']\s*\)')


# ── the parameter table and the file ──────────────────────────────────────────

def table() -> Dict[str, Dict[str, Any]]:
    return json.loads(PARAMS_FILE.read_text(encoding="utf-8"))


def source(name: str) -> Path:
    return Path(inspect.getsourcefile(StrategyFactory._strategy_registry[name]))


def _lines(spec: Dict[str, Any]) -> List[str]:
    return spec["line"] if isinstance(spec["line"], list) else [spec["line"]]


def _number(node: ast.AST) -> Optional[float]:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        inner = _number(node.operand)
        return None if inner is None else -inner
    return None


def _const_node(tree: ast.Module, name: str, const: str) -> Optional[ast.AST]:
    """The value of `const` as the registered class sees it: its own body, its bases in the file, then the module."""
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    bodies = [classes[c.__name__].body for c in StrategyFactory._strategy_registry[name].__mro__ if c.__name__ in classes]
    for body in bodies + [tree.body]:
        for n in body:
            target = (n.targets[0] if isinstance(n, ast.Assign) and len(n.targets) == 1 else
                      n.target if isinstance(n, ast.AnnAssign) else None)
            if isinstance(target, ast.Name) and target.id == const and n.value is not None and _number(n.value) is not None:
                return n.value
    return None


def _token(line: str, sub: str, old: str) -> Optional[tuple]:
    """(start, end) of the literal `old` inside `sub`, inside `line`, when it is there exactly once."""
    at = line.find(sub)
    hits = [m for m in re.finditer(rf"(?<![\w.]){re.escape(old)}(?![\w.])", sub)]
    return (at + hits[0].start(), at + hits[0].end()) if at >= 0 and len(hits) == 1 else None


def current(name: str, spec: Dict[str, Any], text: Optional[str] = None) -> Optional[float]:
    text = text or source(name).read_text(encoding="utf-8")
    if "const" in spec:
        node = _const_node(ast.parse(text), name, spec["const"])
        return None if node is None else float(_number(node))
    return float(spec["old"])


def check(name: str) -> List[str]:
    """Parameters of the strategy's table entry that do not apply to its file today, and why: the search leaves
    them out and tunes the others."""
    if name not in StrategyFactory._strategy_registry:
        return [f"{name} is not a registered strategy"]
    text, out = source(name).read_text(encoding="utf-8"), []
    lines = text.splitlines()
    for key, spec in table()[name]["params"].items():
        if "const" in spec:
            if current(name, spec, text) is None:
                out.append(f"{key}: no numeric constant {spec['const']} for {name} in {source(name).name}")
        else:
            for sub in _lines(spec):
                found = [ln for ln in lines if sub in ln]
                if len(found) != 1 or _token(found[0], sub, spec["old"]) is None:
                    out.append(f"{key}: {sub!r} is not one line holding {spec['old']} once ({len(found)} lines)")
        values = spec.get("values") or []
        if len(values) < 2 or not all(isinstance(v, (int, float)) for v in values):
            out.append(f"{key}: needs two numeric values or more")
        was = current(name, spec, text)
        whole = (was is not None and float(was).is_integer() and "." not in spec.get("old", "")
                 and not spec.get("float"))   # "float": a multiple written 2 that may become 1.75
        if whole and "const" in spec and isinstance(_number(_const_node(ast.parse(text), name, spec["const"])), float):
            whole = False   # written 62.0: a float constant
        if whole and not all(float(v).is_integer() for v in values):
            out.append(f"{key}: the file holds a whole number, every value must be one")
    return out


@lru_cache(maxsize=None)
def params(name: str) -> tuple:
    """(key, spec) of the parameters that apply to the file: those check() finds nothing wrong with."""
    bad = {p.split(":", 1)[0] for p in check(name)}
    return tuple((k, spec) for k, spec in table()[name]["params"].items() if k not in bad)


@lru_cache(maxsize=None)
def markets() -> Dict[str, Any]:
    return json.loads(MARKETS_FILE.read_text(encoding="utf-8"))


def market_values(name: str, symbol: Optional[str]) -> Dict[str, List[float]]:
    """The parameters whose values move on the symbol's own market (tune_markets.json), with those values. Hours
    ("session": start or end) move together by the market's offset, clipped to the day ("max" if lower); if a start
    would keep a single value (its window would begin the day before), none moves. An end held at midnight or at its
    "max" is kept: the window runs to there. Pips ("scale": "atr") are scaled by
    the symbol's volatility, whole numbers from 1."""
    if symbol is None:
        return {}
    m, out = markets(), {}
    session = m["symbols"].get(symbol)
    if session:
        offset = m["sessions"][session]["offset"]
        for k, spec in params(name):
            if "session" in spec:
                unit = 60 if spec.get("minutes") else 1
                lo, hi = (0, 24 * unit - 1) if spec["session"] == "start" else (unit, 24 * unit)
                hi = min(hi, spec.get("max", hi))
                out[k] = sorted({min(max(v + offset * unit, lo), hi) for v in spec["values"]})
        kinds = dict(params(name))
        if any(len(v) < 2 for k, v in out.items() if kinds[k]["session"] == "start"):
            out = {}
    scale = m["pip_scale"].get(symbol)
    for k, spec in params(name):
        if spec.get("scale") == "atr" and scale and scale != 1:
            out[k] = sorted({max(1, round(v * scale)) for v in spec["values"]})
    return out


def axes(name: str, symbol: Optional[str] = None) -> Dict[str, List[float]]:
    """Each parameter's values in order, the file's own value included; on the symbol's own market if given."""
    text = source(name).read_text(encoding="utf-8")
    moved = market_values(name, symbol)
    return {k: sorted({float(v) for v in moved.get(k, spec["values"])} | {current(name, spec, text)})
            for k, spec in params(name)}


def axes_digest(name: str, symbol: Optional[str] = None) -> str:
    return registry.fingerprint(axes(name, symbol))[:12]


def own_setting(name: str) -> Dict[str, float]:
    text = source(name).read_text(encoding="utf-8")
    return {k: current(name, spec, text) for k, spec in params(name)}


def key(setting: Dict[str, float]) -> str:
    return param_search.key(setting)


def _fmt(value: float, spec: Dict[str, Any], was: float) -> str:
    integral = float(value).is_integer() and ("old" not in spec or "." not in spec["old"]) and float(was).is_integer()
    return str(int(value)) if integral else repr(float(value))


def patch(name: str, setting: Dict[str, float]) -> str:
    """The strategy's file text with the setting's values. The file itself is never written."""
    text = source(name).read_text(encoding="utf-8")
    tree, lines = ast.parse(text), text.splitlines(keepends=True)
    edits = []   # (line index, start column, end column, new text)
    specs = dict(params(name))
    for k, value in setting.items():
        spec = specs[k]
        new = _fmt(value, spec, current(name, spec, text))
        if "const" in spec:
            node = _const_node(tree, name, spec["const"])
            edits.append((node.lineno - 1, node.col_offset, node.end_col_offset, new))
        else:
            for sub in _lines(spec):
                i = next(j for j, ln in enumerate(lines) if sub in ln)
                start, end = _token(lines[i], sub, spec["old"])
                edits.append((i, start, end, new))
    for i, start, end, new in sorted(edits, reverse=True):
        lines[i] = lines[i][:start] + new + lines[i][end:]
    return "".join(lines)


def _exec(name: str, code: str, modname: str, filename: str) -> type:
    """Run a copy of the strategy's module; the class it registers under `name`, the registry left as it was."""
    mod = types.ModuleType(modname)
    mod.__file__, mod.__package__ = filename, "strategies.implementations"
    sys.modules[modname] = mod
    before = dict(StrategyFactory._strategy_registry)
    try:
        exec(compile(code, filename, "exec"), mod.__dict__)
    finally:
        made = {k: v for k, v in StrategyFactory._strategy_registry.items() if before.get(k) is not v}
        StrategyFactory._strategy_registry.clear()
        StrategyFactory._strategy_registry.update(before)
    if name not in made:
        raise ValueError(f"{name}: its file does not register it with @StrategyFactory.register")
    StrategyFactory._scope_daily_state()
    StrategyFactory.scope_module(mod)   # its daily caps restart each simulated day, as the original's
    return made[name]


def variant(name: str, setting: Dict[str, float]) -> str:
    """The registered name trading this setting: the strategy itself at its own setting, else NAME__<hash>."""
    if setting == own_setting(name):
        return name
    vname = f"{name}__{registry.fingerprint(setting)[:10]}"
    if vname not in StrategyFactory._strategy_registry:
        cls = _exec(name, patch(name, setting), f"strategies.implementations._tune_{vname.lower()}", str(source(name)))
        StrategyFactory.register(vname)(cls)
    return vname


# ── trades and search ─────────────────────────────────────────────────────────

_frames: Dict[tuple, pd.DataFrame] = {}


def trades(validator: StrategyValidator, name: str, setting: Dict[str, float], symbol: str) -> pd.DataFrame:
    """Trades of one setting on one symbol before HOLDOUT_START, simulated once and saved."""
    fp = registry.fingerprint(setting)[:12]
    if (name, fp, symbol) not in _frames:
        path = RUNS_DIR / name / f"{fp}_{symbol}.json"
        if not path.exists():
            rust_rows.save(path, symbol, setting, lambda: [param_search._row(t, symbol) for t in param_search._trades(
                validator, variant(name, setting), symbol)], name=name)
        df = pd.DataFrame(json.loads(path.read_text(encoding="utf-8")), columns=["symbol", "entry", "exit", "ret", "stress"])
        for col in ("entry", "exit"):
            df[col] = pd.to_datetime(df[col], utc=True)
        _frames[(name, fp, symbol)] = df
    return _frames[(name, fp, symbol)]


def _mean(df: pd.DataFrame, mask: pd.Series) -> float:
    return float(df["ret"][mask].mean()) if int(mask.sum()) >= MIN_TRADES else float("nan")


def descend(evaluate: Callable[[Dict[str, float]], pd.DataFrame], ax: Dict[str, List[float]], start: Dict[str, float],
            use: Callable[[pd.DataFrame], pd.Series]) -> Dict[str, float]:
    """One parameter at a time from `start`, passes until nothing moves, on the trades `use` keeps."""
    cur = dict(start)
    for _ in range(MAX_PASSES):
        moved = False
        for p, values in ax.items():
            plain, noise = {}, float("nan")
            for v in values:
                df = evaluate({**cur, p: v})
                mask = use(df)
                plain[v] = _mean(df, mask)
                if v == cur[p] and int(mask.sum()) >= MIN_TRADES:   # a move must beat the current mean's own noise
                    noise = float(df["ret"][mask].std(ddof=1) / np.sqrt(mask.sum()))
            smooth = {}
            for i, v in enumerate(values):   # a value scores with its neighbours: a plateau, not a peak
                near = [plain[values[j]] for j in (i - 1, i, i + 1) if 0 <= j < len(values)]
                smooth[v] = float(np.nanmean(near)) if np.isfinite(plain[v]) else float("nan")
            now = cur[p]
            gain = max(MIN_GAIN, noise) if np.isfinite(noise) else MIN_GAIN
            best, bar = now, (smooth[now] if np.isfinite(smooth[now]) else 0.0) + gain
            for v in values:
                if v != now and np.isfinite(smooth[v]) and smooth[v] >= bar:
                    best, bar = v, smooth[v]
            if best != now:
                cur[p], moved = best, True
        if not moved:
            break
    return cur


def _neighbours(setting: Dict[str, float], ax: Dict[str, List[float]]) -> List[Dict[str, float]]:
    out = []
    for p, values in ax.items():
        i = values.index(setting[p])
        out += [{**setting, p: values[j]} for j in (i - 1, i + 1) if 0 <= j < len(values)]
    return out


# ── the store ─────────────────────────────────────────────────────────────────

def _store_path(name: str) -> Path:
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{1,60}", name):
        raise ValueError(f"invalid strategy name {name!r}")
    return STORE_DIR / f"{name}.json"


def load_store(name: str) -> Dict[str, Any]:
    path = _store_path(name)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"name": name, "symbols": {}, "history": []}


def done(name: str, symbol: str) -> bool:
    """Judged on the symbol's axes of today: a verdict on other values (the table's, before the symbol had its own
    market's) leaves the unit to search again; the trials it made stay counted (registry.trials_total)."""
    entry = load_store(name)["symbols"].get(symbol, {})
    if entry.get("status") not in DONE:
        return False
    return entry.get("axes", axes_digest(name)) == axes_digest(name, symbol)   # no digest: judged on the table's


def _save(name: str, symbol: str, entry: Dict[str, Any], trials: int) -> None:
    with registry._locked():
        STORE_DIR.mkdir(parents=True, exist_ok=True)
        record = load_store(name)
        record["symbols"][symbol] = entry
        record["history"].append({k: entry[k] for k in ("at", "status", "reason")} | {"symbol": symbol, "trials": trials})
        path = _store_path(name)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(path)


def lab_p_values() -> List[float]:
    """p of every setting the lab has tried: the sheets' and the tuning's."""
    tuned = [float(p) for f in (STORE_DIR.glob("*.json") if STORE_DIR.exists() else [])
             for e in json.loads(f.read_text(encoding="utf-8"))["symbols"].values()
             for p in (e.get("details", {}).get("p_values") or {}).values()]
    return param_search.lab_p_values(registry.all_records()) + tuned


# ── one strategy on one symbol ────────────────────────────────────────────────

def tag(symbol: str) -> str:
    return symbol.upper().replace(".", "_")


def write_copy(name: str, symbol: str, setting: Dict[str, float]) -> str:
    """The CHALOM copy: the file's text with the setting, registered as NAME_CHALOM_SYMBOL only."""
    copy = f"{name}_CHALOM_{tag(symbol)}"

    def rename(m: re.Match) -> str:
        return (f'@StrategyFactory.register("{copy}")' if m.group(1) == name
                else f"@(lambda cls: cls)  # {m.group(1)}: not part of this copy")

    code = REGISTER.sub(rename, patch(name, setting))
    header = (f"# CHALOM copy of {source(name).name}: {name} for {symbol} with the setting strategy_lab validated on "
              f"{datetime.now(timezone.utc):%Y-%m-%d}\n# ({key(setting)}). The original file is untouched; the nightly "
              f"validation runs this copy on {symbol}.\n")
    dest = IMPL_DIR / f"{name.lower()}_chalom_{tag(symbol).lower()}.py"
    dest.write_text(header + code, encoding="utf-8")
    import_copy(copy, dest)
    return copy


def import_copy(copy: str, path: Optional[Path] = None) -> None:
    """Register a copy in this process (the backend's after a run: paper, live and best_per_symbol see it at once)."""
    if copy in StrategyFactory._strategy_registry:
        return
    path = path or next(IMPL_DIR.glob(f"*_chalom_{copy.split('_CHALOM_', 1)[1].lower()}.py"))
    spec = importlib.util.spec_from_file_location(f"strategies.implementations.{path.stem}", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    if copy not in StrategyFactory._strategy_registry:
        raise ValueError(f"{path.name} does not register {copy}")


def run_unit(name: str, symbol: str, family: List[float]) -> Dict[str, Any]:
    """Search, judge and record one strategy on one symbol. family: the p of the pairs best_per_symbol picks from."""
    entry = load_store(name)["symbols"].get(symbol, {})
    if done(name, symbol):
        return entry
    validator = StrategyValidator(param_search.CutLoader(param_search.HOLDOUT_START))
    ax, own = axes(name, symbol), own_setting(name)
    seen: Dict[str, Dict[str, float]] = {}

    def evaluate(setting: Dict[str, float]) -> pd.DataFrame:
        seen[registry.fingerprint(setting)[:12]] = setting
        return trades(validator, name, setting, symbol)

    everything = lambda df: pd.Series(True, index=df.index)   # noqa: E731
    final = descend(evaluate, ax, own, everything)
    reasons, details = [], {"own": own, "final": final}
    if final == own:
        status, text = "kept", f"the file's own setting stayed the best of {len(seen)} settings tried"
    else:
        own_df = evaluate(own)
        start = own_df["entry"].min() if len(own_df) else param_search.HOLDOUT_START
        parts, own_parts, windows = [], [], []
        for a, t0, t1 in optimizer._windows(pd.DatetimeIndex([start, param_search.HOLDOUT_START])):
            if t1 > param_search.HOLDOUT_START:
                break
            chosen = descend(evaluate, ax, own, lambda df: (df["entry"] >= a) & (df["exit"] < t0))
            test = evaluate(chosen)
            parts.append(test[(test["entry"] >= t0) & (test["entry"] < t1)])
            own_parts.append(own_df[(own_df["entry"] >= t0) & (own_df["entry"] < t1)])
            windows.append({"test_start": str(t0.date()), "setting": key(chosen), "own": chosen == own,
                            "trades": int(len(parts[-1])), "mean_pct": param_search._r(parts[-1]["ret"].mean())})
        oos = pd.concat(parts) if parts else own_df.iloc[:0]
        own_oos = pd.concat(own_parts) if own_parts else own_df.iloc[:0]
        mean = float(oos["ret"].mean()) if len(oos) else float("nan")
        own_mean = float(own_oos["ret"].mean()) if len(own_oos) else 0.0
        p = param_search._p(oos["ret"])
        by_year = oos.groupby(oos["entry"].dt.year)["ret"].agg(["size", "mean"])
        good_years = int(((by_year["size"] >= param_search.MIN_YEAR_TRADES) & (by_year["mean"] > 0)).sum())
        stress = float(oos["stress"].mean()) if len(oos) else float("nan")
        total_trials = validation_trials() + len(seen)
        tried = pd.concat([trades(validator, name, s, symbol).assign(config=fp) for fp, s in seen.items()])
        dsr = float(deflated_sharpe(oos["ret"].tolist(), total_trials)) if len(oos) >= MIN_TRADES else 0.0
        if len(oos) < MIN_TRADES:
            reasons.append(f"{len(oos)} test trades (needs {MIN_TRADES})")
        if good_years < 2:
            reasons.append(f"profitable in {good_years} year(s) (needs 2)")
        if not (mean > 0 and p < param_search.P_MAX):
            reasons.append(f"test record {param_search._r(mean)} % a trade, p {p:.3f}")
        if not mean > own_mean:
            reasons.append(f"no better than the file's own setting on the same months ({param_search._r(own_mean)} %)")
        if not stress > 0:
            reasons.append(f"with costs x{optimizer.COST_STRESS}: {param_search._r(stress)} % a trade")
        if dsr < THRESHOLD_DEFLATED_SHARPE:
            reasons.append(f"Deflated Sharpe {dsr:.3f} at {total_trials} trials")
        overfit = param_search.pbo(tried, list(seen))
        if why := param_search.overfit_reason(overfit, len(seen)):
            reasons.append(why)
        best = _mean(evaluate(final), everything(evaluate(final)))
        weak = [key(nb) for nb in _neighbours(final, ax)
                if not _mean(evaluate(nb), everything(evaluate(nb))) >= param_search.PLATEAU * best]
        if not best > 0 or weak:
            reasons.append(f"not on a plateau: {len(weak)} neighbour(s) under {param_search.PLATEAU:.0%} of it")
        p_values = {fp: param_search._p(trades(validator, name, s, symbol)["ret"]) for fp, s in seen.items()}
        fam = [*family, *lab_p_values()]
        kept = optimizer.benjamini_hochberg([*fam, *p_values.values()], param_search.BH_Q)
        final_fp = registry.fingerprint(final)[:12]
        if not kept[len(fam) + list(p_values).index(final_fp)]:
            reasons.append(f"p {p_values[final_fp]:.4f} dropped by Benjamini-Hochberg among {len(kept)} p-values")
        if not reasons:   # 15 more searches, new settings simulated: only for a result nothing else rejects
            held = (tried["exit"] - tried["entry"]).max() if len(tried) else pd.Timedelta(0)   # embargo: longest trade
            details["cpcv"] = param_search.cpcv(lambda train: evaluate(descend(evaluate, ax, own, train)), start, held)
            if why := param_search.cpcv_reason(details["cpcv"]):
                reasons.append(why)
        if not reasons:
            controls = validator.validate(variant(name, final), symbol)["tests"]
            details["random_entries_p"] = controls.get("random_entries_p_value")
            if not (controls.get("random_entries_p_value") or 1.0) < param_search.P_MAX:
                reasons.append(f"random entries reach the result (p {controls.get('random_entries_p_value')})")
        if not reasons:   # once: a rejected search keeps it unused
            rows = [param_search._row(t, symbol) for t in param_search._trades(
                StrategyValidator(), variant(name, final), symbol, start=param_search.HOLDOUT_START)]
            hold = pd.DataFrame(rows, columns=["symbol", "entry", "exit", "ret", "stress"])
            hold = hold[pd.to_datetime(hold["entry"], utc=True) >= param_search.HOLDOUT_START]
            details["holdout"] = {"trades": int(len(hold)), "mean_pct": param_search._r(hold["ret"].mean()),
                                  "stress_mean_pct": param_search._r(hold["stress"].mean())}
            if len(hold) < HOLDOUT_MIN_TRADES or not hold["ret"].mean() > 0 or not hold["stress"].mean() > 0:
                reasons.append(f"final period: {len(hold)} trades, {details['holdout']['mean_pct']} % a trade")
        details.update({"windows": windows, "p_values": p_values, "total_trials": total_trials,
                        "oos": {"trades": int(len(oos)), "mean_pct": param_search._r(mean), "p_value": round(p, 4),
                                "own_mean_pct": param_search._r(own_mean), "stress_mean_pct": param_search._r(stress),
                                "deflated_sharpe": round(dsr, 4), "pbo": overfit.get("pbo"),
                                "best_loses_out_of_sample": overfit.get("best_loses_out_of_sample"),
                                "good_years": good_years}})
        if reasons:
            status, text = "rejected", "; ".join(reasons)
        else:
            details["copy"] = write_copy(name, symbol, final)
            status, text = "copied", f"{key(final)} beat the file's own setting: copy {details['copy']}"
    entry = {"status": status, "reason": text, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "setting": key(final), "own": key(own), "trials": len(seen), "axes": axes_digest(name, symbol),
             "copy": details.get("copy"), "details": json.loads(json.dumps(details, default=lambda o: o.item()))}
    _save(name, symbol, entry, len(seen))
    logger.info(f"[Lab] tune {name} x {symbol}: {status} — {text}")
    return entry


# ── page data ─────────────────────────────────────────────────────────────────

def options() -> List[Dict[str, Any]]:
    rows = []
    for name, entry in sorted(table().items()):
        problems = check(name)
        usable = [k for k, _ in params(name)] if name in StrategyFactory._strategy_registry else []
        rows.append({"name": name, "params": usable, "left_out": problems, "note": entry.get("note", ""),
                     "usable": bool(usable),
                     "done": sum(e.get("status") in DONE for e in load_store(name)["symbols"].values())})
    return rows


def results() -> List[Dict[str, Any]]:
    rows = []
    for path in sorted(STORE_DIR.glob("*.json")) if STORE_DIR.exists() else []:
        record = json.loads(path.read_text(encoding="utf-8"))
        for symbol, e in sorted(record["symbols"].items()):
            oos = e.get("details", {}).get("oos") or {}
            rows.append({"strategy": record["name"], "symbol": symbol, "status": e["status"], "reason": e["reason"],
                         "at": e["at"], "setting": e["setting"], "own": e["own"], "trials": e["trials"],
                         "copy": e.get("copy"), "test_trades": oos.get("trades"), "test_mean_pct": oos.get("mean_pct"),
                         "own_mean_pct": oos.get("own_mean_pct"), "deflated_sharpe": oos.get("deflated_sharpe")})
    order = {"copied": 0, "rejected": 1, "kept": 2}
    return sorted(rows, key=lambda r: (order.get(r["status"], 3), r["strategy"], r["symbol"]))
