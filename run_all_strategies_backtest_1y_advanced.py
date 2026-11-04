import sys
import json
import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from numbers import Number

sys.path.insert(0, "backend")

from strategies.strategy_factory import StrategyFactory
from backtesting.engine import BacktestEngine, BacktestConfig
from backtesting.data_provider import make_backtest_data_provider

OUT_DIR = Path("backtest-data")
OUT_DIR.mkdir(exist_ok=True)

END_DATE = datetime.now().date()
START_DATE = END_DATE - timedelta(days=365)
SYMBOL = "EURUSD"
TIMEFRAME = "M15"
INITIAL_CAPITAL = 100000.0
RISK_PER_TRADE = 0.5

ENABLE_SPREAD = True
ENABLE_SLIPPAGE = True
SLIPPAGE_MODE = "random"
EXECUTION_DELAY_BARS = 1


def metric(d, canonical, legacy=None):
    v = d.get(canonical)
    if isinstance(v, Number):
        return v
    if legacy:
        lv = d.get(legacy)
        if isinstance(lv, Number):
            return lv
    return None


def fmt_date(d):
    return d.strftime("%Y-%m-%d")


async def run_one(engine, strategy_name):
    cfg = BacktestConfig(
        strategy_name=strategy_name,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        start_date=fmt_date(START_DATE),
        end_date=fmt_date(END_DATE),
        initial_capital=INITIAL_CAPITAL,
        risk_per_trade=RISK_PER_TRADE,
        parameters=None,
        enable_spread=ENABLE_SPREAD,
        enable_slippage=ENABLE_SLIPPAGE,
        slippage_mode=SLIPPAGE_MODE,
        execution_delay_bars=EXECUTION_DELAY_BARS,
    )

    try:
        result = await engine.run_backtest(cfg)
        d = result.to_dict() if hasattr(result, "to_dict") else vars(result)

        return {
            "strategy": strategy_name,
            "status": "ok",
            "total_trades": d.get("total_trades"),
            "winning_trades": d.get("winning_trades"),
            "losing_trades": d.get("losing_trades"),
            "win_rate": metric(d, "win_rate", "win_rate_pct"),
            "total_return": metric(d, "total_return", "total_return_pct"),
            "max_drawdown": metric(d, "max_drawdown", "max_drawdown_pct"),
            "sharpe_ratio": d.get("sharpe_ratio"),
            "profit_factor": d.get("profit_factor"),
            "final_capital": d.get("final_capital"),
            "error": None,
            "raw": d,
        }
    except Exception as e:
        return {
            "strategy": strategy_name,
            "status": "error",
            "total_trades": None,
            "winning_trades": None,
            "losing_trades": None,
            "win_rate": None,
            "total_return": None,
            "max_drawdown": None,
            "sharpe_ratio": None,
            "profit_factor": None,
            "final_capital": None,
            "error": str(e),
            "raw": None,
        }


def safe_num(v, fallback=-10**9):
    if isinstance(v, (int, float)):
        return v
    return fallback


async def main():
    strategies = StrategyFactory.list_strategies()
    provider = make_backtest_data_provider()  # real HistData bars, never random ones
    engine = BacktestEngine(provider)

    results = []
    total = len(strategies)

    print(f"[INFO] Strategies: {total}")
    print(f"[INFO] Period: {fmt_date(START_DATE)} -> {fmt_date(END_DATE)}")
    print(f"[INFO] Mode: advanced (spread={ENABLE_SPREAD}, slippage={ENABLE_SLIPPAGE}, slippage_mode={SLIPPAGE_MODE}, delay_bars={EXECUTION_DELAY_BARS})")

    for i, s in enumerate(strategies, start=1):
        print(f"[RUN {i}/{total}] {s}")
        r = await run_one(engine, s)
        state = "OK" if r["status"] == "ok" else "KO"
        print(f"[{state}] {s} | trades={r.get('total_trades')} | win_rate={r.get('win_rate')} | ret={r.get('total_return')}")
        results.append(r)

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_json = OUT_DIR / f"all_strategies_backtest_1y_advanced_{ts}.json"
    out_summary = OUT_DIR / f"all_strategies_backtest_1y_advanced_{ts}_summary.json"

    summary = [
        {
            "strategy": r["strategy"],
            "status": r["status"],
            "total_trades": r["total_trades"],
            "win_rate": r["win_rate"],
            "total_return": r["total_return"],
            "max_drawdown": r["max_drawdown"],
            "sharpe_ratio": r["sharpe_ratio"],
            "profit_factor": r["profit_factor"],
            "final_capital": r["final_capital"],
            "error": r["error"],
        }
        for r in results
    ]

    ranked = sorted(
        [x for x in summary if x["status"] == "ok"],
        key=lambda x: (safe_num(x.get("total_return")), safe_num(x.get("sharpe_ratio"), -10**6)),
        reverse=True,
    )

    payload = {
        "meta": {
            "symbol": SYMBOL,
            "timeframe": TIMEFRAME,
            "start_date": fmt_date(START_DATE),
            "end_date": fmt_date(END_DATE),
            "initial_capital": INITIAL_CAPITAL,
            "risk_per_trade": RISK_PER_TRADE,
            "advanced_mode": {
                "enable_spread": ENABLE_SPREAD,
                "enable_slippage": ENABLE_SLIPPAGE,
                "slippage_mode": SLIPPAGE_MODE,
                "execution_delay_bars": EXECUTION_DELAY_BARS,
            },
            "run_at": datetime.now().isoformat(),
            "strategies_count": len(strategies),
        },
        "ranked": ranked,
        "results": results,
    }

    out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    out_summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[DONE] {out_json}")
    print(f"[DONE] {out_summary}")


if __name__ == "__main__":
    asyncio.run(main())
