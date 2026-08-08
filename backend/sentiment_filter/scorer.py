"""
Scoring de sentiment — principe "logit-to-score" (FinDPO, arXiv:2507.18417).

Au lieu d'un label discret, on récupère les probabilités softmax des 3 classes
(positive/negative/neutral) et on calcule un score continu :

    score = P(positive) − P(negative)   ∈ [-1, +1]

Calibration par température : les logits sont divisés par T avant le softmax
(T > 1 adoucit des prédictions surconfidentes). T est fitté par recherche sur
grille (minimisation de la NLL sur un jeu de validation) — cf.
`calibrate_temperature`.

Modèle principal : FinBERT (ProsusAI/finbert), chargé paresseusement.
Fallback déterministe : lexique financier local (aucune dépendance), utilisé
automatiquement si torch/transformers sont indisponibles.
"""
from typing import List, Optional, Tuple

from config.logging_config import get_logger
from sentiment_filter.config import SENTIMENT_CONFIG

logger = get_logger("sentiment.scorer")


# ── Lexique de fallback (finance) ─────────────────────────────────────────────
_POS_WORDS = {
    "surge", "surges", "rally", "rallies", "gain", "gains", "rise", "rises",
    "rose", "jump", "jumps", "soar", "soars", "beat", "beats", "strong",
    "stronger", "growth", "bullish", "upgrade", "upgrades", "record", "high",
    "boost", "boosts", "optimism", "optimistic", "hawkish", "recovery",
    "outperform", "profit", "profits", "positive", "rebound", "rebounds",
}
_NEG_WORDS = {
    "fall", "falls", "fell", "drop", "drops", "plunge", "plunges", "decline",
    "declines", "slump", "slumps", "crash", "crashes", "miss", "misses",
    "weak", "weaker", "recession", "bearish", "downgrade", "downgrades",
    "low", "loss", "losses", "fear", "fears", "dovish", "crisis", "risk",
    "selloff", "sell-off", "negative", "concern", "concerns", "warning",
    "cut", "cuts", "default", "inflation", "stagflation",
}


def _softmax(logits: List[float], temperature: float = 1.0) -> List[float]:
    import math
    t = max(temperature, 1e-3)
    m = max(logits)
    exps = [math.exp((x - m) / t) for x in logits]
    s = sum(exps)
    return [e / s for e in exps]


