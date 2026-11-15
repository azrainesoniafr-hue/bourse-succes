"""The research rules run in paper: bars, symbols and what each one does. No import: read by the API and the AI
prompts as well as by the strategy (strategies/implementations/research_rules_strategy.py).

Bars: M15, M1 (whole day) or M1C (New York cash session only). Symbols: None = the account's own.
None of them is validated (research/prop_strategies/results/REPORT.md).
"""
US100 = ("US100.cash", "US100")
ALL_18 = ["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US100.cash", "US500.cash", "USOIL.cash",
          "UKOIL.cash", "US30.cash", "BTCUSD", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD", "AUDJPY"]

INFO = {
    "PROP_SILVER_BULLET": ("M15", None, "3-bar fair value gap formed 10:00-11:00 New York; limit at the near edge of the gap, "
                                        "stop beyond its first bar, target 2R, out after 4 h."),
    "PROP_TURTLE_SOUP": ("M15", None, "Previous day's high or low broken between 03:00 and 06:00 New York, then a close back "
                                      "inside: fade it; stop at the session extreme, target 2R, out 22:45 server."),
    "PROP_ASIAN_BREAKOUT": ("M15", None, "Range of 03:00-08:00 server; first close beyond it before 15:00; stop at the far "
                                         "side, target 2R, out 22:45 server."),
    "PROP_NY_ORB": ("M15", None, "Range of the first 30 min after 09:30 New York; first close beyond it until 12:00; stop at "
                                 "the far side, target 2R, out 15:45 New York."),
    "PROP_NR7": ("M15", None, "Day after the narrowest range of 7 days: stop orders at yesterday's high and low from 01:00 "
                              "server, the first filled wins, stop at the other side, out 22:45 server."),
    "PROP_WILLIAMS_VB": ("M15", None, "Stop orders at today's open +/- 0.5 x yesterday's range from 01:00 server, the first "
                                      "filled wins, stop at the open, out 22:45 server."),
    "PROP_EMA_CROSS_ADX": ("M15", None, "H1 EMA 20 crossing EMA 50 with ADX >= 22; stop 2 ATR; out on the opposite cross."),
    "PROP_HOLY_GRAIL": ("M15", None, "H1 ADX above 30, pullback touching the EMA 20 in the trend; stop order beyond the "
                                     "touch bar, stop at its other end, target 2R."),
    "PROP_DONCHIAN": ("M15", None, "H4 close beyond the 20-bar channel; stop 2 ATR; out on a close beyond the 10-bar "
                                   "channel the other way."),
    "PROP_SUPERTREND": ("M15", None, "H1 Supertrend (10, 3) flip; stop on the Supertrend line; out on the next flip."),
    "PROP_RSI2": ("M15", None, "Daily RSI(2) under 10 above the 200-day average (long) or over 90 below it (short); stop "
                               "3 ATR; out on a close beyond the 5-day average, or after 10 days."),
    "PROP_BOLLINGER_MR": ("M15", None, "H1 close back inside the Bollinger band (20, 2); stop 2.5 ATR; out at the middle "
                                       "band or after 24 h."),
    "PROP_IBS": ("M15", None, "Daily close in the low 20 % of its range: buy the next open, stop 2 ATR, out 96 M15 bars "
                              "later (about the next close). Long only."),
    "PROP_NIGHT_MR": ("M15", None, "M15 close outside the Bollinger band (20, 2) between 01:00 and 07:00 server: fade it; "
                                   "stop 2 ATR; out at the middle band or at 07:00."),
    "PROP_TTM_SQUEEZE": ("M15", None, "H1 Bollinger bands leaving the Keltner channel (1.5 ATR): enter with the momentum, "
                                      "stop 2.5 ATR, out when the momentum turns."),
    "LEAD_OVERNIGHT_US100": ("M15", US100, "Sunday, Tuesday, Wednesday, Thursday 18:00 New York, last cash close above its "
                                           "200-day average: long until 09:30, stop 0.5 daily ATR."),
    "LEAD_NOISE_AREA_US100": ("M15", US100, "Every 30 min from 10:00 New York: long above the upper noise band, short below "
                                            "the lower one (14-session average move); stop 0.5 daily ATR; flat at 16:00."),
    "LEAD_FORMED_ORB_US100": ("M1C", US100, "First 5 minutes of the cash session close up and the previous close above its "
                                            "200-day average: long 09:35 to 15:55 New York, stop 0.05 daily ATR."),
    "SCALP_VWAP_TREND_US100": ("M1C", US100, "Cash session, M1: long above the session's average price, short below, read "
                                             "every minute; stop 1 daily ATR; flat at 16:00 New York."),
    "SCALP_ORB5_US100": ("M1C", US100, "Direction of the first five minutes of the cash session; stop at their extreme; "
                                       "target 10R; out at 16:00 New York."),
    "SCALP_EMA_STOCH": ("M1", None, "M1: pullback to the EMA 50 in the direction of EMA 50 vs EMA 100, stochastic leaving "
                                    "20 / 80; stop beyond the 5-bar extreme; fixed target; entries 10:00-22:00 server, "
                                    "flat at 23:00."),
    "SCALP_EMA_RSI": ("M1", None, "M5 bars from M1: EMA 9 crossing EMA 21 with RSI 14 on the same side of 50; stop at the "
                                  "10-bar extreme; target 2R; out on the opposite cross; flat at 23:00 server."),
}
NOTE = ("Research rule at its tested setting, NOT validated (research/prop_strategies/results/REPORT.md). "
        "Paper only: live refuses it.")


def route_details():
    """Entries of strategy_routes.STRATEGY_DETAILS."""
    return {name: {"description": f"{text} {NOTE}", "fixed_timeframe": "M15", "default_timeframe": "M15",
                   "allowed_timeframes": ["M15"], "supported_symbols": list(only[:1]) if only else ALL_18,
                   "mtf_info": {"main_tf": "M1" if bars != "M15" else "M15", "mtf_used": ["M1"] if bars != "M15" else [],
                                "description": "Research code run on the bot's bars, entry at market"},
                   "category": "Research (paper only)"}
            for name, (bars, only, text) in INFO.items()}


def prompt_configs():
    """Entries of strategies_prompt_config: timeframes and the AI prompt's strategy card."""
    timeframes = {name: ("M1, M15" if bars != "M15" else "M15") for name, (bars, _, _) in INFO.items()}
    cards = {name: {"description": f"{text} {NOTE}",
                    "indicators": ["see the description"],
                    "key_levels": ["the rule's stop and target, as sent with the signal"],
                    "checklist": ["Was the entry the research rule's entry of that bar?",
                                  "Was the trade closed by its stop, target, time exit or the rule's own exit?"]}
             for name, (_, _, text) in INFO.items()}
    return timeframes, cards
