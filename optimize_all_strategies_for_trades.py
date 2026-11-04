import sys
import json
import asyncio
import inspect
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, 'backend')

from backtesting.engine import BacktestEngine, BacktestConfig
from backtesting.data_provider import make_backtest_data_provider
from strategies.strategy_factory import StrategyFactory

OUT_DIR = Path('backtest-data')
OUT_DIR.mkdir(exist_ok=True)

INITIAL_CAPITAL = 100000.0
RISK_PER_TRADE = 0.5

# advanced realism
ENABLE_SPREAD = True
ENABLE_SLIPPAGE = True
SLIPPAGE_MODE = 'random'
EXECUTION_DELAY_BARS = 1

DISCOVERY_DAYS = 90
VALIDATION_DAYS = 365

SYMBOL_CANDIDATES = [
    'EURUSD', 'GBPUSD', 'USDJPY', 'GBPJPY', 'XAUUSD', 'US100.cash'
]
TIMEFRAME_CANDIDATES = ['M5', 'M15', 'H1']


def date_str(d):
    return d.strftime('%Y-%m-%d')


def range_dates(days):
    end = datetime.now().date()
    start = end - timedelta(days=days)
    return date_str(start), date_str(end)


def create_strategy_safe(strategy_name, symbol, timeframe):
    """Try to instantiate strategy with best-effort args based on signature."""
    cls = StrategyFactory._strategy_registry[strategy_name]
    sig = inspect.signature(cls.__init__)
    params = sig.parameters

    kwargs = {}
    if 'symbol' in params:
        kwargs['symbol'] = symbol
    if 'timeframe' in params:
        kwargs['timeframe'] = timeframe
    if 'params' in params:
        kwargs['params'] = None
    if 'config' in params:
        kwargs['config'] = None

    try:
        return cls(**kwargs)
    except Exception:
        # fallback to factory default
        return StrategyFactory.create(strategy_name)


async def run_backtest(engine, strategy_name, symbol, timeframe, start_date, end_date):
    cfg = BacktestConfig(
        strategy_name=strategy_name,
        symbol=symbol,
        timeframe=timeframe,
        start_date=start_date,
        end_date=end_date,
        initial_capital=INITIAL_CAPITAL,
        risk_per_trade=RISK_PER_TRADE,
        parameters=None,
        enable_spread=ENABLE_SPREAD,
        enable_slippage=ENABLE_SLIPPAGE,
        slippage_mode=SLIPPAGE_MODE,
        execution_delay_bars=EXECUTION_DELAY_BARS,
    )
    result = await engine.run_backtest(cfg)
    d = result.to_dict() if hasattr(result, 'to_dict') else vars(result)
    return d


def score_for_selection(d):
    trades = d.get('total_trades') or 0
    total_return = d.get('total_return') or 0
    sharpe = d.get('sharpe_ratio') or 0
    win_rate = d.get('win_rate') or 0
    # strong priority on producing trades, then quality
    return (1 if trades > 0 else 0, trades, total_return, sharpe, win_rate)


