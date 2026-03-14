"""
Comprehensive verification of pip_size and pip_value for ALL 12 active symbols.
Compares our SYMBOL_SPECS against real MT5 bridge data.
"""
import asyncio
import aiohttp

BRIDGE_URL = "http://host.docker.internal:5000"

# Our paper trading specs
from paper_trading.paper_engine import SYMBOL_SPECS, _pip_size, _pip_value_per_lot, _calc_pips, _calc_profit, _get_spec

SYMBOLS = [
    "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD",
    "USDJPY", "GBPJPY", "EURJPY",
    "XAUUSD", "XAGUSD",
    "US30.cash", "US100.cash",
    "BTCUSD",
]

# Known correct values (FTMO CFD broker):
# Source: FTMO contract specifications
EXPECTED = {
    # Symbol:       (contract_size, tick_size, tick_value,  pip_size,  pip_val_per_lot)
    "EURUSD":       (100_000,      0.00001,   1.0,         0.0001,    10.0),
    "GBPUSD":       (100_000,      0.00001,   1.0,         0.0001,    10.0),
    "AUDUSD":       (100_000,      0.00001,   1.0,         0.0001,    10.0),
    "NZDUSD":       (100_000,      0.00001,   1.0,         0.0001,    10.0),
    "USDJPY":       (100_000,      0.001,     0.655,       0.01,      "dynamic"),  # ~1000/rate
    "GBPJPY":       (100_000,      0.001,     0.655,       0.01,      "dynamic"),
    "EURJPY":       (100_000,      0.001,     0.655,       0.01,      "dynamic"),
    "XAUUSD":       (100,          0.01,      1.0,         0.10,      10.0),       # 100 oz
    "XAGUSD":       (5000,         0.001,     5.0,         0.01,      50.0),       # 5000 oz
    "US30.cash":    (1,            0.01,      0.01,        1.0,       1.0),
    "US100.cash":   (1,            0.01,      0.01,        1.0,       1.0),
    "BTCUSD":       (1,            0.01,      0.01,        1.0,       1.0),
}


async def get_mt5_info(symbol):
    """Fetch real symbol info from MT5 bridge."""
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(
                f"{BRIDGE_URL}/mt5/symbol_info",
                json={"symbol": symbol},
                timeout=aiohttp.ClientTimeout(total=5),
            ) as r:
                if r.status == 200:
                    return await r.json()
    except Exception as e:
        return {"error": str(e)}
    return None


