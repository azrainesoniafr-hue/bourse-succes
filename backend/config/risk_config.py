"""
Centralized risk configuration (B11 — étape 4).

Single source of truth for risk-per-trade and prop-firm drawdown limits.
Policy confirmed by the account owner on 2026-11-03: 1 % per trade, 0.5 % in drawdown.
  - M15 live engine adaptive risk   : 1.0 % normal / 0.5 % drawdown, cap 1.0 %
                                      (trading/risk_manager.py, expressed in PERCENT)
  - D1 signal engine risk           : same policy (d1_signal_engine.py, expressed as FRACTION)
  - DEFAULT_RISK_PER_TRADE (0.5) and the risk_per_trade sent at start do NOT size trades.
  - FTMO limits and kill switch      : config/ftmo_rules.py, from the FTMO_* settings

Do NOT change these values without explicit approval — they are live
trading parameters.
"""

# ── Settings default (percent) ────────────────────────────────────────────────
SETTINGS_DEFAULT_RISK_PCT: float = 0.5

# ── M15 live engine (trading/risk_manager.py) — PERCENT units ────────────────
M15_RISK_NORMAL_PCT: float = 1.0    # risk per trade when balance >= initial
M15_RISK_DRAWDOWN_PCT: float = 0.5  # risk per trade when balance < initial
M15_MAX_RISK_PCT: float = 1.0       # hard cap per trade (FTMO)

# ── D1 signal engine (d1_signal_engine.py) — FRACTION units ──────────────────
D1_MAX_RISK_FRACTION: float = 0.01        # 1 % of balance per trade
D1_DRAWDOWN_RISK_FRACTION: float = 0.005  # 0.5 % when balance < initial balance

# ── FTMO prop-firm drawdown limits (percent) ─────────────────────────────────
FTMO_MAX_DAILY_DD_PCT: float = 5.0   # daily drawdown halt (equity-based)
FTMO_MAX_TOTAL_DD_PCT: float = 10.0  # total drawdown halt vs initial balance
