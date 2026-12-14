"""The backtest page's engine (backend/backtesting/engine.py BacktestEngine.run_backtest) against its Rust port.

  python research/rust_port/py_backtest.py cases <cases.json>          writes the case list (no Docker needed)
  python /scratch/py_backtest.py run <cases.json> <py.json>            in an isolated copy of the backend image:
    docker run --rm --network none --memory 2500m -e USE_REAL_MT5=false -e BACKTEST_DATA_PATH=/backtest-data
      -v <repo>/backend:/app:ro -v <repo>/backtest-data:/backtest-data:ro
      -v <repo>/FTMO_SMC_ICT_BEST.py:/app/FTMO_SMC_ICT_BEST.py:ro -v <scratch>:/scratch -w /app
      bot-emergeant-maine-dec-rentable-backend python /scratch/py_backtest.py run /scratch/cases.json /scratch/py.json
  rust/target/release/backtest <cases.json> backtest-data backend <rs.json>
  python research/rust_port/py_backtest.py compare <py.json> <rs.json>   exact equality, exit 1 on a difference

"run" calls the real run_backtest on CSVDataProvider; it only wraps StrategyFactory.create to record every answer of
the strategy, and keeps all the trades (the result holds the first 200). id, job_id and created_at are dropped.
"""
import json, math, sys, time
from pathlib import Path

STRATEGIES = [
    "RSI", "TREND_RSI_PULLBACK", "MovingAverage", "ASIAN_RANGE_BREAKOUT", "EMA_PULLBACK_TREND",
    "VWAP_INSTITUTIONAL_REVERSAL", "KILLZONE_ORDER_BLOCK", "ICT_SILVER_BULLET", "JUAN_SWING_FIB",
    "PAUL_COT_FUNDAMENTAL", "PEPIJN_PYRAMID", "CHOON_SCALP", "BB_SQUEEZE_SCALPING", "LIQUIDITY_SWEEP_REVERSAL",
    "ICT_KILLZONE_JUDAS", "MOMENTUM_CROSS_ASSET", "STATISTICAL_ARBITRAGE", "MACRO_NEWS_SNIPER", "TJR",
    "ORB_LONDON_OPEN", "TRADING_SASHA", "TREND_BREAKOUT_D1", "TRIPLE_RSI_MEAN_REVERSION", "VolumeProfile_FTMO",
    "ICHIMOKU_XAU_H1", "LONDON_BREAKOUT_XAU",
]
SYMBOLS = ["EURUSD", "USDJPY", "XAUUSD", "US100.cash", "BTCUSD"]
# Their live path in this engine (no precomputed column): `cases-live` writes their cases apart, the run is long.
LIVE_PATH = ["SMC_ICT_LIQUIDITY", "SMC_ICT", "SMC_ICT_BOOST", "SMC_ICT_BEST", "QNN_REGIME"]


def make_live_path_cases():
    cases = []
    for name in LIVE_PATH:
        for symbol in SYMBOLS:
            cfg = {"strategy_name": name, "symbol": symbol, "timeframe": "M15", "start_date": "2026-10-01",
                   "end_date": "2026-11-01"}
            cases.append({"id": f"{name}|{symbol}|M15|2026-10-01|2026-11-01|", "config": cfg})
    for name, symbol, tf, start, end, extra in (
            ("SMC_ICT_BEST", "GBPUSD", "M15", "2026-06-01", "2026-07-01", {}),
            ("SMC_ICT", "XAUUSD", "M15", "2026-08-01", "2026-09-01", {"seed": 7, "execution_delay_bars": 0}),
            ("QNN_REGIME", "GBPJPY", "M15", "2026-04-01", "2026-06-01", {}),
            ("QNN_REGIME", "AUDUSD", "M15", "2026-04-15", "2026-05-15", {"risk_per_trade": 1.0}),
            ("QNN_REGIME", "EURUSD", "H1", "2026-05-01", "2026-09-01", {}),
            # QNN signals are rare (19 of 180 symbol-months of 2026 have one, found with the Rust engine): months
            # where its model's direction reaches an order (Python takes about 3 min a month, minutes per bar grow
            # with the prefix)
            *(("QNN_REGIME", sym, "M15", f"2026-{m:02d}-01", f"2026-{m + 1:02d}-01", {})
              for sym, m in (("AUDUSD", 4), ("XAUUSD", 9), ("USDCHF", 6), ("US100.cash", 3), ("NZDUSD", 1),
                             ("GBPJPY", 9), ("EURUSD", 6), ("AUDJPY", 1)))):
        tag = ",".join(f"{k}={v}" for k, v in extra.items())
        cases.append({"id": f"{name}|{symbol}|{tf}|{start}|{end}|{tag}",
                      "config": {"strategy_name": name, "symbol": symbol, "timeframe": tf, "start_date": start,
                                 "end_date": end, **extra}})
    return cases


