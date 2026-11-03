"""
Fournisseur de news — CryptoCompare News API v2.

Endpoint public (sans clé) :
    GET https://min-api.cryptocompare.com/data/v2/news/?lang=EN

Réponse : {"Data": [{"title": ..., "body": ..., "published_on": epoch, ...}, ...]}

Responsabilités :
- fetch async avec timeout court (aiohttp si dispo, sinon thread + urllib) ;
- filtrage par mots-clés du symbole (config.symbol_keywords) ;
- cache TTL 30 min (config.news_cache_ttl_s) pour respecter le rate-limit
  et éviter de re-scorer les mêmes articles ;
- robustesse : toute erreur réseau → liste vide (le filtre retombe sur neutre,
  jamais de blocage sur panne de la source — fail-open côté disponibilité).
"""
import asyncio
import time
from typing import Any, Dict, List, Optional

from config.logging_config import get_logger
from sentiment_filter.config import SENTIMENT_CONFIG
from sentiment_filter.pair_orientation import _pattern, is_pair, orientation

logger = get_logger("sentiment.news")


class NewsUnavailableError(RuntimeError):
    """The feed cannot tell whether news exist: callers must not read it as neutral."""


class NewsProvider:
    """Récupère et met en cache les headlines pertinents par symbole."""

    def __init__(self):
        self._cache: Dict[str, Any] = {
            "fetched_at": 0.0,
            "articles": [],   # liste brute d'articles (tous symboles confondus)
        }
        self._lock = asyncio.Lock()

    # ── Fetch HTTP ──────────────────────────────────────────────────────
    async def _fetch_raw(self) -> List[Dict[str, Any]]:
        url = SENTIMENT_CONFIG["news_api_url"]
        params = {"lang": SENTIMENT_CONFIG["news_lang"]}
        api_key = SENTIMENT_CONFIG.get("news_api_key")
        if not api_key:
            return await self._fetch_rss()
        params["api_key"] = api_key
        timeout_s = float(SENTIMENT_CONFIG["news_http_timeout_s"])

        try:
            import aiohttp  # noqa: PLC0415 (lazy — optionnel)
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    url, params=params, timeout=aiohttp.ClientTimeout(total=timeout_s)
                ) as resp:
                    if resp.status != 200:
                        logger.warning("News API HTTP %s", resp.status)
                        return []
                    data = await resp.json(content_type=None)
                    return list(data.get("Data", []))
        except ImportError:
            # Fallback synchrone dans un thread (urllib stdlib, aucune dépendance)
            return await asyncio.to_thread(self._fetch_raw_sync, url, params, timeout_s)
        except Exception as e:
            logger.warning("News fetch error: %s", e)
            return []

    async def _fetch_rss(self) -> List[Dict[str, Any]]:
        """All configured feeds; a feed that fails is skipped, none left means unavailable."""
        timeout_s = float(SENTIMENT_CONFIG["news_http_timeout_s"])
        results = await asyncio.gather(*(
            asyncio.to_thread(self._read_rss_sync, url, timeout_s)
            for url in SENTIMENT_CONFIG["news_rss_urls"]
        ))
        return [article for feed in results for article in feed]

    @staticmethod
    def _read_rss_sync(url: str, timeout_s: float) -> List[Dict[str, Any]]:
        import re
        import urllib.request
        import xml.etree.ElementTree as ET

        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; sentiment-filter/1.0)"})
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                root = ET.fromstring(resp.read(5_000_000))
            return [
                {
                    "title": (item.findtext("title") or "").strip(),
                    "body": re.sub(r"<[^>]+>", " ", item.findtext("description") or "").strip(),
                }
                for item in root.iter("item")
            ]
        except Exception as e:
            logger.warning("RSS feed error (%s): %s", url, e)
            return []

    @staticmethod
    def _fetch_raw_sync(url: str, params: Dict[str, str], timeout_s: float) -> List[Dict[str, Any]]:
        import json
        import urllib.parse
        import urllib.request

        try:
            full = f"{url}?{urllib.parse.urlencode(params)}"
            req = urllib.request.Request(full, headers={"User-Agent": "sentiment-filter/1.0"})
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                return list(data.get("Data", []))
        except Exception as e:
            logger.warning("News fetch (sync fallback) error: %s", e)
            return []

    # ── Cache TTL ───────────────────────────────────────────────────────
    async def _get_articles(self) -> List[Dict[str, Any]]:
        ttl = float(SENTIMENT_CONFIG["news_cache_ttl_s"])
        now = time.time()
        if now - float(self._cache["fetched_at"]) < ttl and self._cache["articles"]:
            return list(self._cache["articles"])
        async with self._lock:
            # double-check après acquisition du lock
            now = time.time()
            if now - float(self._cache["fetched_at"]) < ttl and self._cache["articles"]:
                return list(self._cache["articles"])
            articles = await self._fetch_raw()
            if articles:
                self._cache["articles"] = articles
                self._cache["fetched_at"] = now
                logger.info("News rafraîchies : %d articles", len(articles))
            # Failed refresh: keep a recent cache, but a dead feed is not "no news".
            age = time.time() - float(self._cache["fetched_at"])
            if not self._cache["articles"] or age > ttl * 4:
                raise NewsUnavailableError(f"news feed down (cache age {age:.0f}s)")
            return list(self._cache["articles"])

    # ── Filtrage par symbole ────────────────────────────────────────────
    def get_headlines(self, articles: List[Dict[str, Any]], symbol: str) -> List[str]:
        """Extrait les titres pertinents pour un symbole donné."""
        # Titles only: they say what an article is about, and scoring the body as well sent
        # FinBERT the wrong way on real headlines ("Yen struggles" came out positive).
        if is_pair(symbol):
            relevant = lambda title: orientation(symbol, title) in (1, -1)  # noqa: E731
        else:
            keywords = _pattern(
                SENTIMENT_CONFIG["symbol_keywords"].get(symbol, SENTIMENT_CONFIG["default_keywords"])
            )
            relevant = lambda title: bool(keywords.search(title))  # noqa: E731
        max_n = int(SENTIMENT_CONFIG["news_max_articles_per_symbol"])
        titles = [str(art.get("title", "")).strip() for art in articles]
        return [title for title in titles if title and relevant(title)][:max_n]

    async def get_symbol_headlines(self, symbol: str) -> List[str]:
        """API principale : headlines pertinents pour `symbol` (cache + filtre)."""
        articles = await self._get_articles()
        return self.get_headlines(articles, symbol)