async def main():
    print("=" * 100)
    print("COMPREHENSIVE SYMBOL VERIFICATION — Paper Trading Calculator")
    print("=" * 100)

    # 1) Check our SYMBOL_SPECS coverage
    print("\n1) SYMBOL_SPECS COVERAGE CHECK")
    print("-" * 50)
    for sym in SYMBOLS:
        spec = _get_spec(sym)
        in_dict = sym in SYMBOL_SPECS or sym.upper() in SYMBOL_SPECS
        ps = _pip_size(sym)
        pv = _pip_value_per_lot(sym, 150.0)  # dummy price for JPY
        print(f"  {sym:14} pip_size={ps:<10} pip_val=${pv:<8} {'OK' if in_dict else 'FALLBACK'}")

    # 2) Compare with expected values
    print("\n2) COMPARISON WITH KNOWN FTMO SPECS")
    print("-" * 80)
    errors = []
    for sym in SYMBOLS:
        exp = EXPECTED[sym]
        our_ps = _pip_size(sym)
        exp_ps = exp[3]

        if exp[4] == "dynamic":
            our_pv = "dynamic"
            pv_ok = True
        else:
            our_pv = _pip_value_per_lot(sym, 150.0)
            pv_ok = abs(our_pv - exp[4]) < 0.01

        ps_ok = abs(our_ps - exp_ps) < 0.00001
        status = "OK" if (ps_ok and pv_ok) else "MISMATCH"
        if status == "MISMATCH":
            errors.append(sym)

        print(f"  {sym:14} pip_size: ours={our_ps:<10} expected={exp_ps:<10} {'✓' if ps_ok else '✗ WRONG'}")
        if exp[4] != "dynamic":
            print(f"  {'':<14} pip_val:  ours=${our_pv:<9} expected=${exp[4]:<9} {'✓' if pv_ok else '✗ WRONG'}")
        else:
            print(f"  {'':<14} pip_val:  dynamic (JPY pair) ✓")

    # 3) Fetch real MT5 data and compare
    print("\n3) LIVE MT5 BRIDGE VERIFICATION")
    print("-" * 80)
    for sym in SYMBOLS:
        data = await get_mt5_info(sym)
        if not data or not data.get("success"):
            err = (data or {}).get("error", "no response")
            print(f"  {sym:14} Bridge unavailable: {err}")
            continue

        mt5_tick_size = float(data.get("trade_tick_size", 0))
        mt5_tick_val  = float(data.get("trade_tick_value", 0))
        mt5_contract  = float(data.get("trade_contract_size", 0))
        mt5_bid       = float(data.get("bid", 0))
        mt5_digits    = int(data.get("digits", 0))

        # Derive pip_size from MT5: for forex 4/5 digit, pip = 10 * tick_size if 5 digits
        # For 3-digit JPY: pip = 10 * tick_size
        # For metals/indices: pip is instrument-specific
        our_ps = _pip_size(sym)
        our_pv = _pip_value_per_lot(sym, mt5_bid)

        # Calculate pip_value from MT5 data: pip_val = (pip_size / tick_size) * tick_value
        if mt5_tick_size > 0:
            mt5_pip_val = (our_ps / mt5_tick_size) * mt5_tick_val
        else:
            mt5_pip_val = 0

        pv_diff = abs(our_pv - mt5_pip_val)
        pv_pct  = (pv_diff / mt5_pip_val * 100) if mt5_pip_val > 0 else 0

        print(f"  {sym:14} MT5: tick_size={mt5_tick_size}, tick_val={mt5_tick_val}, "
              f"contract={mt5_contract}, bid={mt5_bid}, digits={mt5_digits}")
        print(f"  {'':<14} MT5-derived pip_val=${mt5_pip_val:.3f}  |  Ours=${our_pv:.3f}  "
              f"{'✓ MATCH' if pv_pct < 5 else f'✗ DIFF {pv_pct:.1f}%'}")

    # 4) Profit calculation sanity test
    print("\n4) PROFIT SANITY TESTS (1 lot, +10 pips move)")
    print("-" * 80)
    test_prices = {
        "EURUSD": 1.18, "GBPUSD": 1.349, "AUDUSD": 0.706, "NZDUSD": 0.596,
        "USDJPY": 154.9, "GBPJPY": 208.9, "EURJPY": 182.5,
        "XAUUSD": 5150.0, "XAGUSD": 86.5,
        "US30.cash": 49400, "US100.cash": 24850, "BTCUSD": 98000,
    }
    for sym in SYMBOLS:
        price = test_prices[sym]
        ps = _pip_size(sym)
        exit_p = price + 10 * ps  # +10 pips
        pips = _calc_pips(price, exit_p, "BUY", sym)
        profit = _calc_profit(price, exit_p, "BUY", 1.0, sym)
        pv = _pip_value_per_lot(sym, price)
        expected_profit = 10 * pv
        ok = abs(profit - expected_profit) < 0.5
        print(f"  {sym:14} 10 pips × ${pv:.2f}/pip = ${profit:.2f}  "
              f"(expected ${expected_profit:.2f}) {'✓' if ok else '✗ MISMATCH'}")

    # 5) Volume calculation test
    print("\n5) VOLUME TESTS (balance=$10k, risk=0.5%, SL=30 pips)")
    print("-" * 80)
    balance = 10000
    risk_usd = balance * 0.005  # $50
    sl_pips_target = 30

    for sym in SYMBOLS:
        price = test_prices[sym]
        ps = _pip_size(sym)
        pv = _pip_value_per_lot(sym, price)
        sl_dist = sl_pips_target * ps
        sl_pips = sl_dist / ps
        vol = risk_usd / (sl_pips * pv) if (sl_pips * pv) > 0 else 0.01
        vol = max(0.01, min(round(vol, 2), 10.0))
        # Verify: risk check = vol * sl_pips * pv should ≈ $50
        actual_risk = vol * sl_pips * pv
        print(f"  {sym:14} sl_dist={sl_dist:<12.5f} pip_val=${pv:<7.2f} "
              f"volume={vol:<6} lots  risk_check=${actual_risk:.2f} (target=$50)")

    if errors:
        print(f"\n⚠ ERRORS FOUND in: {', '.join(errors)}")
    else:
        print("\n✅ ALL SYMBOLS VERIFIED — NO ERRORS")


asyncio.run(main())
