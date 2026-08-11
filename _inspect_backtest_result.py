import sys
import asyncio
import json

sys.path.insert(0, 'backend')

from backtesting.engine import BacktestEngine, BacktestConfig
from backtesting.data_provider import DataProvider


async def main():
    cfg = BacktestConfig(
        strategy_name='SMC_ICT',
        symbol='EURUSD',
        timeframe='M15',
        start_date='2025-12-01',
        end_date='2025-12-07',
        initial_capital=100000,
        risk_per_trade=0.5,
        enable_spread=True,
        enable_slippage=True,
        slippage_mode='random',
        execution_delay_bars=0,
    )

    result = await BacktestEngine(DataProvider(use_mock=True)).run_backtest(cfg)
    d = result.to_dict() if hasattr(result, 'to_dict') else vars(result)

    print('KEYS', sorted(d.keys()))
    pick = {
        k: d.get(k)
        for k in [
            'total_trades', 'win_rate', 'win_rate_pct',
            'total_return_pct', 'total_return_percent',
            'max_drawdown_pct', 'max_drawdown_percent',
            'sharpe_ratio', 'sharpe', 'profit_factor', 'final_capital'
        ]
    }
    print('PICK', json.dumps(pick, ensure_ascii=False))


if __name__ == '__main__':
    asyncio.run(main())
