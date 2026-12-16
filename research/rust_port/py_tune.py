"""The strategy lab's tuning judge (backend/strategy_lab/tune.py run_unit), Python against Rust (rust/src/tune.rs).

Read-only for the bot: the trades the tuning saved are copied first, and run_unit reads only the copy.
1. Snapshot (host):  cp -r backend/strategy_lab/runs/tune <dir>/tune_runs
                     cp backend/strategy_lab/tune/*.json <dir>/tune_store/   (which units to replay)
2. Python's verdicts, in an isolated copy of the backend image (docker run line in py_ref.py, <dir> as /scratch):
       python /scratch/py_tune.py run /scratch [synthetic]
   ("synthetic": the made-up units of SYNTHETIC instead, into synth.json, their trades into <dir>/synth_runs)
   writes units.json: for each strategy x symbol the tuning reached, its axes and own setting (read by tune.py from
   the strategy's file), and run_unit's entry. run_unit runs as it is, with these edges fixed so that the replay is
   deterministic and simulates nothing:
     - trades: read from the copy only; a setting that is not there stops the unit ({"missing": fingerprint});
     - validation_trials() and lab_p_values(): fixed numbers, written in units.json;
     - the validator's controls (random entries, only for a result nothing else rejects): random_entries_p_value
       None, so the unit is rejected there; the final period and the copy are never reached;
     - the store: kept in memory, each unit starting from an empty one.
3. rust/target/release/tune_judge <dir>/units.json <dir>/rs.json
4. python research/rust_port/py_tune.py compare <dir>/units.json <dir>/rs.json   (exit 1 on any difference)

Tuned settings simulated (a strategy whose stored trades are all older than the validator of 2026-12-09):
       python /scratch/py_tune.py sample /scratch NAME SYM,SYM
   each parameter at its lowest and highest value on the symbol's market, the others at the file's own, simulated by tune.trades into
   <dir>/sample_runs/NAME, with sample.json (units.json's layout) and sample_fresh.txt for rust's tune_rows.
"""
import json
import sys
from pathlib import Path

FAMILY = [0.0004, 0.003, 0.02, 0.2, 0.6]   # stands for the p-values best_per_symbol picks from


class Missing(Exception):
    pass


# Made-up units for the branches no stored unit reaches (a result nothing rejects: CPCV, then the controls):
# (strategy whose axes are used, symbol label, edge kind). Their trades are generated from the setting's fingerprint
# the first time the search asks for them and written next to the copy, so the Rust replay reads the same files.
SYNTHETIC = [("RSI", "ZZEDGE", "edge"), ("TREND_BREAKOUT_D1", "ZZEDGE", "edge"), ("RSI", "ZZCPCV", "cpcv"),
             ("MOMENTUM_CROSS_ASSET", "ZZEDGE", "edge"), ("ICHIMOKU_XAU_H1", "ZZFLAT", "flat")]


def synth_rows(name, setting, symbol, kind, axes):
    """900 trades from 2020 to the final period, the same times and noise for every setting (a smooth surface);
    the mean rises toward one value of each axis."""
    import random
    from datetime import datetime, timedelta, timezone
    q = 0.0
    for k, values in axes.items():   # 0 at the best value of each axis, down to -1 at the far end
        best = values[min(len(values) - 1, 1 + len(k) % (len(values) - 1))]
        q -= abs(values.index(setting[k]) - values.index(best)) / len(values)
    t0, t1 = datetime(2020, 1, 6, 8, tzinfo=timezone.utc), datetime(2025, 11, 1, tzinfo=timezone.utc)
    rows, n = [], 900
    for i in range(n):
        rnd = random.Random(f"{symbol}|{i}")
        entry = t0 + (t1 - t0) * (i / n) + timedelta(minutes=15 * rnd.randint(0, 40))
        exit_ = entry + timedelta(hours=rnd.choice([2, 7, 30, 80]))
        edge = 0.25 + 0.1 * q
        mean = {"edge": edge, "flat": 0.0, "cpcv": -edge if entry.year == 2023 else edge}[kind]
        ret = round(rnd.gauss(mean, 0.3), 6)
        rows.append([symbol, entry.isoformat(), exit_.isoformat(), ret, round(ret - 0.011, 6)])
    return rows


