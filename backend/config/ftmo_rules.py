"""
FTMO rules in one place: every limit is read from settings (FTMO_* environment variables).

Sources and assumptions, read on 2026-11-05 (the rules can change, check them again):
  - Limits and objectives: https://ftmo.com/en/2-step-challenge/ , https://ftmo.com/en/comparison-table/
  - Daily limit formula, midnight CE(S)T: https://academy.ftmo.com/lesson/maximum-daily-loss/
  - Forbidden practices, gap trading: https://ftmo.com/en/forbidden-trading-practices/
  - News and weekend, Standard or Swing: https://ftmo.com/en/faq/can-i-trade-news/ ,
    https://ftmo.com/en/faq/do-i-have-to-close-my-positions-overnight-or-before-the-weekend/
  - 1-Step figures come from the owner's brief, not checked line by line: this account is 2-Step.
  - Market closures in MARKET_CLOSES were measured on the FTMO terminal on 2026-11-05.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

CEST = ZoneInfo("Europe/Prague")  # the midnight FTMO resets the daily limit on
NEW_YORK = ZoneInfo("America/New_York")

# What FTMO publishes for each account type. Any figure can be overridden in settings.
OFFICIAL: Dict[str, Dict[str, Any]] = {
    "2-Step": {
        "daily_loss_pct": 5.0,
        "max_loss_pct": 10.0,
        "trailing_max_loss": False,  # static: 10 % below the initial capital
        "profit_target_pct": {"challenge": 10.0, "verification": 5.0, "funded": None},
        "min_trading_days": {"challenge": 4, "verification": 4, "funded": 0},
        "best_day_limit_pct": None,
    },
    "1-Step": {
        "daily_loss_pct": 3.0,
        "max_loss_pct": 10.0,
        "trailing_max_loss": True,  # follows the end-of-day balance
        "profit_target_pct": {"challenge": 10.0, "verification": None, "funded": None},
        "min_trading_days": {"challenge": 0, "verification": 0, "funded": 0},
        "best_day_limit_pct": 50.0,
    },
}

_TYPE_ALIASES = {
    "2step": "2-Step", "2-step": "2-Step", "step2": "2-Step", "step-2": "2-Step",
    "1step": "1-Step", "1-step": "1-Step", "step1": "1-Step", "step-1": "1-Step",
}

PRE_CLOSE_HOURS = 2.0  # no new trade two hours or less before a closure of at least two hours

# Server clock (New York + 7 h). Weekly close of everything but BTC: Saturday 00:00.
# UKOIL also closes from 00:00 to 03:00 every day; the other daily breaks last 1 h, so they do not count.
WEEKLY_CLOSE_WEEKDAY = 5  # Saturday, midnight
DAILY_CLOSURE_SYMBOLS = ("UKOIL",)
NO_WEEKLY_CLOSE_SYMBOLS = ("BTC",)


def server_time(moment: datetime) -> datetime:
    """FTMO server clock: New York + 7 h, so its midnight is the 17:00 New York rollover."""
    return moment.astimezone(NEW_YORK).replace(tzinfo=None) + timedelta(hours=7)


@lru_cache(maxsize=8192)
def _server_hours_ahead_of_utc(server_day) -> int:
    """2 in New York winter, 3 in summer (taken at the server day's noon; DST changes on a closed Sunday)."""
    ny_noon = datetime(server_day.year, server_day.month, server_day.day, 12) - timedelta(hours=7)
    return 7 + int(ny_noon.replace(tzinfo=NEW_YORK).utcoffset().total_seconds() // 3600)


def utc_day(server_clock) -> date:
    """UTC calendar day of a naive server-clock bar time: what live's date.today() read at that moment."""
    return (server_clock - timedelta(hours=_server_hours_ahead_of_utc(server_clock.date()))).date()


def cest_day(moment: datetime) -> str:
    """The trading day as FTMO counts it, from an aware datetime."""
    return moment.astimezone(CEST).strftime("%Y-%m-%d")


def market_closed(symbol: str, moment: datetime) -> bool:
    """Weekend close, Friday 17:00 to Sunday 17:00 New York (server Saturday and Sunday); crypto trades on.
    The bridge keeps serving the last tick, and MT5 refuses an order then (retcode 10013, US100 2026-11-29)."""
    if any(s in symbol.upper() for s in NO_WEEKLY_CLOSE_SYMBOLS + ("ETH", "LTC")):
        return False
    return server_time(moment).weekday() >= WEEKLY_CLOSE_WEEKDAY


def pre_close_block(symbol: str, server_clock: Any) -> Optional[str]:
    """Reason a new trade is gap trading at this server time, or None. Public holidays are not known here."""
    sym = symbol.upper()
    if any(s in sym for s in NO_WEEKLY_CLOSE_SYMBOLS):
        return None
    if any(s in sym for s in DAILY_CLOSURE_SYMBOLS) and server_clock.hour >= 24 - PRE_CLOSE_HOURS:
        return f"Gap trading: {symbol} closes daily at 00:00 server time, {PRE_CLOSE_HOURS:.0f} h or less away"
    if server_clock.weekday() == WEEKLY_CLOSE_WEEKDAY - 1 and server_clock.hour >= 24 - PRE_CLOSE_HOURS:
        return f"Gap trading: market closes for the weekend {PRE_CLOSE_HOURS:.0f} h or less from now"
    return None


@dataclass(frozen=True)
class FtmoRules:
    account_type: str
    phase: str
    style: str
    initial_capital: float
    daily_loss_pct: float
    max_loss_pct: float
    trailing_max_loss: bool
    profit_target_pct: Optional[float]
    min_trading_days: int
    best_day_limit_pct: Optional[float]
    daily_kill_fraction: float
    total_kill_fraction: float
    stop_at_target: bool

    @property
    def daily_limit(self) -> float:
        return self.initial_capital * self.daily_loss_pct / 100.0

    @property
    def total_limit(self) -> float:
        return self.initial_capital * self.max_loss_pct / 100.0

    @property
    def profit_target(self) -> Optional[float]:
        return None if self.profit_target_pct is None else self.initial_capital * self.profit_target_pct / 100.0

    @property
    def must_flatten_before_close(self) -> bool:
        """Only a funded Standard account must be flat before a closure of more than 2 h."""
        return self.phase == "funded" and self.style == "standard"

    def evaluate(self, balance: float, equity: float, day_start_balance: float,
                 high_balance: Optional[float] = None, trading_days: int = 0) -> Dict[str, Any]:
        """Where the account stands against the limits, and whether a new trade may open."""
        total_reference = self.initial_capital
        if self.trailing_max_loss and high_balance is not None:
            total_reference = max(total_reference, high_balance)
        daily_floor = day_start_balance - self.daily_limit
        total_floor = total_reference - self.total_limit
        daily_loss = max(0.0, day_start_balance - equity)
        total_loss = max(0.0, total_reference - equity)
        profit = balance - self.initial_capital

        reason = None
        if daily_loss >= self.daily_limit * self.daily_kill_fraction:
            reason = (f"Kill switch: daily loss {daily_loss:.2f} reached {self.daily_kill_fraction:.0%} "
                      f"of the {self.daily_limit:.2f} limit (day start {day_start_balance:.2f}, equity {equity:.2f})")
        elif total_loss >= self.total_limit * self.total_kill_fraction:
            reason = (f"Kill switch: total loss {total_loss:.2f} reached {self.total_kill_fraction:.0%} "
                      f"of the {self.total_limit:.2f} limit (reference {total_reference:.2f}, equity {equity:.2f})")
        elif (self.stop_at_target and self.profit_target is not None and profit >= self.profit_target
              and trading_days >= self.min_trading_days):
            reason = (f"Objective reached: profit {profit:.2f} >= target {self.profit_target:.2f} "
                      f"on {trading_days} trading days")
        return {
            "allowed": reason is None,
            "reason": reason or "FTMO limits OK",
            "daily_loss": round(daily_loss, 2),
            "daily_limit": round(self.daily_limit, 2),
            "daily_floor": round(daily_floor, 2),
            "total_loss": round(total_loss, 2),
            "total_limit": round(self.total_limit, 2),
            "total_floor": round(total_floor, 2),
            "room_to_limit": round(min(equity - daily_floor, equity - total_floor), 2),
            "profit": round(profit, 2),
            "profit_target": self.profit_target,
            "trading_days": trading_days,
            "min_trading_days": self.min_trading_days,
        }


def build_rules(settings: Any) -> FtmoRules:
    """Unknown account type or phase raises: the risk checks then block trades by precaution."""
    raw_type = str(settings.ftmo_account_type).strip().lower().replace(" ", "")
    account_type = _TYPE_ALIASES.get(raw_type)
    if account_type is None:
        raise ValueError(f"Unknown FTMO account type: {settings.ftmo_account_type!r}")
    phase = str(settings.ftmo_phase).strip().lower()
    style = str(settings.ftmo_account_style).strip().lower()
    official = OFFICIAL[account_type]
    if phase not in official["profit_target_pct"] or style not in ("standard", "swing"):
        raise ValueError(f"Unknown FTMO phase or style: {settings.ftmo_phase!r}, {settings.ftmo_account_style!r}")
    if settings.ftmo_initial_capital <= 0:
        raise ValueError("FTMO_INITIAL_CAPITAL must be positive")

    def pick(override, default):
        return default if override is None else override

    return FtmoRules(
        account_type=account_type,
        phase=phase,
        style=style,
        initial_capital=float(settings.ftmo_initial_capital),
        daily_loss_pct=pick(settings.ftmo_daily_loss_pct, official["daily_loss_pct"]),
        max_loss_pct=pick(settings.ftmo_max_loss_pct, official["max_loss_pct"]),
        trailing_max_loss=official["trailing_max_loss"],
        profit_target_pct=pick(settings.ftmo_profit_target_pct, official["profit_target_pct"][phase]),
        min_trading_days=official["min_trading_days"][phase],
        best_day_limit_pct=official["best_day_limit_pct"],
        daily_kill_fraction=float(settings.ftmo_daily_kill_fraction),
        total_kill_fraction=float(settings.ftmo_total_kill_fraction),
        stop_at_target=bool(settings.ftmo_stop_at_target),
    )