def make_cases():
    cases = []

    def add(name, symbol, tf, start, end, **extra):
        cfg = {"strategy_name": name, "symbol": symbol, "timeframe": tf, "start_date": start, "end_date": end, **extra}
        tag = ",".join(f"{k}={v}" for k, v in extra.items())
        cases.append({"id": f"{name}|{symbol}|{tf}|{start}|{end}|{tag}", "config": cfg})

    for name in STRATEGIES:
        for symbol in SYMBOLS:
            add(name, symbol, "M15", "2026-10-01", "2026-11-01")
    # The page's own timeframes for the strategies that are not on M15 there.
    for symbol in ("EURUSD", "XAUUSD"):
        add("TRIPLE_RSI_MEAN_REVERSION", symbol, "H4", "2026-01-01", "2026-11-01")
        add("STATISTICAL_ARBITRAGE", symbol, "H1", "2026-07-01", "2026-11-01")
        add("MOMENTUM_CROSS_ASSET", symbol, "D1", "2024-01-01", "2026-11-01")
        add("BB_SQUEEZE_SCALPING", symbol, "M5", "2026-10-15", "2026-11-01")
    # Execution settings: slippage modes, seeds, delays, risk, capital, costs off.
    for name in ("RSI", "TREND_RSI_PULLBACK", "EMA_PULLBACK_TREND", "TRADING_SASHA"):
        for symbol in ("EURUSD", "XAUUSD", "BTCUSD"):
            for extra in ({"slippage_mode": "worst_case"}, {"slippage_mode": "none"}, {"enable_slippage": False},
                          {"enable_spread": False}, {"seed": 7}, {"seed": 123456789}, {"execution_delay_bars": 3},
                          {"execution_delay_bars": 0}, {"risk_per_trade": 1.0}, {"risk_per_trade": 2.5},
                          {"initial_capital": 3000.0}, {"enable_commission": False, "enable_swap": False}):
                add(name, symbol, "M15", "2026-09-01", "2026-11-01", **extra)
    # A long run (the account's drawdown rule, swaps over weekends) and an unknown strategy.
    add("RSI", "XAUUSD", "M15", "2026-03-01", "2026-11-01")
    add("NO_SUCH_STRATEGY", "EURUSD", "M15", "2026-10-01", "2026-11-01")
    return cases


