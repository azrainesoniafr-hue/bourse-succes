"""
Centralized risk configuration (B11 — étape 4).

Single source of truth for risk-per-trade and prop-firm drawdown limits.
Values are UNCHANGED from the previously scattered literals:
  - settings default risk per trade : 0.5 %  (config/settings.py)
  - M15 live engine adaptive risk   : 1.0 % normal / 0.5 % drawdown, cap 1.0 %
                                      (trading/risk_manager.py, expressed in PERCENT)
  - D1 signal engine risk           : 0.02   (d1_signal_engine.py, expressed as FRACTION)
  - FTMO prop-firm limits           : 5 % daily DD / 10 % total DD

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
D1_MAX_RISK_FRACTION: float = 0.02  # 2 % of balance per trade

# ── FTMO prop-firm drawdown limits (percent) ─────────────────────────────────
FTMO_MAX_DAILY_DD_PCT: float = 5.0   # daily drawdown halt (equity-based)
FTMO_MAX_TOTAL_DD_PCT: float = 10.0  # total drawdown halt vs initial balance
