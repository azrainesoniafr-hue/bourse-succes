"""
Tests unitaires du filtre de sentiment (Tâche 1 — FinDPO-lite).

Le scorer et le provider sont mockés : aucun accès réseau, aucun chargement
FinBERT. On vérifie :
    1. sentiment aligné avec le signal  → ALLOW (multiplier 1.0)
    2. sentiment opposé fort            → BLOCK (multiplier 0.0)
    3. sentiment opposé modéré          → REDUCE (multiplier 0.5)
    4. sentiment neutre / pas assez d'articles → ALLOW
    5. stratégies exemptées (news / contrarian / basket) → ALLOW
    6. contrôle de turnover (max bascules/jour → régime figé)
    7. agrégation journalière (moyenne des scores)
    8. lexique de fallback (score borné dans [-1, 1])
    9. calibration par température (NLL diminue / T optimal dans la grille)
    10. fail-open sur erreur provider

Exécution (dans le conteneur) :
    docker exec trading-bot-backend python -m pytest backend/sentiment_filter/test_sentiment_filter.py -v
ou directement :
    docker exec trading-bot-backend python backend/sentiment_filter/test_sentiment_filter.py
"""
import asyncio
import sys
import unittest
from typing import Dict, List
from unittest.mock import AsyncMock

# Permet l'exécution directe (python backend/sentiment_filter/test_...) depuis /app
sys.path.insert(0, __file__.rsplit("sentiment_filter", 1)[0].rstrip("\\/"))

from sentiment_filter.config import SENTIMENT_CONFIG
from sentiment_filter.filter import ALLOW, BLOCK, REDUCE, SentimentFilter
from sentiment_filter.scorer import SentimentScorer, _softmax


class FakeScorer:
    """Scorer déterministe piloté par un dict texte→score."""

    def __init__(self, mapping: Dict[str, float]):
        self.mapping = mapping

    def score(self, text: str) -> float:
        return self.mapping.get(text, 0.0)


def make_filter(mapping: Dict[str, float], headlines: List[str]) -> SentimentFilter:
    provider = AsyncMock()
    provider.get_symbol_headlines = AsyncMock(return_value=headlines)
    return SentimentFilter(scorer=FakeScorer(mapping), provider=provider)


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


class TestDecision(unittest.TestCase):
    def setUp(self):
        # Seuils de référence (au cas où la config évoluerait)
        self.block_th = SENTIMENT_CONFIG["block_threshold"]      # 0.5
        self.reduce_th = SENTIMENT_CONFIG["reduce_threshold"]    # 0.3
        self.factor = SENTIMENT_CONFIG["reduce_factor"]          # 0.5

    def test_aligned_bullish_buy_allows(self):
        f = make_filter({"h1": 0.8, "h2": 0.6}, ["h1", "h2"])
        r = run(f.evaluate("EURUSD", "BUY", "RSI"))
        self.assertEqual(r["decision"], ALLOW)
        self.assertEqual(r["volume_multiplier"], 1.0)
        self.assertGreater(r["score"], 0)

    def test_aligned_bearish_sell_allows(self):
        f = make_filter({"h1": -0.9}, ["h1"])
        r = run(f.evaluate("EURUSD", "SELL", "RSI"))
        self.assertEqual(r["decision"], ALLOW)

    def test_opposed_strong_blocks(self):
        # score moyen +0.7 (> 0.5) contre un SELL
        f = make_filter({"h1": 0.7, "h2": 0.7}, ["h1", "h2"])
        r = run(f.evaluate("EURUSD", "SELL", "RSI"))
        self.assertEqual(r["decision"], BLOCK)
        self.assertEqual(r["volume_multiplier"], 0.0)

    def test_opposed_moderate_reduces(self):
        # score moyen +0.4 (0.3 < 0.4 <= 0.5) contre un SELL
        f = make_filter({"h1": 0.4}, ["h1", "h2"])
        f.scorer.mapping["h2"] = 0.4
        r = run(f.evaluate("EURUSD", "SELL", "RSI"))
        self.assertEqual(r["decision"], REDUCE)
        self.assertAlmostEqual(r["volume_multiplier"], self.factor)

    def test_neutral_allows(self):
        f = make_filter({"h1": 0.1, "h2": -0.1}, ["h1", "h2"])
        r = run(f.evaluate("EURUSD", "SELL", "RSI"))
        self.assertEqual(r["decision"], ALLOW)

    def test_not_enough_articles_allows(self):
        f = make_filter({"h1": 0.9}, ["h1"])  # 1 < min_articles (2)
        r = run(f.evaluate("EURUSD", "SELL", "RSI"))
        self.assertEqual(r["decision"], ALLOW)
        self.assertIn("not enough", r["reason"])

    def test_no_headlines_allows(self):
        f = make_filter({}, [])
        r = run(f.evaluate("EURUSD", "BUY", "RSI"))
        self.assertEqual(r["decision"], ALLOW)

    def test_exempt_news_strategy(self):
        f = make_filter({"h1": 0.9, "h2": 0.9}, ["h1", "h2"])
        r = run(f.evaluate("EURUSD", "SELL", "MACRO_NEWS_SNIPER"))
        self.assertEqual(r["decision"], ALLOW)
        self.assertIn("news", r["reason"])

    def test_exempt_contrarian_strategy(self):
        f = make_filter({"h1": 0.9, "h2": 0.9}, ["h1", "h2"])
        r = run(f.evaluate("EURUSD", "SELL", "TRIPLE_RSI_MEAN_REVERSION"))
        self.assertEqual(r["decision"], ALLOW)
        self.assertIn("contrarian", r["reason"])

    def test_exempt_basket_strategy(self):
        f = make_filter({"h1": 0.9, "h2": 0.9}, ["h1", "h2"])
        r = run(f.evaluate("EURUSD", "SELL", "MOMENTUM_CROSS_ASSET"))
        self.assertEqual(r["decision"], ALLOW)
        self.assertIn("basket", r["reason"])

    def test_fail_closed_on_provider_error(self):
        provider = AsyncMock()
        provider.get_symbol_headlines = AsyncMock(side_effect=RuntimeError("boom"))
        f = SentimentFilter(scorer=FakeScorer({}), provider=provider)
        r = run(f.evaluate("EURUSD", "SELL", "RSI"))
        self.assertEqual(r["decision"], BLOCK)
        self.assertEqual(r["volume_multiplier"], 0.0)
        self.assertIn("error", r["reason"])

    def test_disabled_allows(self):
        saved = SENTIMENT_CONFIG["enabled"]
        SENTIMENT_CONFIG["enabled"] = False
        try:
            f = make_filter({"h1": 0.9, "h2": 0.9}, ["h1", "h2"])
            r = run(f.evaluate("EURUSD", "SELL", "RSI"))
            self.assertEqual(r["decision"], ALLOW)
            self.assertEqual(r["reason"], "filter disabled")
        finally:
            SENTIMENT_CONFIG["enabled"] = saved


