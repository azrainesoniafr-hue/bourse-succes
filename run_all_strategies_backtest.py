import sys
import json
import asyncio
from datetime import datetime
from pathlib import Path
from numbers import Number

sys.path.insert(0, "backend")

from strategies.strategy_factory import StrategyFactory
from backtesting.engine import BacktestEngine, BacktestConfig
from backtesting.data_provider import make_backtest_data_provider

OUT_DIR = Path("backtest-data")
OUT_DIR.mkdir(exist_ok=True)

START_DATE = "2025-12-01"
END_DATE = "2025-12-07"
SYMBOL = "EURUSD"
TIMEFRAME = "M15"
INITIAL_CAPITAL = 100000
RISK_PER_TRADE = 0.5


def metric(d, canonical, legacy=None):
    v = d.get(canonical)
    if isinstance(v, Number):
        return v
    if legacy:
        lv = d.get(legacy)
        if isinstance(lv, Number):
            return lv
    return None


async def run_one(engine, strategy_name):
    cfg = BacktestConfig(
        strategy_name=strategy_name,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        start_date=START_DATE,
        end_date=END_DATE,
        initial_capital=INITIAL_CAPITAL,
        risk_per_trade=RISK_PER_TRADE,
        parameters=None,
    )
    try:
        result = await engine.run_backtest(cfg)
        d = result.to_dict() if hasattr(result, "to_dict") else vars(result)
        return {
            "strategy": strategy_name,
            "status": "ok",
            "total_trades": d.get("total_trades"),
            "win_rate": metric(d, "win_rate", "win_rate_pct"),
            "total_return": metric(d, "total_return", "total_return_pct"),
            "final_capital": d.get("final_capital"),
            "max_drawdown": metric(d, "max_drawdown", "max_drawdown_pct"),
            "sharpe_ratio": d.get("sharpe_ratio"),
            "error": None,
            "raw": d,
        }
    except Exception as e:
        return {
            "strategy": strategy_name,
            "status": "error",
            "total_trades": None,
            "win_rate": None,
            "total_return": None,
            "final_capital": None,
            "max_drawdown": None,
            "sharpe_ratio": None,
            "error": str(e),
            "raw": None,
        }


async def main():
    strategies = StrategyFactory.list_strategies()
    provider = make_backtest_data_provider()  # real HistData bars, never random ones
    engine = BacktestEngine(provider)

    results = []
    for s in strategies:
        print(f"[RUN] {s}")
        r = await run_one(engine, s)
        print(f"[{'OK' if r['status']=='ok' else 'KO'}] {s}")
        results.append(r)

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_json = OUT_DIR / f"all_strategies_backtest_{ts}.json"
    out_summary = OUT_DIR / f"all_strategies_backtest_{ts}_summary.json"

    payload = {
        "meta": {
            "symbol": SYMBOL,
            "timeframe": TIMEFRAME,
            "start_date": START_DATE,
            "end_date": END_DATE,
            "initial_capital": INITIAL_CAPITAL,
            "risk_per_trade": RISK_PER_TRADE,
            "run_at": datetime.now().isoformat(),
            "strategies_count": len(strategies),
        },
        "results": results,
    }

    summary = [
        {
            "strategy": r["strategy"],
            "status": r["status"],
            "total_trades": r["total_trades"],
            "win_rate": r["win_rate"],
            "total_return": r["total_return"],
            "max_drawdown": r["max_drawdown"],
            "error": r["error"],
        }
        for r in results
    ]

    out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    out_summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[DONE] {out_json}")
    print(f"[DONE] {out_summary}")


if __name__ == "__main__":
    asyncio.run(main())
