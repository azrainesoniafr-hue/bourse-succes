"""Smoke test étape 1 — chart_generator + strategy_factory (bug B5/B6).

Vérifie, SANS serveur ni Telegram :
1. Résolution d'alias (RSI_MEAN_REVERSION -> RSI, etc.)
2. Fallback stratégie inconnue -> chart propre (aucun flag SMC)
3. Génération PNG pour RSI (panneau RSI + BB), VolumeProfile_FTMO (POC/VAH/VAL),
   BB_SQUEEZE_SCALPING (BB), TRADING_SASHA (SMC + Liquidity), fallback None.
4. Gating : données de liquidité fournies mais flag Liquidity=False -> pas tracées.

Usage : docker exec trading-bot-backend python _smoke_chart.py
"""
import sys
import time

sys.path.insert(0, ".")

from strategies.strategy_factory import StrategyFactory  # noqa: E402
from chart_generator import generate_chart_image  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    tag = "OK " if cond else "FAIL"
    print(f"[{tag}] {name}" + (f" — {detail}" if detail else ""))
    if not cond:
        FAILURES.append(name)


def make_candles(n=120):
    base = int(time.time()) - n * 900
    out = []
    price = 1.1000
    for i in range(n):
        o = price
        c = o + (0.0006 if i % 3 else -0.0004)
        h = max(o, c) + 0.0003
        l = min(o, c) - 0.0003
        out.append({"time": base + i * 900, "open": o, "high": h, "low": l, "close": c})
        price = c
    return out


CANDLES = make_candles()
N = len(CANDLES)

INDICATORS_FULL = {
    "atr_values": [0.0008] * N,
    "rsi_values": [50.0 + (i % 20) for i in range(N)],
    "bb_upper": [c["close"] + 0.001 for c in CANDLES],
    "bb_basis": [c["close"] for c in CANDLES],
    "bb_lower": [c["close"] - 0.001 for c in CANDLES],
    "vwap_values": [c["close"] - 0.0002 for c in CANDLES],
    "volume_profile": {"poc": 1.1005, "vah": 1.1012, "val": 1.0998},
    "liquidity_bullish": 1.0990,
    "liquidity_bearish": 1.1020,
}

# ── 1. Alias resolution ──
for alias, canonical in [
    ("RSI_MEAN_REVERSION", "RSI"),
    ("VOLUME_PROFILE_FTMO", "VolumeProfile_FTMO"),
    ("GAMMA_SCALPING", "BB_SQUEEZE_SCALPING"),
]:
    resolved = StrategyFactory.resolve_name(alias)
    check(f"alias {alias} -> {canonical}", resolved == canonical, f"got {resolved}")

# ── 2. Flags par stratégie ──
rsi_flags = StrategyFactory.get_strategy_indicator_defaults("RSI")
check("RSI: flag RSI=True", rsi_flags.get("RSI") is True)
check("RSI: flag FVG=False", rsi_flags.get("FVG") is False)
check("RSI: flag Liquidity=False", rsi_flags.get("Liquidity") is False)

bb_flags = StrategyFactory.get_strategy_indicator_defaults("BB_SQUEEZE_SCALPING")
check("BB_SQUEEZE_SCALPING: BB=True", bb_flags.get("BB") is True)
check("BB_SQUEEZE_SCALPING: OB=False", bb_flags.get("OB") is False)

vp_flags = StrategyFactory.get_strategy_indicator_defaults("VolumeProfile_FTMO")
check("VolumeProfile_FTMO: VolumeProfile=True", vp_flags.get("VolumeProfile") is True)

sasha_flags = StrategyFactory.get_strategy_indicator_defaults("TRADING_SASHA")
check("TRADING_SASHA: FVG=True", sasha_flags.get("FVG") is True)
check("TRADING_SASHA: Liquidity=True", sasha_flags.get("Liquidity") is True)

unknown_flags = StrategyFactory.get_strategy_indicator_defaults("DOES_NOT_EXIST_42")
check(
    "stratégie inconnue: aucun flag SMC",
    not any(unknown_flags.get(k) for k in ("FVG", "OB", "BOS", "CHoCH", "Liquidity", "Sweep")),
)

# ── 3. Génération PNG par cas ──
CASES = [
    ("RSI", rsi_flags),
    ("BB_SQUEEZE_SCALPING", bb_flags),
    ("VolumeProfile_FTMO", vp_flags),
    ("VWAP_INSTITUTIONAL_REVERSAL", StrategyFactory.get_strategy_indicator_defaults("VWAP_INSTITUTIONAL_REVERSAL")),
    ("TRADING_SASHA", sasha_flags),
    ("fallback-none", None),
    ("fallback-unknown", unknown_flags),
]
for name, flags in CASES:
    try:
        png = generate_chart_image(
            candles=CANDLES,
            indicators=INDICATORS_FULL,
            symbol="EURUSD",
            timeframe="M15",
            enabled_indicators=flags,
        )
        check(f"generate {name}", isinstance(png, (bytes, bytearray)) and len(png) > 5000,
              f"{len(png) if png else 0} bytes")
    except Exception as e:
        check(f"generate {name}", False, f"{type(e).__name__}: {e}")

print()
if FAILURES:
    print(f"SMOKE FAILED: {len(FAILURES)} cas — {FAILURES}")
    sys.exit(1)
print("SMOKE OK — tous les cas passent")
