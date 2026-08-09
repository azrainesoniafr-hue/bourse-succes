"""
Tests de non-régression des bugs de l'audit stratégies (AUDIT_STRATEGIES.md).

P0 — _pip_size de MACRO_NEWS_SNIPER classait les majors USD comme des indices
     ("US" in "EURUSD" → pip=1.0 au lieu de 0.0001 → SL 10 000× trop large).

Exécution (dans le conteneur) :
    docker exec -w //app trading-bot-backend python -m unittest strategies.test_audit_bugfixes -v
"""
import sys
import asyncio
import unittest

# Permet l'exécution depuis /app (racine du conteneur)
sys.path.insert(0, __file__.rsplit("strategies", 1)[0].rstrip("\\/"))

from strategies.implementations.macro_news_sniper_strategy import _pip_size
from strategies.base_strategy import BaseStrategy


class TestGeometryP1(unittest.TestCase):
    """Garde-fou SL/TP partagé (audit P1) — BUY: sl<entry<tp / SELL: tp<entry<sl."""

    def test_buy_valid(self):
        self.assertTrue(BaseStrategy.is_geometry_valid("BUY", 1.1000, 1.0950, 1.1100))
        self.assertTrue(BaseStrategy.is_geometry_valid("long", 100.0, 95.0, 110.0))

    def test_sell_valid(self):
        self.assertTrue(BaseStrategy.is_geometry_valid("SELL", 1.1000, 1.1050, 1.0900))
        self.assertTrue(BaseStrategy.is_geometry_valid("short", 100.0, 105.0, 90.0))

    def test_buy_inverted_sl_rejected(self):
        # Cas PAUL_COT : swing fractal âgé au-dessus de l'entrée en chute rapide
        self.assertFalse(BaseStrategy.is_geometry_valid("BUY", 1.0900, 1.0950, 1.1100))

    def test_buy_inverted_tp_rejected(self):
        self.assertFalse(BaseStrategy.is_geometry_valid("BUY", 1.1000, 1.0950, 1.0900))

    def test_sell_inverted_sl_rejected(self):
        # Cas PEPIJN : zone_mid au-dessus du swing M5 pour un SHORT
        self.assertFalse(BaseStrategy.is_geometry_valid("SELL", 1.1000, 1.0950, 1.0900))

    def test_sell_inverted_tp_rejected(self):
        self.assertFalse(BaseStrategy.is_geometry_valid("SELL", 1.1000, 1.1050, 1.1100))

    def test_equality_rejected(self):
        # SL ou TP exactement au prix d'entrée = géométrie dégénérée → rejet
        self.assertFalse(BaseStrategy.is_geometry_valid("BUY", 1.1000, 1.1000, 1.1100))
        self.assertFalse(BaseStrategy.is_geometry_valid("SELL", 1.1000, 1.1050, 1.1000))

    def test_unknown_direction_rejected(self):
        self.assertFalse(BaseStrategy.is_geometry_valid("HOLD", 1.1, 1.0, 1.2))


class TestDailyCapsP2(unittest.TestCase):
    """Caps journaliers câblés sur la date des données, pas l'horloge murale."""

    def setUp(self):
        from strategies.implementations import choon_scalp_strategy as choon
        from strategies.implementations import trend_rsi_pullback_strategy as trp
        self.choon = choon
        self.trp = trp
        choon._DailyState._data.clear()
        trp._daily_signals.clear()

    def test_choon_record_trade_makes_cap_effective(self):
        # Avant le fix : record_trade jamais appelé → trades restait à 0
        st = self.choon._DailyState
        for _ in range(3):
            st.record_trade("EURUSD", day="2026-01-05")
        self.assertEqual(st.get("EURUSD", "2026-01-05")["trades"], 3)
        # Cap atteint ce jour-là…
        self.assertGreaterEqual(
            st.get("EURUSD", "2026-01-05")["trades"],
            self.choon.ChoonScalpStrategy.MAX_DAILY_TRADES,
        )

    def test_choon_reset_on_new_data_day(self):
        st = self.choon._DailyState
        for _ in range(3):
            st.record_trade("EURUSD", day="2026-01-05")
        # Jour suivant (date des données) → compteur reparti à zéro
        self.assertEqual(st.get("EURUSD", "2026-01-06")["trades"], 0)

    def test_trend_rsi_cap_per_data_day(self):
        for _ in range(self.trp.MAX_DAILY):
            self.trp._daily_increment("EURUSD", "2026-01-05")
        self.assertEqual(self.trp._daily_count("EURUSD", "2026-01-05"), self.trp.MAX_DAILY)
        self.assertEqual(self.trp._daily_count("EURUSD", "2026-01-06"), 0)

    def test_trend_rsi_increment_purges_old_days(self):
        self.trp._daily_increment("EURUSD", "2026-01-05")
        self.trp._daily_increment("GBPUSD", "2026-01-06")
        # La purge supprime les clés des jours précédents
        self.assertNotIn("2026-01-05_EURUSD", self.trp._daily_signals)
        self.assertIn("2026-01-06_GBPUSD", self.trp._daily_signals)


