"""
Configuration du filtre de sentiment pré-trade (Tâche 1 — FinDPO-lite).

Fichier de config DÉDIÉ (pas .env, pas Docker). Toutes les valeurs sont
modifiables ici sans toucher au code.
"""

SENTIMENT_CONFIG = {
    # ── Activation globale ──────────────────────────────────────────────
    "enabled": True,

    # ── Source de news ──────────────────────────────────────────────────
    # CryptoCompare News API v2 — gratuite sans clé (rate-limité) ;
    # une clé optionnelle peut être collée ici (PAS dans .env).
    "news_api_url": "https://min-api.cryptocompare.com/data/v2/news/",
    "news_api_key": None,           # str ou None
    # Sans clé, CryptoCompare répond 401 (constaté 2026-11-03) : flux RSS publics, axés forex.
    "news_rss_urls": [
        "https://www.fxstreet.com/rss/news",
        "https://investinglive.com/feed/news",
        "https://www.investing.com/rss/forex.rss",
    ],
    "news_lang": "EN",
    "news_cache_ttl_s": 1800,       # refresh des news toutes les 30 min
    "news_max_articles_per_symbol": 20,
    "news_http_timeout_s": 8,

    # ── Modèle de sentiment (logit-to-score) ────────────────────────────
    # "finbert" (ProsusAI/finbert, logits réels) avec fallback automatique
    # "lexicon" (lexique financier local, déterministe) si torch/transformers
    # indisponibles.
    "model": "finbert",
    "finbert_model_name": "ProsusAI/finbert",
    # Calibration par température (FinDPO §3) : T > 1 adoucit des logits
    # surconfidents. 2.0 = défaut empirique pour FinBERT ; affinable via
    # SentimentScorer.calibrate_temperature(texts, labels) puis reporté ici.
    "temperature": 2.0,

    # ── Seuils de décision (score continu ∈ [-1, +1]) ───────────────────
    # score > 0 = sentiment haussier, < 0 = baissier (moyenne journalière).
    "block_threshold": 0.5,         # |score| > 0.5 en désaccord → BLOQUER
    "reduce_threshold": 0.3,        # 0.3 < |score| <= 0.5 en désaccord → -50 %
    "reduce_factor": 0.5,
    "min_articles": 2,              # en dessous → neutre (pas assez d'info)

    # ── Contrôle de turnover (robustesse aux coûts, FinDPO §5) ──────────
    # Nombre max de changements de régime (aligné↔conflit) par symbole/jour ;
    # au-delà, la dernière décision est figée jusqu'au lendemain UTC.
    "max_regime_changes_per_day": 3,
    # Hystérésis : pour repasser de « conflit » à « aligné », le score doit
    # redescendre sous reduce_threshold − hysteresis (évite le flapping).
    "hysteresis": 0.05,

    # ── Exemptions / modes par stratégie (audit §5) ─────────────────────
    # Stratégies qui TRADENT les news : le filtre les désactiverait à 100 %.
    "excluded_strategies": [
        "MACRO_NEWS_SNIPER",
    ],
    # Stratégies contrarian : achètent la panique / vendent l'euphorie —
    # un filtre aligné-tendance véto exactement leurs setups → désactivées.
    "contrarian_strategies": [
        "TRIPLE_RSI_MEAN_REVERSION",
        "LIQUIDITY_SWEEP_REVERSAL",
        "VWAP_INSTITUTIONAL_REVERSAL",
    ],
    # Direction relative au basket, pas conviction absolue → veto par jambe
    # inadapté (un veto panier risk-off serait une évolution séparée).
    "basket_strategies": [
        "MOMENTUM_CROSS_ASSET",
        "STATISTICAL_ARBITRAGE",
    ],

    # ── Mapping symbole → mots-clés de news ─────────────────────────────
    # Devises de base/cotation + termes macro associés.
    "symbol_keywords": {
        "EURUSD": ["EUR", "euro", "eurozone", "ECB", "Lagarde", "USD", "dollar", "Fed", "FOMC"],
        "GBPUSD": ["GBP", "pound", "sterling", "BoE", "Bailey", "USD", "dollar", "Fed", "FOMC"],
        "USDJPY": ["JPY", "yen", "BoJ", "Ueda", "USD", "dollar", "Fed", "FOMC"],
        "EURJPY": ["EUR", "euro", "ECB", "JPY", "yen", "BoJ"],
        "GBPJPY": ["GBP", "pound", "BoE", "JPY", "yen", "BoJ"],
        "AUDUSD": ["AUD", "aussie", "RBA", "USD", "dollar", "Fed"],
        "NZDUSD": ["NZD", "kiwi", "RBNZ", "USD", "dollar", "Fed"],
        "USDCAD": ["CAD", "loonie", "BoC", "USD", "dollar", "Fed", "oil", "crude"],
        "USDCHF": ["CHF", "franc", "SNB", "USD", "dollar", "Fed"],
        "AUDJPY": ["AUD", "RBA", "JPY", "yen", "BoJ"],
        "XAUUSD": ["gold", "XAU", "bullion", "Fed", "real yields", "dollar"],
        "XAGUSD": ["silver", "XAG", "Fed", "dollar"],
        "BTCUSD": ["bitcoin", "BTC", "crypto"],
        "US30.cash": ["Dow", "Wall Street", "stocks", "Fed", "FOMC", "earnings"],
        "US100.cash": ["Nasdaq", "tech stocks", "Fed", "FOMC", "earnings"],
        "US500.cash": ["S&P", "stocks", "Fed", "FOMC", "earnings"],
        "USOIL.cash": ["oil", "crude", "WTI", "OPEC"],
        "UKOIL.cash": ["Brent", "oil", "crude", "OPEC"],
    },
    # Mots-clés génériques macro utilisés si le symbole est inconnu.
    "default_keywords": ["USD", "dollar", "Fed", "FOMC", "inflation", "CPI", "rate"],
}
