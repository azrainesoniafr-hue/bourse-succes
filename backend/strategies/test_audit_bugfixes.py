"""
Tests de non-régression des bugs de l'audit stratégies (AUDIT_STRATEGIES.md).

P0 — _pip_size de MACRO_NEWS_SNIPER classait les majors USD comme des indices
     ("US" in "EURUSD" → pip=1.0 au lieu de 0.0001 → SL 10 000× trop large).

Exécution (dans le conteneur) :
    docker exec -w //app trading-bot-backend python -m unittest strategies.test_audit_bugfixes -v
"""
import sys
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