class SentimentScorer:
    """
    Convertit un texte financier en score continu [-1, +1].

    Usage :
        scorer = SentimentScorer()          # lazy — rien n'est chargé
        score = scorer.score("Fed hikes...")  # charge FinBERT au 1er appel
    """

    def __init__(self, temperature: Optional[float] = None):
        self.temperature = (
            temperature
            if temperature is not None
            else float(SENTIMENT_CONFIG["temperature"])
        )
        self._pipeline = None
        self._backend: Optional[str] = None  # "finbert" | "lexicon"

    # ── Chargement paresseux ────────────────────────────────────────────
    def _ensure_loaded(self) -> None:
        if self._backend is not None:
            return
        if SENTIMENT_CONFIG["model"] == "finbert":
            try:
                from transformers import pipeline  # noqa: PLC0415 (lazy)
                self._pipeline = pipeline(
                    "text-classification",
                    model=SENTIMENT_CONFIG["finbert_model_name"],
                    top_k=None,          # retourne les 3 logits/probas
                    truncation=True,
                    max_length=512,
                )
                self._backend = "finbert"
                logger.info("FinBERT chargé (%s)", SENTIMENT_CONFIG["finbert_model_name"])
                return
            except Exception as e:
                logger.warning("FinBERT indisponible (%s) — fallback lexique", e)
        self._backend = "lexicon"
        logger.info("Scorer en mode lexique (fallback déterministe)")

    @property
    def backend(self) -> str:
        self._ensure_loaded()
        return self._backend  # type: ignore[return-value]

    # ── API principale ──────────────────────────────────────────────────
    def score(self, text: str) -> float:
        """Score continu ∈ [-1, +1]. 0 = neutre / indéterminé."""
        if not text or not text.strip():
            return 0.0
        self._ensure_loaded()
        if self._backend == "finbert":
            return self._score_finbert(text)
        return self._score_lexicon(text)

    def score_probas(self, text: str) -> Tuple[float, float, float]:
        """Retourne (P_pos, P_neg, P_neu) après calibration par température."""
        if not text or not text.strip():
            return (0.0, 0.0, 1.0)
        self._ensure_loaded()
        if self._backend == "finbert":
            return self._probas_finbert(text)
        # Le lexique produit des pseudo-probas déjà "doux"
        s = self._score_lexicon(text)
        if s > 0:
            return (abs(s), 0.0, 1.0 - abs(s))
        if s < 0:
            return (0.0, abs(s), 1.0 - abs(s))
        return (0.0, 0.0, 1.0)

    # ── FinBERT ─────────────────────────────────────────────────────────
    def _probas_finbert(self, text: str) -> Tuple[float, float, float]:
        try:
            out = self._pipeline(text[:1024])
            # transformers>=4.44 avec top_k=None → [[{label, score}, ...]]
            scores = out[0] if isinstance(out[0], list) else out
            raw = {d["label"].lower(): float(d["score"]) for d in scores}
            # Les scores HF sont déjà des probas ; pour appliquer la
            # température correctement on repasse en logits (log p).
            import math
            eps = 1e-9
            logits = [
                math.log(max(raw.get("positive", eps), eps)),
                math.log(max(raw.get("negative", eps), eps)),
                math.log(max(raw.get("neutral", eps), eps)),
            ]
            p_pos, p_neg, p_neu = _softmax(logits, self.temperature)
            return (p_pos, p_neg, p_neu)
        except Exception as e:
            logger.warning("FinBERT scoring error: %s — neutre", e)
            return (0.0, 0.0, 1.0)

    def _score_finbert(self, text: str) -> float:
        p_pos, p_neg, _ = self._probas_finbert(text)
        return p_pos - p_neg

    # ── Lexique (fallback) ──────────────────────────────────────────────
    @staticmethod
    def _score_lexicon(text: str) -> float:
        words = {w.strip(".,;:!?()\"'").lower() for w in text.split()}
        pos = len(words & _POS_WORDS)
        neg = len(words & _NEG_WORDS)
        total = pos + neg
        if total == 0:
            return 0.0
        # Score borné, saturation douce (évite le 0/1 binaire)
        return max(-1.0, min(1.0, (pos - neg) / (total + 1.0) * 1.5))

    # ── Calibration par température (FinDPO §3) ─────────────────────────
    def calibrate_temperature(
        self,
        texts: List[str],
        labels: List[int],
        grid: Optional[List[float]] = None,
    ) -> float:
        """
        Fit T par minimisation de la NLL sur un jeu de validation.

        Args:
            texts: textes de validation
            labels: 1 = positif, -1 = négatif, 0 = neutre
            grid: candidats de température (défaut: 0.5 → 5.0 par 0.25)

        Returns:
            La température optimale (et l'installe sur self.temperature).
        """
        import math
        if not texts or len(texts) != len(labels):
            raise ValueError("texts/labels vides ou de longueurs différentes")
        grid = grid or [0.5 + 0.25 * i for i in range(19)]  # 0.5 .. 5.0

        # Probas brutes (T=1) une seule fois → on recale après
        saved_t, self.temperature = self.temperature, 1.0
        raw_probas = [self.score_probas(t) for t in texts]
        self.temperature = saved_t

        def nll(t: float) -> float:
            total = 0.0
            for (p_pos, p_neg, p_neu), y in zip(raw_probas, labels):
                eps = 1e-9
                logits = [math.log(max(p_pos, eps)), math.log(max(p_neg, eps)), math.log(max(p_neu, eps))]
                cal = _softmax(logits, t)
                idx = {1: 0, -1: 1, 0: 2}[y]
                total -= math.log(max(cal[idx], eps))
            return total / len(labels)

        best_t = min(grid, key=nll)
        self.temperature = best_t
        logger.info("Température calibrée: T=%.2f (NLL=%.4f)", best_t, nll(best_t))
        return best_t