def run(root, synthetic=None):
    import logging
    sys.path.insert(0, "/app")
    logging.disable(logging.WARNING)
    root = Path(root)
    import pandas as pd
    from strategy_lab import param_search, registry, tune
    from strategy_validation import validator as validator_mod

    runs = root / ("synth_runs" if synthetic else "tune_runs")
    tune.RUNS_DIR = runs
    lab = param_search.lab_p_values(registry.all_records())
    trials = 37_779
    tune.validation_trials = lambda: trials
    tune.lab_p_values = lambda: list(lab)
    store = {}
    tune.load_store = lambda name: store.get(name) or {"name": name, "symbols": {}, "history": []}
    tune._save = lambda name, symbol, entry, n: None

    real_trades = tune.trades

    kinds = {(n, s): k for n, s, k in SYNTHETIC}

    asked = {}   # fingerprint -> setting of the current unit, for the simulation check (tune_rows)

    def trades(validator, name, setting, symbol):
        fp = registry.fingerprint(setting)[:12]
        asked.setdefault(fp, list(setting.items()))
        path = runs / name / f"{fp}_{symbol}.json"
        if not path.exists():
            if not synthetic:
                raise Missing(fp)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(synth_rows(name, setting, symbol, kinds[name, symbol], tune.axes(name, symbol))))
        return real_trades(validator, name, setting, symbol)

    tune.trades = trades
    validator_mod.StrategyValidator.validate = lambda self, name, symbol: {"tests": {"random_entries_p_value": None}}

    def no_holdout(*a, **k):
        raise AssertionError("the final period is never reached with controls at None")

    param_search._trades = no_holdout
    tune.write_copy = no_holdout

    units = []
    if synthetic:
        todo = [(n, s) for n, s, _ in SYNTHETIC]
    else:
        todo = [(path.stem, symbol) for path in sorted((root / "tune_store").glob("*.json"))
                for symbol in sorted(json.loads(path.read_text(encoding="utf-8"))["symbols"])]
    for name, symbol in todo:
        # pairs, not objects: the order is the search's (serde_json would sort an object's keys)
        unit = {"name": name, "symbol": symbol, "axes": list(tune.axes(name, symbol).items()),
                "own": list(tune.own_setting(name).items())}
        tune._frames.clear()
        asked.clear()
        try:
            entry = tune.run_unit(name, symbol, list(FAMILY))
            unit["entry"] = {k: v for k, v in entry.items() if k != "at"}
        except Missing as e:
            unit["missing"] = str(e)
        unit["settings"] = dict(asked)
        units.append(unit)
        print(name, symbol, unit.get("entry", {}).get("status") or f"missing {unit.get('missing')}", flush=True)
    head = {"validation_trials": trials, "lab_p_values": lab, "family": FAMILY,
            "holdout_start": param_search.HOLDOUT_START.isoformat(), "runs": runs.name}
    (root / ("synth.json" if synthetic else "units.json")).write_text(json.dumps({"header": head, "units": units}, allow_nan=False), encoding="utf-8")
    print(len(units), "units")


def same(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return float(a) == float(b)
    return a == b


def compare(py_path, rs_path):
    py = json.loads(Path(py_path).read_text(encoding="utf-8"))["units"]
    rs = json.loads(Path(rs_path).read_text(encoding="utf-8"))
    bad = 0
    from collections import Counter
    kinds = Counter()
    for u, r in zip(py, rs, strict=True):
        want = {k: u[k] for k in ("entry", "missing") if k in u}
        got = {k: r[k] for k in ("entry", "missing") if k in r}
        kinds[u.get("entry", {}).get("status", "missing")] += 1
        if not same(want, got):
            bad += 1
            if bad <= 3:
                print(f"DIFFERENT {u['name']} x {u['symbol']}\n  python {json.dumps(want)[:1500]}\n  rust   {json.dumps(got)[:1500]}")
    print(f"{len(py) - bad} identical, {bad} different, of {len(py)} units {dict(kinds)}")
    sys.exit(1 if bad else 0)


def sample(root, name, symbols):
    import logging
    sys.path.insert(0, "/app")
    logging.disable(logging.WARNING)
    root = Path(root)
    from strategy_lab import param_search, registry, tune
    from strategy_validation.validator import StrategyValidator

    tune.RUNS_DIR = root / "sample_runs"
    own = tune.own_setting(name)
    units, files = [], []
    for symbol in symbols.split(","):
        settings = [own] + [{**own, p: v} for p, values in tune.axes(name, symbol).items()   # the symbol's market's
                            for v in (min(values), max(values)) if v != own[p]]
        validator = StrategyValidator(param_search.CutLoader(param_search.HOLDOUT_START))
        asked = {}
        for setting in settings:
            fp = registry.fingerprint(setting)[:12]
            asked[fp] = list(setting.items())
            n = len(tune.trades(validator, name, setting, symbol))
            files.append(f"{name}/{fp}_{symbol}.json")
            print(name, symbol, fp, {k: v for k, v in setting.items() if v != own[k]}, n, "trades", flush=True)
        units.append({"name": name, "symbol": symbol, "settings": asked})
    head = {"holdout_start": param_search.HOLDOUT_START.isoformat(), "runs": "sample_runs"}
    (root / "sample.json").write_text(json.dumps({"header": head, "units": units}), encoding="utf-8")
    (root / "sample_fresh.txt").write_text("\n".join(files) + "\n", encoding="utf-8")


if __name__ == "__main__":
    {"run": run, "compare": compare, "sample": sample}[sys.argv[1]](*sys.argv[2:])
