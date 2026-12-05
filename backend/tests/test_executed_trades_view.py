"""Live executed-trades view (2026-12-05): each order of executed_trades with its state from the MT5 deals."""
import pandas as pd


def _epoch(server_clock: str) -> int:
    return int(pd.Timestamp(server_clock).timestamp())   # the bridge gives deal times on the server clock


def test_live_trade_row_open_closed_unknown():
    from api.routes.live_trading_routes import _live_trade_row

    order = {"ticket": 7, "strategy": "SMC_ICT_BEST", "symbol": "US100.cash", "action": "SELL", "volume": 0.79,
             "price": 27095.83, "stop_loss": 27215.25, "take_profit": 26900.0, "timestamp": "2026-12-01T08:30:23+00:00"}
    din = {"entry": 0, "price": 27095.8, "volume": 0.79, "time": _epoch("2026-12-01 10:30:23"),
           "profit": 0.0, "swap": 0.0, "commission": 0.0, "reason": 3}
    dout = {"entry": 1, "price": 27215.25, "volume": 0.79, "time": _epoch("2026-12-01 12:37:00"),
            "profit": -94.35, "swap": -0.5, "commission": 0.0, "reason": 4}

    unknown = _live_trade_row(order, None)
    assert unknown["status"] == "unknown" and unknown["entry"] == 27095.83 and unknown["profit"] is None

    opened = _live_trade_row(order, [din])
    assert opened["status"] == "open" and opened["entry"] == 27095.8 and opened["exit"] is None

    closed = _live_trade_row(order, [din, dout])
    assert closed["status"] == "closed" and closed["close_reason"] == "SL"
    assert closed["profit"] == -94.85 and closed["exit"] == 27215.25
    assert closed["opened_at"].startswith("2026-12-01T08:30:23") and closed["closed_at"].startswith("2026-12-01T10:37")

    half = dict(dout, volume=0.4)
    assert _live_trade_row(order, [din, half])["status"] == "open"   # partly closed