class TestAggregation(unittest.TestCase):
    def test_mean_score(self):
        f = make_filter({"a": 0.6, "b": -0.2, "c": 0.2}, ["a", "b", "c"])
        agg = run(f.aggregate_score(["a", "b", "c"]))
        self.assertAlmostEqual(agg["score"], (0.6 - 0.2 + 0.2) / 3)
        self.assertEqual(agg["n"], 3)

    def test_empty(self):
        f = make_filter({}, [])
        agg = run(f.aggregate_score([]))
        self.assertEqual(agg, {"score": 0.0, "n": 0})


class TestTurnoverControl(unittest.TestCase):
    def test_regime_frozen_after_max_changes(self):
        max_changes = SENTIMENT_CONFIG["max_regime_changes_per_day"]
        provider = AsyncMock()
        f = SentimentFilter(scorer=FakeScorer({}), provider=provider)

        # Alterne aligned/conflict : chaque changement de régime consomme 1 bascule
        scores = [0.8, 0.0] * (max_changes + 2)
        decisions = []
        for s in scores:
            f.scorer.mapping["x"] = s
            f.scorer.mapping["y"] = s
            provider.get_symbol_headlines = AsyncMock(return_value=["x", "y"])
            decisions.append(run(f.evaluate("EURUSD", "SELL", "RSI"))["decision"])

        # Séquence attendue : BLOCK (→conflict #1), ALLOW (→aligned #2),
        # BLOCK (→conflict #3), puis budget épuisé → dernière décision figée
        # (régime conflict) → BLOCK pour tout le reste de la journée.
        self.assertEqual(decisions[0], BLOCK)
        self.assertEqual(decisions[1], ALLOW)
        self.assertEqual(decisions[2], BLOCK)
        for d in decisions[3:]:
            self.assertEqual(d, BLOCK)


class TestScorerInternals(unittest.TestCase):
    def test_softmax_temperature(self):
        logits = [2.0, 0.0, -2.0]
        p1 = _softmax(logits, 1.0)
        p4 = _softmax(logits, 4.0)
        # T plus grand → distribution plus douce (moins confiante)
        self.assertGreater(p1[0], p4[0])
        self.assertAlmostEqual(sum(p4), 1.0, places=6)

    def test_lexicon_bounds(self):
        s = SentimentScorer(temperature=2.0)
        s._backend = "lexicon"  # évite le chargement FinBERT
        bullish = "surge rally gains soar beat strong growth bullish record high boost"
        bearish = "crash plunge recession bearish crisis losses fear selloff default cut"
        self.assertGreaterEqual(s.score(bullish), 0.0)
        self.assertLessEqual(s.score(bearish), 0.0)
        self.assertTrue(-1.0 <= s.score(bullish) <= 1.0)
        self.assertTrue(-1.0 <= s.score(bearish) <= 1.0)
        self.assertEqual(s.score(""), 0.0)
        self.assertEqual(s.score("lorem ipsum dolor"), 0.0)

    def test_calibrate_temperature(self):
        s = SentimentScorer(temperature=2.0)
        s._backend = "lexicon"
        texts = [
            "strong rally gains surge",
            "crash plunge crisis losses",
            "the weather is nice today",
        ] * 4
        labels = [1, -1, 0] * 4
        best_t = s.calibrate_temperature(texts, labels)
        self.assertTrue(0.5 <= best_t <= 5.0)
        self.assertEqual(s.temperature, best_t)


if __name__ == "__main__":
    unittest.main(verbosity=2)