def run(cases_path, out_path):
    import asyncio, functools
    sys.path.insert(0, "/app")
    from backtesting.engine import BacktestEngine, BacktestConfig
    from backtesting.data_provider import CSVDataProvider
    from backtesting.metrics import BacktestMetrics
    from strategies.strategy_factory import StrategyFactory
    from strategy_validation.data_loader import CSVDataLoader
    from datetime import datetime

    # Reading an M1 file takes 15 to 90 s: keep the last three (the loader keeps every resampled frame anyway).
    CSVDataLoader._load_m1 = functools.lru_cache(maxsize=3)(CSVDataLoader._load_m1)

    answers = []
    original_create = StrategyFactory.create

    def create(*a, **k):
        s = original_create(*a, **k)
        if s is not None:
            analyze = s.analyze

            def recorded(*aa, **kk):
                r = analyze(*aa, **kk)
                bar = kk.get("df", aa[0] if aa else None).index[-1]
                hold = r.signal.name == "HOLD"
                answers.append([int(bar.timestamp()), r.signal.name, r.confidence,
                                None if hold else r.stop_loss, None if hold else r.take_profit])
                return r
            s.analyze = recorded
        return s
    StrategyFactory.create = create

    cases = json.loads(Path(cases_path).read_text())
    provider = CSVDataProvider()
    out = {}
    from strategies.implementations import qnn_regime_strategy
    for case in cases:
        answers.clear()
        # QNN's model lives in a module dict 24 h of wall clock, shared by every backtest (and live) of the process:
        # each case starts as a fresh process would
        qnn_regime_strategy._MODEL_CACHE.clear()
        cfg = BacktestConfig(**case["config"])
        engine = BacktestEngine(provider)
        kept = {}
        calc = engine._calculate_results

        def keep(trades, config, job_id, _calc=calc):
            kept["trades"] = [t.to_dict() for t in trades]
            years = (datetime.strptime(config.end_date, "%Y-%m-%d") - datetime.strptime(config.start_date, "%Y-%m-%d")).days / 365.25
            kept["metrics"] = BacktestMetrics(trades=trades, initial_capital=config.initial_capital, period_years=years).calculate()
            return _calc(trades, config, job_id)
        engine._calculate_results = keep
        t0 = time.monotonic()
        try:
            result = asyncio.run(engine.run_backtest(cfg)).to_dict()
            for k in ("id", "job_id", "created_at"):
                result.pop(k)
            out[case["id"]] = {"result": result, "metrics": kept["metrics"], "trades": kept["trades"], "answers": list(answers)}
            note = f"trades={len(kept['trades'])} answers={len(answers)}"
        except Exception as e:
            out[case["id"]] = {"error": f"{type(e).__name__}: {e}"}
            note = f"error {e}"
        print(f"{case['id']}: {time.monotonic() - t0:.1f}s {note}", flush=True)
        Path(out_path).write_text(json.dumps(out, default=float))   # each case saved as it ends


def same(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b or (isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def first_gap(a, b, path=""):
    if isinstance(a, dict) and isinstance(b, dict):
        if a.keys() != b.keys():
            return f"{path} keys {sorted(set(a) ^ set(b))}"
        for k in a:
            if not same(a[k], b[k]):
                return first_gap(a[k], b[k], f"{path}.{k}")
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return f"{path} length {len(a)} vs {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            if not same(x, y):
                return first_gap(x, y, f"{path}[{i}]")
    return f"{path}: Python {json.dumps(a)[:300]} | Rust {json.dumps(b)[:300]}"


def compare(py_path, rs_path):
    py, rs = (json.loads(Path(p).read_text(encoding="utf-8")) for p in (py_path, rs_path))
    bad = 0
    counts = {"cases": 0, "trades": 0, "answers": 0, "errors": 0}
    for cid, p in py.items():
        r = rs.get(cid)
        if r is None:
            print(f"MISSING in Rust: {cid}")
            bad += 1
            continue
        counts["cases"] += 1
        if "error" in p or "error" in r:
            if not ("error" in p and "error" in r):
                print(f"DIFFERENT {cid}: Python {p.get('error')} | Rust {r.get('error')}")
                bad += 1
            counts["errors"] += 1
            continue
        counts["trades"] += len(p["trades"])
        counts["answers"] += len(p["answers"])
        if not same(p, r):
            print(f"DIFFERENT {cid}: {first_gap(p, r)}")
            bad += 1
    print(f"{counts['cases'] - bad} identical, {bad} different, of {len(py)} cases "
          f"({counts['trades']} trades, {counts['answers']} answers, {counts['errors']} errors on both sides)")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "cases":
        Path(sys.argv[2]).write_text(json.dumps(make_cases(), indent=0))
        print(len(make_cases()), "cases")
    elif cmd == "cases-live":
        Path(sys.argv[2]).write_text(json.dumps(make_live_path_cases(), indent=0))
        print(len(make_live_path_cases()), "cases")
    elif cmd == "run":
        run(sys.argv[2], sys.argv[3])
    elif cmd == "compare":
        compare(sys.argv[2], sys.argv[3])
