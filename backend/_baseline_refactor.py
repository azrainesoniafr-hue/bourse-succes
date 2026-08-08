"""
Baseline de référence pour le refactoring (étape 0).

Exécute BacktestEngine sur des VRAIES données HistData (via CSVDataLoader)
pour 3 couples stratégie×symbole représentatifs, avec des paramètres
déterministes (slippage worst_case, seed fixe), puis écrit le résultat JSON
dans /app/_baseline_out.json (= backend/_baseline_out.json côté hôte).

Usage (dans le conteneur backend) :
    docker exec trading-bot-backend python _baseline_refactor.py
"""
import asyncio
import hashlib
import json
import random
import sys
from datetime import datetime

sys.path.insert(0, ".")

import pandas as pd  # noqa: E402

from backtesting.engine import BacktestEngine, BacktestConfig  # noqa: E402
from strategy_validation.data_loader import CSVDataLoader  # noqa: E402

OUT_PATH = "/app/_baseline_out.json"

START_DATE = "2025-12-01"
END_DATE = "2025-12-07"

CASES = [
    ("RSI", "EURUSD"),
    ("VolumeProfile_FTMO", "GBPJPY"),
    ("BB_SQUEEZE_SCALPING", "EURUSD"),
]

_TF_INT = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 16385, "H4": 16388, "D1": 16408}


class CSVProvider:
    """DataProvider minimal alimenté par les vraies données HistData."""

    def __init__(self):
        self.loader = CSVDataLoader()

    def get_timeframe_int(self, timeframe: str) -> int:
        return _TF_INT.get(timeframe, 16385)

    async def get_data(self, symbol, timeframe, start_date, end_date):
        df = self.loader.load(symbol, timeframe)
        if df is None or df.empty:
            return None
        start_ts = pd.Timestamp(start_date)
        if start_ts.tzinfo is None:
            start_ts = start_ts.tz_localize("UTC")
        end_ts = pd.Timestamp(end_date)
        if end_ts.tzinfo is None:
            end_ts = end_ts.tz_localize("UTC")
        out = df[(df.index >= start_ts) & (df.index <= end_ts)]
        if out.empty:
            return None
        return out.copy()


async def run_case(engine, strategy_name, symbol):
    cfg = BacktestConfig(
        strategy_name=strategy_name,
        symbol=symbol,
        timeframe="M15",
        start_date=START_DATE,
        end_date=END_DATE,
        initial_capital=100000.0,
        risk_per_trade=0.5,
        parameters=None,
        enable_spread=True,
        enable_slippage=True,
        slippage_mode="worst_case",  # déterministe
        execution_delay_bars=0,      # comportement actuel du moteur
    )
    result = await engine.run_backtest(cfg)
    d = result.to_dict() if hasattr(result, "to_dict") else vars(result)
    trades = d.get("trades", [])
    trades_json = json.dumps(trades, sort_keys=True, default=str)
    return {
        "strategy": strategy_name,
        "symbol": symbol,
        "total_trades": d.get("total_trades"),
        "win_rate": d.get("win_rate"),
        "total_return": d.get("total_return"),
        "final_capital": d.get("final_capital"),
        "max_drawdown": d.get("max_drawdown"),
        "sharpe_ratio": d.get("sharpe_ratio"),
        "profit_factor": d.get("profit_factor"),
        "trades_sha256": hashlib.sha256(trades_json.encode()).hexdigest(),
        "trades": trades,
    }


async def main():
    random.seed(42)
    engine = BacktestEngine(CSVProvider())
    results = []
    for strategy_name, symbol in CASES:
        print(f"[BASELINE] {strategy_name} x {symbol}", flush=True)
        try:
            r = await run_case(engine, strategy_name, symbol)
            r["status"] = "ok"
            print(f"  -> {r['total_trades']} trades, hash={r['trades_sha256'][:12]}", flush=True)
        except Exception as e:
            r = {"strategy": strategy_name, "symbol": symbol,
                 "status": "error", "error": str(e)}
            print(f"  -> ERROR: {e}", flush=True)
        results.append(r)

    payload = {
        "meta": {
            "start_date": START_DATE,
            "end_date": END_DATE,
            "timeframe": "M15",
            "initial_capital": 100000.0,
            "risk_per_trade": 0.5,
            "slippage_mode": "worst_case",
            "execution_delay_bars": 0,
            "seed": 42,
            "run_at": datetime.now().isoformat(),
        },
        "results": results,
    }
    with open(OUT_PATH, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, default=str)
    print(f"[DONE] {OUT_PATH}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
