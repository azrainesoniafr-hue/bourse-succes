"""Filtre de sentiment pré-trade (FinDPO-lite) — API publique du package."""
from sentiment_filter.config import SENTIMENT_CONFIG
from sentiment_filter.filter import (
    ALLOW,
    BLOCK,
    REDUCE,
    SentimentFilter,
    get_sentiment_filter,
)
from sentiment_filter.news_provider import NewsProvider
from sentiment_filter.scorer import SentimentScorer

__all__ = [
    "ALLOW",
    "BLOCK",
    "REDUCE",
    "SENTIMENT_CONFIG",
    "NewsProvider",
    "SentimentFilter",
    "SentimentScorer",
    "get_sentiment_filter",
]
