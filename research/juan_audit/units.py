"""Read only. Dollars per 1.0 of price per lot: MT5's own tick value against every table the bot uses."""
import asyncio
import logging
logging.disable(logging.CRITICAL)
from backtesting.engine import DEFAULT_EXECUTION, SYMBOL_EXECUTION, SWAP_PER_LOT
from mt5.bridge_client import MT5BridgeClient
from paper_trading.paper_engine import _pip_size, _pip_value_per_lot
from strategy_validation.validator import _SYMBOL_SPECS, _DEFAULT_SPEC
from trading.risk_manager import RiskManager as R

SYMS = ["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD", "AUDJPY", "XAUUSD",
        "XAGUSD", "US100.cash", "US500.cash", "US30.cash", "USOIL.cash", "UKOIL.cash", "BTCUSD"]


async def main():
    c = MT5BridgeClient()  # reads only: no connect, no login
    print(f"{'symbole':11s} {'prix':>10s} {'MT5 $/1.0':>11s} {'engine':>9s} {'valid.':>9s} {'paper':>9s} {'live fb':>9s}   "
          f"{'spread MT5':>10s} {'spread eng':>10s}  ecarts en %")
    for s in SYMS:
        i = await c.symbol_info(s)
        t = await c.symbol_info_tick(s)
        mt5 = float(i.trade_tick_value) / float(i.trade_tick_size)
        e = SYMBOL_EXECUTION.get(s, DEFAULT_EXECUTION)
        eng = e["pip_value_per_lot"] / e["pip_size"]
        v = _SYMBOL_SPECS.get(s, _DEFAULT_SPEC)
        val = v["pip_val"] / v["pip"]
        pap = _pip_value_per_lot(s, float(t.bid)) / _pip_size(s)
        fv, fs, _ = R._get_fallback_specs(s)
        fb = fv / fs
        sp = float(t.ask) - float(t.bid)
        gaps = " ".join(f"{(x / mt5 - 1) * 100:+6.1f}" for x in (eng, val, pap, fb))
        print(f"{s:11s} {t.bid:10.3f} {mt5:11.2f} {eng:9.1f} {val:9.1f} {pap:9.1f} {fb:9.1f}   {sp:10.5f} "
              f"{e['spread_pips'] * e['pip_size']:10.5f}  {gaps}   swap(long,short)={SWAP_PER_LOT.get(s)}")
    await c._session.close()

asyncio.run(main())