async def main():
    strategies = StrategyFactory.list_strategies()
    provider = make_backtest_data_provider()  # real HistData bars, never random ones
    engine = BacktestEngine(provider)

    d_start, d_end = range_dates(DISCOVERY_DAYS)
    v_start, v_end = range_dates(VALIDATION_DAYS)

    print(f'[INFO] strategies={len(strategies)}')
    print(f'[INFO] discovery={d_start}->{d_end} ({DISCOVERY_DAYS}d)')
    print(f'[INFO] validation={v_start}->{v_end} ({VALIDATION_DAYS}d)')

    rows = []

    for idx, strategy_name in enumerate(strategies, start=1):
        print(f'\n[STRATEGY {idx}/{len(strategies)}] {strategy_name}')

        best = None
        tested = []

        for symbol in SYMBOL_CANDIDATES:
            for timeframe in TIMEFRAME_CANDIDATES:
                try:
                    # instantiate once to quickly catch obvious incompatible configs
                    _ = create_strategy_safe(strategy_name, symbol, timeframe)
                    d = await run_backtest(engine, strategy_name, symbol, timeframe, d_start, d_end)
                    row = {
                        'strategy': strategy_name,
                        'symbol': symbol,
                        'timeframe': timeframe,
                        'status': 'ok',
                        'total_trades': d.get('total_trades'),
                        'win_rate': d.get('win_rate'),
                        'total_return': d.get('total_return'),
                        'final_capital': d.get('final_capital'),
                        'max_drawdown_pct': d.get('max_drawdown_pct'),
                        'sharpe_ratio': d.get('sharpe_ratio'),
                        'profit_factor': d.get('profit_factor'),
                        'error': None,
                    }
                    print(f"  [DISC] {symbol} {timeframe}: trades={row['total_trades']} return={row['total_return']} wr={row['win_rate']}")
                except Exception as e:
                    row = {
                        'strategy': strategy_name,
                        'symbol': symbol,
                        'timeframe': timeframe,
                        'status': 'error',
                        'total_trades': 0,
                        'win_rate': None,
                        'total_return': None,
                        'final_capital': None,
                        'max_drawdown_pct': None,
                        'sharpe_ratio': None,
                        'profit_factor': None,
                        'error': str(e),
                    }

                tested.append(row)

                if row['status'] == 'ok':
                    if best is None or score_for_selection(row) > score_for_selection(best):
                        best = row

        if best is None:
            best = {
                'strategy': strategy_name,
                'symbol': 'EURUSD',
                'timeframe': 'M15',
                'status': 'error',
                'total_trades': 0,
                'error': 'no valid discovery candidate',
            }

        # 1-year validation with selected combo
        try:
            vd = await run_backtest(
                engine,
                strategy_name,
                best['symbol'],
                best['timeframe'],
                v_start,
                v_end,
            )
            val = {
                'status': 'ok',
                'total_trades': vd.get('total_trades'),
                'winning_trades': vd.get('winning_trades'),
                'losing_trades': vd.get('losing_trades'),
                'win_rate': vd.get('win_rate'),
                'total_return': vd.get('total_return'),
                'final_capital': vd.get('final_capital'),
                'max_drawdown_pct': vd.get('max_drawdown_pct'),
                'sharpe_ratio': vd.get('sharpe_ratio'),
                'profit_factor': vd.get('profit_factor'),
                'total_spread_cost': vd.get('total_spread_cost'),
                'total_slippage_cost': vd.get('total_slippage_cost'),
                'error': None,
            }
            print(f"  [VAL] {best['symbol']} {best['timeframe']}: trades={val['total_trades']} return={val['total_return']} wr={val['win_rate']}")
        except Exception as e:
            val = {
                'status': 'error',
                'total_trades': None,
                'winning_trades': None,
                'losing_trades': None,
                'win_rate': None,
                'total_return': None,
                'final_capital': None,
                'max_drawdown_pct': None,
                'sharpe_ratio': None,
                'profit_factor': None,
                'total_spread_cost': None,
                'total_slippage_cost': None,
                'error': str(e),
            }
            print(f"  [VAL-ERR] {best['symbol']} {best['timeframe']}: {e}")

        rows.append({
            'strategy': strategy_name,
            'selected_symbol': best['symbol'],
            'selected_timeframe': best['timeframe'],
            'discovery_best': best,
            'discovery_all': tested,
            'validation_1y': val,
        })

    ok = [r for r in rows if r['validation_1y']['status'] == 'ok']
    ranked = sorted(
        ok,
        key=lambda r: (
            1 if (r['validation_1y'].get('total_trades') or 0) > 0 else 0,
            r['validation_1y'].get('total_return') if isinstance(r['validation_1y'].get('total_return'), (int, float)) else -10**9,
            r['validation_1y'].get('sharpe_ratio') if isinstance(r['validation_1y'].get('sharpe_ratio'), (int, float)) else -10**9,
            r['validation_1y'].get('win_rate') if isinstance(r['validation_1y'].get('win_rate'), (int, float)) else -10**9,
        ),
        reverse=True,
    )

    summary = []
    for r in ranked:
        v = r['validation_1y']
        summary.append({
            'strategy': r['strategy'],
            'symbol': r['selected_symbol'],
            'timeframe': r['selected_timeframe'],
            'total_trades': v.get('total_trades'),
            'win_rate': v.get('win_rate'),
            'total_return': v.get('total_return'),
            'final_capital': v.get('final_capital'),
            'max_drawdown_pct': v.get('max_drawdown_pct'),
            'sharpe_ratio': v.get('sharpe_ratio'),
            'profit_factor': v.get('profit_factor'),
            'total_spread_cost': v.get('total_spread_cost'),
            'total_slippage_cost': v.get('total_slippage_cost'),
        })

    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    out_full = OUT_DIR / f'optimize_all_strategies_for_trades_{ts}.json'
    out_summary = OUT_DIR / f'optimize_all_strategies_for_trades_{ts}_summary.json'

    out_full.write_text(json.dumps({
        'meta': {
            'run_at': datetime.now().isoformat(),
            'strategy_count': len(strategies),
            'symbol_candidates': SYMBOL_CANDIDATES,
            'timeframe_candidates': TIMEFRAME_CANDIDATES,
            'discovery_days': DISCOVERY_DAYS,
            'validation_days': VALIDATION_DAYS,
            'advanced_mode': {
                'enable_spread': ENABLE_SPREAD,
                'enable_slippage': ENABLE_SLIPPAGE,
                'slippage_mode': SLIPPAGE_MODE,
                'execution_delay_bars': EXECUTION_DELAY_BARS,
            },
        },
        'ranked': ranked,
        'all': rows,
    }, ensure_ascii=False, indent=2), encoding='utf-8')

    out_summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')

    with_trades = sum(1 for r in rows if (r['validation_1y'].get('total_trades') or 0) > 0)

    print(f'\n[DONE] {out_full}')
    print(f'[DONE] {out_summary}')
    print(f'[STATS] with_trades={with_trades}/{len(strategies)}')


if __name__ == '__main__':
    asyncio.run(main())