class TestPipSizeP0(unittest.TestCase):
    """Valeurs attendues pour les symboles supportés par MACRO_NEWS_SNIPER."""

    def test_forex_majors_usd_quote(self):
        # Le bug P0 : ces symboles contiennent "US" → retournaient 1.0
        for sym in ("EURUSD", "GBPUSD", "AUDUSD", "NZDUSD"):
            self.assertAlmostEqual(_pip_size(sym), 0.0001, places=10, msg=sym)

    def test_jpy_pairs(self):
        for sym in ("USDJPY", "GBPJPY", "EURJPY"):
            self.assertAlmostEqual(_pip_size(sym), 0.01, places=10, msg=sym)

    def test_metals(self):
        self.assertAlmostEqual(_pip_size("XAUUSD"), 0.1, places=10)
        self.assertAlmostEqual(_pip_size("XAGUSD"), 0.01, places=10)

    def test_indices(self):
        for sym in ("US30.cash", "US100.cash", "US500.cash", "US30", "US100"):
            self.assertAlmostEqual(_pip_size(sym), 1.0, places=10, msg=sym)

    def test_broker_suffixes_neutral(self):
        self.assertAlmostEqual(_pip_size("EURUSD.a"), 0.0001, places=10)
        self.assertAlmostEqual(_pip_size("EURUSDm"), 0.0001, places=10)
        self.assertAlmostEqual(_pip_size("USDJPY.pro"), 0.01, places=10)

    def test_case_insensitive(self):
        self.assertAlmostEqual(_pip_size("eurusd"), 0.0001, places=10)
        self.assertAlmostEqual(_pip_size("us30.cash"), 1.0, places=10)


class TestFormingBarP6(unittest.TestCase):
    """paper_monitor._get_candles doit exclure la bougie en formation (B3)."""

    @staticmethod
    def _run(coro):
        # asyncio.run() ferme sa boucle ET met la boucle courante à None, ce
        # qui casse asyncio.get_event_loop() dans test_sentiment_filter quand
        # les deux suites tournent ensemble → on en recrée une après coup.
        result = asyncio.run(coro)
        asyncio.set_event_loop(asyncio.new_event_loop())
        return result

    @staticmethod
    def _make_monitor():
        from paper_trading.paper_monitor import PaperPositionMonitor

        class _FakeMT5:
            @staticmethod
            def copy_rates_from_pos(symbol, timeframe, start_pos, count):
                base = 1_700_000_000
                return [
                    {
                        "time": base + i * 900,
                        "open": 1.100 + i * 0.001,
                        "high": 1.110 + i * 0.001,
                        "low": 1.090 + i * 0.001,
                        "close": 1.105 + i * 0.001,
                        "tick_volume": 100 + i,
                    }
                    for i in range(count)
                ]

        class _FakeConn:
            mt5 = _FakeMT5()
            is_bridge_mode = False

        mon = object.__new__(PaperPositionMonitor)  # pas de __init__ (DB/MT5 réels)
        mon._mt5_conn = _FakeConn()
        return mon

    def test_forming_bar_truncated(self):
        # Avant le fix : la dernière ligne était la bougie MT5 en formation
        # (close=1.109 pour count=5) → les stratégies lisaient .iloc[-1]
        # sur une bougie incomplète, divergeant du live et du backtest.
        mon = self._make_monitor()
        df = self._run(mon._get_candles("EURUSD", 15, 5))
        self.assertIsNotNone(df)
        self.assertEqual(len(df), 4)  # 5 reçues − 1 en formation
        # Dernière ligne = dernière bougie CLÔTURÉE (avant-dernière reçue)
        self.assertAlmostEqual(float(df["close"].iloc[-1]), 1.105 + 3 * 0.001)

    def test_too_few_bars_returns_untruncated(self):
        # 1 seule bougie reçue → pas de troncature possible (len < 2)
        mon = self._make_monitor()
        df = self._run(mon._get_candles("EURUSD", 15, 1))
        self.assertIsNotNone(df)
        self.assertEqual(len(df), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
