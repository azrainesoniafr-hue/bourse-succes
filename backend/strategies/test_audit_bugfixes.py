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
