"""
Filtre de sentiment pré-trade — logique de décision (FinDPO-lite).

Pipeline pour chaque signal technique :
    headlines(symbole) → scorer (logit-to-score) → moyenne journalière
    → comparaison avec la direction du signal → ALLOW / REDUCE / BLOCK

Décisions (config.SENTIMENT_CONFIG) :
    - sentiment aligné ou neutre (|score| ≤ reduce_threshold) → ALLOW
    - désaccord modéré (reduce_threshold < |score| ≤ block_threshold) → REDUCE ×reduce_factor
    - désaccord fort (|score| > block_threshold) → BLOCK

Robustesse aux coûts de transaction (FinDPO §5) :
    - max `max_regime_changes_per_day` bascules aligné↔conflit par symbole/jour ;
      au-delà, la dernière décision est figée jusqu'au jour UTC suivant ;
    - hystérésis : pour sortir de l'état « conflit », le score doit redescendre
      sous reduce_threshold − hysteresis (anti-flapping).

Exemptions (audit §5) :
    - excluded_strategies : stratégies qui TRADENT les news (le filtre les
      désactiverait à 100 %) → bypass total ;
    - contrarian_strategies : achètent la panique / vendent l'euphorie → un veto
      aligné-tendance tuerait exactement leurs setups → bypass total ;
    - basket_strategies : direction relative au basket, pas conviction absolue
      → bypass (un veto panier risk-off serait une évolution séparée).

Logging : chaque décision émet un log JSON structuré `SENTIMENT_DECISION {...}`
(stratégie, symbole, direction, score, n_articles, décision, raison).

Fail-closed : toute erreur interne ou source de news en panne → BLOCK par précaution.
"""
import asyncio
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from config.logging_config import get_logger
from sentiment_filter.config import SENTIMENT_CONFIG
from sentiment_filter.news_provider import NewsProvider
from sentiment_filter.pair_orientation import orientation
from sentiment_filter.scorer import SentimentScorer

logger = get_logger("sentiment.filter")

# Décisions possibles
ALLOW = "ALLOW"
REDUCE = "REDUCE"
BLOCK = "BLOCK"


