"""The wiring of 2026-12-15 (lab, Backtest page) with the real Linux botcore (backend/bin/botcore) against Python.

In an isolated copy of the backend image, nothing written outside /tmp:
    docker run --rm --network none --memory 3000m -e USE_REAL_MT5=false -e BACKTEST_DATA_PATH=/backtest-data
      --tmpfs /app/logs -v <repo>/backend:/app:ro -v <repo>/backtest-data:/backtest-data:ro
      -v <repo>/FTMO_SMC_ICT_BEST.py:/app/FTMO_SMC_ICT_BEST.py:ro -v <repo>/research/rust_port:/rp:ro -w /app
      bot-emergeant-maine-dec-rentable-backend python /rp/wiring_e2e.py
1. lab: tune.trades and param_search.simulate_one as the lanes call them, botcore on and every file checked
   (CHECK_EVERY = 1): botcore writes it, Python simulates it again, rust_rows logs whether they are the same.
2. Backtest page: rust_shadow.botcore_backtest against `python -m strategy_validation.backtest_check`, compared as
   the nightly check compares them. Exit 1 on any difference.
"""
import asyncio
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, "/app")
from strategy_lab import param_search, registry, rust_rows, tune  # noqa: E402
from strategy_validation import rust_shadow  # noqa: E402
from strategy_validation.validator import StrategyValidator  # noqa: E402

TUNE = [("RSI", "EURUSD", 0), ("RSI", "EURUSD", 1), ("TJR", "XAUUSD", 0), ("MOMENTUM_CROSS_ASSET", "EURUSD", 0),
        ("TRIPLE_RSI_MEAN_REVERSION", "US100.cash", 1)]
SHEETS = 2   # registry records, first setting on the first market
BACKTESTS = [dict(strategy_name="RSI", symbol="EURUSD", timeframe="M15", start_date="2026-09-01", end_date="2026-11-01"),
             dict(strategy_name="TJR", symbol="XAUUSD", timeframe="M15", start_date="2026-08-01", end_date="2026-09-01"),
             dict(strategy_name="MovingAverage", symbol="USDJPY", timeframe="H1", start_date="2026-03-01",
                  end_date="2026-07-01"),
             dict(strategy_name="RSI", symbol="EURUSD", timeframe="M15", start_date="2026-09-01", end_date="2026-10-01",
                  parameters={"rsi_period": 10})]   # refused by botcore: Python's


def lab() -> int:
    tmp = Path("/tmp/wiring")
    tune.RUNS_DIR = tmp / "runs" / "tune"
    param_search.RUNS_DIR = tmp / "runs"
    rust_rows.CHECK_LOG = tmp / "check.jsonl"
    rust_rows.CHECK_EVERY = 1
    rust_rows.enabled = True
    validator = StrategyValidator(param_search.CutLoader(param_search.HOLDOUT_START))
    for name, symbol, k in TUNE:
        setting = dict(tune.own_setting(name))
        if k:   # one step away on the first axis
            p, values = next(iter(tune.axes(name).items()))
            setting[p] = next(v for v in values if v != setting[p])
        t = time.time()
        tune.trades(validator, name, setting, symbol)
        print(f"tune {name} {symbol} {setting}: {time.time() - t:.1f}s", flush=True)
    for record in registry.all_records()[:SHEETS]:
        sheet = record["versions"][-1]["sheet"]
        setting, symbol = param_search.settings(sheet)[0], sheet["markets"][0]
        t = time.time()
        param_search.simulate_one(validator, record, setting, symbol)
        print(f"sheet {sheet['name']} {symbol}: {time.time() - t:.1f}s", flush=True)
    rust_rows.stop()
    checks = rust_rows.checks_since("")
    bad = [c for c in checks if not c["same"]]
    print(f"lab: {len(checks) - len(bad)}/{len(checks)} files identical "
          f"({sum(c['python_trades'] for c in checks)} trades)", *(f"\n  DIFFERENT {c}" for c in bad), flush=True)
    return len(bad) + (len(checks) != len(TUNE) + SHEETS)


async def backtests() -> int:
    from backtesting.engine import BacktestConfig
    bad = 0
    for cfg in BACKTESTS:
        config = asdict(BacktestConfig(**cfg))
        t = time.time()
        try:
            rust = await rust_shadow.botcore_backtest(config, "job")
        except RuntimeError as exc:
            print(f"backtest {cfg}: botcore refused ({exc}): Python runs it", flush=True)
            bad += "parameters" not in cfg
            continue
        t_rust = time.time() - t
        proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "strategy_validation.backtest_check",
                                                    json.dumps(config), cwd="/app", stdout=asyncio.subprocess.PIPE)
        out, _ = await proc.communicate()
        python = json.loads(out)
        diffs = []
        rust_shadow._diff({k: v for k, v in rust.items() if k not in rust_shadow.BACKTEST_SKIP}, python, "", diffs)
        bad += bool(diffs)
        print(f"backtest {cfg['strategy_name']} {cfg['symbol']} {cfg['timeframe']}: "
              f"{'identical' if not diffs else f'DIFFERENT {diffs[:3]}'} ({python['total_trades']} trades, "
              f"Rust {t_rust:.1f}s, Python {time.time() - t - t_rust:.1f}s)", flush=True)
    return bad


if __name__ == "__main__":
    bad = lab() + asyncio.run(backtests())
    print("all identical" if not bad else f"{bad} difference(s)")
    sys.exit(1 if bad else 0)
