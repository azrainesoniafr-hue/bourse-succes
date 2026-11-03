"""
Which way does a headline's tone point for a given pair?

FinBERT scores tone, not direction. For EURUSD, a bullish headline about the euro is
bullish for the pair, a bullish headline about the dollar is bearish, and one about the
Mexican peso says nothing. The subject is the first asset named in the title.

Central banks are left out on purpose: "Fed hawkish" reads negative but lifts the dollar.
"""
import re
from functools import lru_cache
from typing import Dict, List, Optional, Pattern, Tuple

# Bare "dollar" means USD; qualified dollars start earlier in the text, so they win.
ASSET_KEYWORDS: Dict[str, List[str]] = {
    "EUR": ["EUR", "euro", "eurozone", "euro area"],
    "USD": ["USD", "US dollar", "U.S. dollar", "dollar", "greenback", "DXY"],
    "GBP": ["GBP", "pound", "sterling"],
    "JPY": ["JPY", "yen"],
    "AUD": ["AUD", "aussie", "Australian dollar"],
    "NZD": ["NZD", "kiwi", "New Zealand dollar"],
    "CAD": ["CAD", "loonie", "Canadian dollar"],
    "CHF": ["CHF", "franc", "Swiss franc"],
    "XAU": ["XAU", "gold", "bullion"],
    "XAG": ["XAG", "silver"],
}

# Subjects that are none of the pair's legs: an article about them says nothing on the pair.
OTHER_SUBJECTS: List[str] = [
    "peso", "rupee", "lira", "yuan", "renminbi", "krona", "krone", "zloty", "forint", "ringgit",
    "baht", "South Korean Won", "South African Rand", "Brazilian Real", "Singapore Dollar",
    "Hong Kong Dollar", "Taiwan Dollar", "copper", "oil", "crude", "Brent", "WTI", "bitcoin",
    "BTC", "Dow", "Nasdaq", "S&P", "gas", "TTF",
]

# Metals are subjects, not currencies: "Gold falls as dollar firms" is about gold, but a
# currency outside the pair anywhere in a title ("USD/JPY", "...hits the Aussie") muddies it.
_METALS = ("XAU", "XAG")


def _pattern(words: List[str]) -> Pattern[str]:
    # Longest first, so "Australian dollar" beats "dollar"; whole words, so AUD misses "fraud".
    alternatives = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    return re.compile(rf"(?<![A-Za-z])(?:{alternatives})(?![A-Za-z])", re.IGNORECASE)


@lru_cache(maxsize=64)
def _legs(symbol: str) -> Optional[Tuple[Pattern[str], Pattern[str], Pattern[str], Pattern[str]]]:
    """(base, quote, other subjects, other currencies), or None when not a two-legged pair."""
    code = symbol.upper()
    base, quote = code[:3], code[3:6]
    if len(code) != 6 or base not in ASSET_KEYWORDS or quote not in ASSET_KEYWORDS:
        return None
    others = list(OTHER_SUBJECTS)
    currencies: List[str] = []
    for asset, words in ASSET_KEYWORDS.items():
        if asset not in (base, quote):
            (others if asset in _METALS else currencies).extend(words)
    return (
        _pattern(ASSET_KEYWORDS[base]),
        _pattern(ASSET_KEYWORDS[quote]),
        _pattern(others),
        _pattern(currencies),
    )


def is_pair(symbol: str) -> bool:
    return _legs(symbol) is not None


def orientation(symbol: str, title: str) -> Optional[int]:
    """
    +1 the title is about the base asset, -1 about the quote asset, 0 about something else,
    None when it names no asset at all or the symbol has no legs (indices, oil, crypto).
    """
    legs = _legs(symbol)
    if legs is None:
        return None

    def first(pattern: Pattern[str]) -> float:
        match = pattern.search(title)
        return match.start() if match else float("inf")

    base_at, quote_at, other_at = (first(p) for p in legs[:3])
    earliest = min(base_at, quote_at, other_at)
    if earliest == float("inf"):
        return None
    if other_at == earliest or legs[3].search(title):
        return 0
    return 1 if base_at == earliest else -1