class SentimentFilter:
    """Point d'entrée unique : evaluate(symbol, direction, strategy_name)."""

    def __init__(
        self,
        scorer: Optional[SentimentScorer] = None,
        provider: Optional[NewsProvider] = None,
    ):
        self.scorer = scorer or SentimentScorer()
        self.provider = provider or NewsProvider()
        # État anti-flapping par symbole : {"date": "YYYY-MM-DD",
        #   "changes": int, "regime": "aligned"|"conflict"|"neutral"}
        self._regime: Dict[str, Dict[str, Any]] = {}

    # ── Agrégation journalière ──────────────────────────────────────────
    async def aggregate_score(
        self, headlines: List[str], signs: Optional[List[int]] = None
    ) -> Dict[str, Any]:
        """Score moyen sur les headlines du jour pour un symbole.

        Le scoring (inférence FinBERT CPU, ou téléchargement du modèle au
        premier appel) est synchrone et potentiellement long → exécuté dans
        un thread pour ne pas bloquer l'event loop des moteurs de trading.
        """
        if not headlines:
            return {"score": 0.0, "n": 0}
        scores = await asyncio.to_thread(
            lambda: [self.scorer.score(h) for h in headlines]
        )
        if signs is not None:
            scores = [score * sign for score, sign in zip(scores, signs)]
        mean = sum(scores) / len(scores)
        return {"score": mean, "n": len(scores)}

    # ── Anti-flapping ───────────────────────────────────────────────────
    def _today(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _resolve(
        self, symbol: str, desired_regime: str, desired_mult: float
    ) -> Tuple[str, float, bool]:
        """
        Arbitre entre le régime désiré (score courant) et le budget de
        bascules journalier.

        Returns:
            (regime_effectif, multiplicateur_effectif, figé?)
            Figé=True → budget de bascules épuisé : on rejoue la dernière
            décision du régime courant jusqu'au jour UTC suivant.
        """
        max_changes = int(SENTIMENT_CONFIG["max_regime_changes_per_day"])
        today = self._today()
        st = self._regime.get(symbol)
        if st is None or st["date"] != today:
            st = {"date": today, "changes": 0, "regime": "aligned", "mult": 1.0}
            self._regime[symbol] = st

        if desired_regime == st["regime"]:
            # Pas de bascule : on suit le score courant (intensité mise à jour)
            if desired_regime == "conflict":
                st["mult"] = desired_mult
            return st["regime"], st["mult"], False
        if st["changes"] < max_changes:
            st["changes"] += 1
            st["regime"] = desired_regime
            st["mult"] = desired_mult if desired_regime == "conflict" else 1.0
            return st["regime"], st["mult"], False
        # Budget épuisé → dernière décision figée jusqu'à demain UTC
        return st["regime"], st["mult"], True

    def _apply_hysteresis(self, symbol: str, score: float) -> float:
        """
        Si le symbole est en régime « conflict », exige que le score repasse
        sous (reduce_threshold − hysteresis) avant d'autoriser le retour à
        « aligned ». Implémenté en relevant artificiellement le seuil effectif
        vu par l'appelant : on retourne le score « amorti ».
        """
        st = self._regime.get(symbol)
        if not st or st.get("regime") != "conflict":
            return score
        hyst = float(SENTIMENT_CONFIG["hysteresis"])
        block_th = float(SENTIMENT_CONFIG["block_threshold"])
        reduce_th = float(SENTIMENT_CONFIG["reduce_threshold"]) - hyst
        a = abs(score)
        if a > block_th:
            return score          # toujours en conflit fort
        if a > reduce_th:
            # reste en conflit (réduit) tant que pas repassé sous le seuil amorti
            sign = 1.0 if score > 0 else -1.0
            return sign * max(a, float(SENTIMENT_CONFIG["reduce_threshold"]) + 1e-9)
        return score              # sortie de conflit confirmée

    # ── Décision ────────────────────────────────────────────────────────
    @staticmethod
    def _is_exempt(strategy_name: str) -> Optional[str]:
        """Retourne la raison d'exemption, ou None."""
        name = (strategy_name or "").upper()
        for key, reason in (
            ("excluded_strategies", "strategy trades news (whitelist)"),
            ("contrarian_strategies", "contrarian strategy (veto would kill setups)"),
            ("basket_strategies", "basket/relative-value strategy"),
        ):
            for s in SENTIMENT_CONFIG.get(key, []):
                if s.upper() == name:
                    return reason
        return None

    async def evaluate(
        self,
        symbol: str,
        direction: str,
        strategy_name: str = "",
    ) -> Dict[str, Any]:
        """
        Évalue un signal technique contre le sentiment courant.

        Args:
            symbol: ex. "EURUSD"
            direction: "BUY" | "SELL" (insensible à la casse)
            strategy_name: nom de la stratégie (pour exemptions + log)

        Returns:
            {"decision": ALLOW|REDUCE|BLOCK, "volume_multiplier": float,
             "score": float, "n_articles": int, "reason": str}
        """
        result: Dict[str, Any] = {
            "decision": ALLOW,
            "volume_multiplier": 1.0,
            "score": 0.0,
            "n_articles": 0,
            "reason": "default",
        }
        try:
            if not SENTIMENT_CONFIG["enabled"]:
                result["reason"] = "filter disabled"
                return result

            exempt = self._is_exempt(strategy_name)
            if exempt:
                result["reason"] = exempt
                self._log_decision(strategy_name, symbol, direction, result)
                return result

            # Score oriented for the pair: > 0 means the pair should rise. Good news on the
            # quote currency (USD in EURUSD) counts against it; other subjects are dropped.
            oriented = [
                (h, 1 if o is None else o)
                for h in await self.provider.get_symbol_headlines(symbol)
                for o in [orientation(symbol, h)]
                if o != 0
            ]
            agg = await self.aggregate_score([h for h, _ in oriented], [s for _, s in oriented])
            result["score"] = round(agg["score"], 4)
            result["n_articles"] = agg["n"]

            if agg["n"] < int(SENTIMENT_CONFIG["min_articles"]):
                result["reason"] = f"not enough articles ({agg['n']})"
                self._log_decision(strategy_name, symbol, direction, result)
                return result

            # One regime per direction: a BUY then a SELL on the same score is not a change of
            # sentiment, and alternating them used up the daily budget, then froze the wrong answer.
            d = direction.strip().upper()
            regime_key = f"{symbol}:{d}"
            score = self._apply_hysteresis(regime_key, float(agg["score"]))
            block_th = float(SENTIMENT_CONFIG["block_threshold"])
            reduce_th = float(SENTIMENT_CONFIG["reduce_threshold"])
            d = direction.strip().upper()

            # Désaccord = sentiment haussier (score>0) avec SELL, ou l'inverse
            disagree = (score > 0 and d == "SELL") or (score < 0 and d == "BUY")
            a = abs(score)

            if not disagree or a <= reduce_th:
                desired_regime, desired_mult = "aligned", 1.0
                reason = "aligned" if not disagree else "below reduce threshold"
            elif a > block_th:
                desired_regime, desired_mult = "conflict", 0.0
                reason = f"strong disagreement |score|={a:.2f} > {block_th}"
            else:
                desired_mult = float(SENTIMENT_CONFIG["reduce_factor"])
                desired_regime = "conflict"
                reason = f"moderate disagreement {reduce_th} < |score|={a:.2f} <= {block_th}"

            regime, mult, frozen = self._resolve(regime_key, desired_regime, desired_mult)
            if regime == "aligned":
                result["decision"] = ALLOW
                result["volume_multiplier"] = 1.0
            else:
                result["decision"] = BLOCK if mult == 0.0 else REDUCE
                result["volume_multiplier"] = mult
            if frozen:
                reason = f"regime frozen (max changes/day) → last decision kept ({reason})"
            result["reason"] = reason

            self._log_decision(strategy_name, symbol, direction, result)
            return result
        except Exception as e:
            logger.warning("Sentiment filter error (%s) — BLOCK par précaution", e)
            result["decision"] = BLOCK
            result["volume_multiplier"] = 0.0
            result["reason"] = f"error: {e}"
            return result

    # ── Log structuré ───────────────────────────────────────────────────
    @staticmethod
    def _log_decision(
        strategy_name: str, symbol: str, direction: str, result: Dict[str, Any]
    ) -> None:
        payload = {
            "strategy": strategy_name,
            "symbol": symbol,
            "technical_signal": direction.upper(),
            "sentiment_score": result.get("score", 0.0),
            "n_articles": result.get("n_articles", 0),
            "decision": result.get("decision", ALLOW),
            "volume_multiplier": result.get("volume_multiplier", 1.0),
            "reason": result.get("reason", ""),
            "ts": datetime.now(timezone.utc).isoformat(),
        }
        logger.info("SENTIMENT_DECISION %s", json.dumps(payload, ensure_ascii=False))


# ── Singleton paresseux ─────────────────────────────────────────────────
_INSTANCE: Optional[SentimentFilter] = None


def get_sentiment_filter() -> SentimentFilter:
    global _INSTANCE
    if _INSTANCE is None:
        _INSTANCE = SentimentFilter()
    return _INSTANCE
