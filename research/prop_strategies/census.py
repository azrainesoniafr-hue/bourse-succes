"""Phase 1 census: every strategy family found, its source, level of evidence and FTMO fit. Writes
results/strategy_census.csv and results/strategy_census.md. Sources read on 2026-11-06 to 2026-11-08.

Evidence: "chiffré" = published backtest or paper with numbers; "témoignage" = trader account, unverified;
"théorie" = rules or idea only. Marketing claims are not counted as evidence.
"""
import csv
from pathlib import Path

C = "chiffré"
T = "témoignage"
H = "théorie"
OK = "compatible"

# id, family, name, rules (entry / exit), timeframe, symbols, announced RR, source, evidence, FTMO fit, verdict
ROWS = [
    # ICT / SMC
    (1, "ICT/SMC", "Silver Bullet", "FVG de 3 bougies formé dans 03-04, 10-11 ou 14-15 h New York après une prise de liquidité ; entrée au retour dans le FVG, stop derrière le swing, cible la liquidité opposée", "M1-M5", "US100, US500, EURUSD, GBPUSD", "≈ 2", "innercircletrader.net/tutorials/ict-silver-bullet-strategy/ ; tradingview.com/script/SuBXi3p8-ICT-Silver-Bullet-Backtest/", H, OK, "présélectionnée (version M15)"),
    (2, "ICT/SMC", "Turtle Soup / prise de liquidité du plus haut ou plus bas de la veille", "Le prix dépasse le plus haut (bas) de la veille puis revient dedans pendant Londres ou New York ; entrée contre la cassure, stop au-delà de l'extrême", "M5-M15", "FX, or, indices", "2-3", "ictkillzone.com/ict-turtle-soup ; Raschke et Connors, Street Smarts (1995)", H, OK, "présélectionnée"),
    (3, "ICT/SMC", "Judas Swing", "Faux départ à l'ouverture de Londres ou New York contre le biais du jour, puis retournement", "M5-M15", "FX", "2", "liquidityscan.io/blog/judas-swing-vs-turtle-soup-an-ict-traders-guide", H, OK, "fusionnée avec n°2 (même mécanisme) ; version bot ICT_KILLZONE_JUDAS non validée"),
    (4, "ICT/SMC", "Order Block + Break of Structure", "Dernière bougie opposée avant une cassure de structure ; entrée au retour dans le bloc", "M15-H1", "FX, or", "2-5", "backtrex.com/en/blog/ict-order-block-backtest-strategy", H, OK, "rejetée : définition du bloc ambiguë"),
    (5, "ICT/SMC", "Fair Value Gap seul", "Entrée au retour dans un écart de 3 bougies dans le sens de la tendance", "M5-H1", "tous", "2", "ftmo.com/en/blog/boost-your-trading-edge-with-the-fair-value-gap-strategy/", H, OK, "couverte par n°1"),
    (6, "ICT/SMC", "Breaker Block", "Order block cassé qui devient support ou résistance", "M15-H1", "FX", "2-3", "backtrex.com/en/blog/ict-breaker-block-trading-guide", H, OK, "rejetée : ambiguë"),
    (7, "ICT/SMC", "OTE (retracement 62-79 %)", "Après un déplacement, entrée dans la zone 62-79 % de Fibonacci", "M5-H1", "FX", "3", "innercircletrader.net (tutoriels OTE)", H, OK, "rejetée : choix du swing ambigu"),
    (8, "ICT/SMC", "Power of 3 (AMD)", "Accumulation, manipulation, distribution sur la bougie journalière", "H1-D1", "FX, indices", "n.c.", "innercircletrader.net", H, OK, "rejetée : non codable sans arbitraire"),
    (9, "ICT/SMC", "Killzones + CHoCH", "Changement de caractère de structure dans une killzone", "M5-M15", "FX", "2", "strategyarena.io/en/blog/smart-money-concepts-ict-strategie", H, OK, "rejetée : ambiguë ; bot KILLZONE_OB non validé"),
    (10, "Prix", "Zones d'offre et de demande", "Zone de départ d'un mouvement fort, entrée au retour, analyse multi-unités de temps", "M1-D1", "FX", "3+", "myfundedcapital.com/supply-and-demand-trading/ ; reddit.com/r/Forex (trader financé 3 fois FTMO)", T, OK, "rejetée : discrétionnaire"),
    # Session breakouts
    (11, "Cassure de session", "Cassure du range asiatique à Londres", "Range 03:00-08:00 serveur ; ordre au-delà du range + marge, stop de l'autre côté ou plafonné, cible en R, sortie le soir", "M15", "GBPUSD, EURUSD, or", "2-2,5", "dépôt GitHub TradingTPSL (lu le 2026-11-06, voir Strategies-Novembre-2026) ; bot ASIAN_RANGE et LONDON_BREAKOUT_XAU", C, OK, "présélectionnée"),
    (12, "Cassure de session", "Opening Range Breakout New York (5 min)", "Sens de la 1re bougie de 5 min après 09:30 ; stop au plus bas (haut) du range, cible 10 R ou clôture", "M5", "QQQ, actions « in play »", "10", "papers.ssrn.com/sol3/papers.cfm?abstract_id=4416622 ; abstract_id=4729284 (Zarattini, Aziz, Barbon)", C, OK, "présélectionnée (indices, range 15-30 min en M15)"),
    (13, "Cassure de session", "ORB Londres 07:00-07:15", "Range des 15 premières minutes de Londres, cassure", "M5-M15", "GBPUSD", "2", "bot ORB_LONDON_OPEN", C, OK, "couverte par n°11 ; stratégie du bot interdite de modification"),
    (14, "Cassure de volatilité", "Crabel NR7 / inside day", "Jour le plus étroit des 7 derniers (ou inside day) ; cassure du range le lendemain, sortie en fin de journée", "D1 + intraday", "indices, FX", "1-2", "quantifiedstrategies.com/nr7-trading-strategy-toby-crabel/ ; Crabel, Day Trading with Short Term Price Patterns (1990)", C, OK, "présélectionnée"),
    (15, "Cassure de volatilité", "Volatility breakout de Larry Williams", "Achat si le prix dépasse l'ouverture + k × range de la veille (vente symétrique), sortie à la clôture", "D1 + intraday", "indices, FX", "n.c.", "plutux.ai/resources/trading-systems/volatility-breakout-larry-williams", C, OK, "présélectionnée"),
    (16, "Cassure de volatilité", "Dual Thrust", "Bornes ouverture ± k × max(HH-LC, HC-LL) sur N jours", "D1 + intraday", "futures", "n.c.", "classique (Michael Chalek)", H, OK, "couverte par n°15"),
    (17, "Momentum intraday", "Noise area « Beat the Market »", "Cassure d'une bande de bruit horaire, stop VWAP, sortie à la clôture", "M1-M30", "SPY", "n.c.", "papers.ssrn.com/sol3/papers.cfm?abstract_id=4824172 ; github.com/PazSheimy/spy-intraday-momentum-oos", C, OK, "rejetée : Sharpe 1,33 publié, 0,39 hors échantillon (test indépendant)"),
    (18, "Momentum intraday", "1re demi-heure → dernière demi-heure", "Signe du rendement veille 16:00 → 10:00, position de 15:30 à 16:00", "M30", "SPY", "n.c.", "Gao, Han, Li, Zhou, JFE 2018", C, OK, "rejetée par la batterie du 2026-11-08 (brut nul après 2013)"),
    (19, "Momentum intraday", "Journée → dernière demi-heure", "Signe veille 16:00 → 15:30, position jusqu'à 16:00", "M30", "60 futures", "n.c.", "Baltussen, Da, Lammers, Martens, JFE 2021", C, OK, "rejetée par la batterie (brut nul après 2020)"),
    # Trend following
    (20, "Tendance", "Croisement de moyennes + filtre ADX", "EMA rapide croise EMA lente, ADX au-dessus d'un seuil ; stop ATR, sortie au croisement inverse", "H1", "tous", "n.c.", "classique (Murphy, Technical Analysis of the Financial Markets)", H, OK, "présélectionnée"),
    (21, "Tendance", "Holy Grail de Linda Raschke", "ADX(14) > 30, premier retour sur l'EMA 20 ; entrée au-dessus du haut de la bougie de retour, stop sous le bas", "H1-D1", "tous", "n.c.", "therighttrader.com/learn/trading-strategies/holy-grail-setup ; edgelabtrading.com/blog/holy-grail-trading-strategy/", H, OK, "présélectionnée"),
    (22, "Tendance", "Turtle / Donchian 20-55", "Cassure du plus haut (bas) de N bougies, stop 2 ATR, sortie sur canal opposé de N/2", "D1 (testé ici en H1-H4)", "futures, FX", "n.c.", "plutux.ai/resources/trading-systems/turtle-trading-breakout/rules ; règles originales (PDF sur github.com/brookswoolf)", C, OK, "présélectionnée"),
    (23, "Tendance", "Supertrend", "Achat quand le prix passe au-dessus de la bande ATR, sortie au retournement", "H1", "tous", "n.c.", "loomiai.io/learn/supertrend-indicator-strategy-backtest/ ; quantzee.com/supertrend-backtest-full-results/", C, OK, "présélectionnée"),
    (24, "Tendance", "Croisement MACD", "MACD croise sa ligne de signal", "H1-D1", "tous", "n.c.", "classique (Appel)", H, OK, "couverte par n°20"),
    (25, "Tendance", "Ichimoku + RSI + Fibonacci", "Analyse descendante, nuage et Kijun", "H4-D1", "FX", "n.c.", "ftmo.com/en/blog/top-down-analysis-using-ichimoku-rsi-and-fibonacci/", H, OK, "rejetée : discrétionnaire"),
    (26, "Tendance", "Parabolic SAR", "Stop and reverse de Wilder", "H1-D1", "tous", "n.c.", "Wilder, New Concepts in Technical Trading Systems (1978)", H, OK, "couverte par n°23"),
    (27, "Tendance", "Time-series momentum 12 mois", "Signe du rendement sur 12 mois, position à volatilité visée", "D1-M", "multi-actifs", "n.c.", "Moskowitz, Ooi, Pedersen, JFE 2012", C, OK, "rejetée le 2026-11-07 (D1 2013-2026)"),
    (28, "Tendance", "Tendance + carry (Carver)", "Combinaison de signaux EWMAC et carry", "D1", "multi-actifs", "n.c.", "Carver, Systematic Trading (2015)", C, OK, "rejetée le 2026-11-07"),
    (29, "Tendance", "Heikin-Ashi", "Suite de bougies Heikin-Ashi de même couleur", "H1-H4", "tous", "n.c.", "classique", H, OK, "rejetée : redondante avec n°20"),
    (30, "Tendance", "Triple Screen d'Elder", "Tendance hebdo, oscillateur journalier, entrée intraday", "W-D1-H1", "tous", "n.c.", "Elder, Trading for a Living (1993)", H, OK, "rejetée : couverte par n°20 et n°31"),
    # Mean reversion
    (31, "Retour à la moyenne", "RSI(2) de Connors", "Au-dessus de la SMA 200, achat si RSI(2) < 5-10, sortie au-dessus de la SMA 5", "D1 (testé ici aussi en H1)", "indices", "n.c.", "quantifiedstrategies.com/rsi-2-strategy/ ; Connors et Alvarez, Short Term Trading Strategies That Work (2008)", C, OK, "présélectionnée"),
    (32, "Retour à la moyenne", "Retour dans les bandes de Bollinger", "Clôture hors de la bande (20, 2) puis retour ; sortie à la moyenne, stop ATR", "M15-H1", "FX", "n.c.", "tradingplan.io/strategies/bollinger-band-mean-reversion/", H, OK, "présélectionnée"),
    (33, "Retour à la moyenne", "Pullback ou retour au VWAP", "Retour vers le VWAP de séance", "M5-M15", "indices, or", "n.c.", "ftmo.com/en/blog/the-vwap-pullback-strategy-trade-with-volume-not-emotion/", H, OK, "rejetée ici : pas de volume dans les données 2012-2026"),
    (34, "Retour à la moyenne", "IBS (internal bar strength)", "Achat à la clôture si (C-L)/(H-L) < 0,2, sortie à la clôture suivante ou IBS > 0,8", "D1", "indices", "n.c.", "quantifiedstrategies.com/ibs-internal-bar-strength-indicator-strategies/", C, OK, "présélectionnée"),
    (35, "Retour à la moyenne", "Scalping de nuit, séance asiatique", "Écart à une moyenne ou à une bande pendant la séance calme, sortie rapide, stop large", "M5-M15", "EURCHF, EURGBP, EURUSD", "< 1", "easurvivors.com/ea/smart-owl-fx-mt5 ; pineify.app/mql5/night-scalper-ea", T, OK, "présélectionnée (avec écart réel de minuit)"),
    (36, "Retour à la moyenne", "Stochastique / Williams %R", "Survente ou surachat", "M15-H1", "tous", "n.c.", "classique (Lane, Williams)", H, OK, "couverte par n°31"),
    (37, "Retour à la moyenne", "CCI", "Sortie des niveaux ±100", "H1", "tous", "n.c.", "Lambert (1980)", H, OK, "couverte par n°31"),
    (38, "Retour à la moyenne", "Retour dans le canal de Keltner", "Clôture hors canal ATR puis retour", "M15-H1", "tous", "n.c.", "classique", H, OK, "couverte par n°32"),
    # Volatility
    (39, "Volatilité", "TTM Squeeze", "Bollinger à l'intérieur de Keltner, puis sortie ; entrée dans le sens du momentum", "H1", "tous", "n.c.", "volatilitybox.com/research/ttm-squeeze-indicator/ ; Carter, Mastering the Trade (2005)", H, OK, "présélectionnée"),
    (40, "Prix", "Inside bar / bougie de retournement", "Cassure d'une inside bar, pin bar, englobante", "H4-D1", "tous", "n.c.", "classique", H, OK, "couverte par n°14"),
    # Calendar / academic
    (41, "Calendaire", "Devises selon l'heure locale", "Vendre l'EUR/USD 07:00 Londres → 08:00 NY, l'acheter 08:00 → 16:00 NY", "H1", "EURUSD", "n.c.", "Breedon et Ranaldo, JMCB 2013", C, OK, "rejetée par la batterie (effet éteint depuis 2018)"),
    (42, "Calendaire", "Dérive avant la Fed", "Achat 24 h avant l'annonce FOMC", "M15", "US500", "n.c.", "Lucca et Moench, JF 2015", C, "news : interdit sur compte Standard financé", "rejetée par la batterie"),
    (43, "Calendaire", "Dérive de nuit", "Achat 16:00 → 09:30", "D1", "US500", "n.c.", "Cliff, Cooper, Gulen 2008", C, OK, "rejetée par la batterie (swap)"),
    (44, "Calendaire", "Tournant du mois", "Achat du jour -1 au jour +3", "D1", "US500", "n.c.", "McConnell et Xu, FAJ 2008", C, OK, "rejetée par la batterie"),
    (45, "Calendaire", "Halloween", "Achat de novembre à avril", "D1", "US500", "n.c.", "Bouman et Jacobsen, AER 2002", C, OK, "rejetée par la batterie"),
    (46, "Calendaire", "Or pendant les heures asiatiques", "Achat de l'or pendant les heures d'Asie", "H1", "XAUUSD", "n.c.", "mémoire CBS 2019 (research.cbs.dk)", C, OK, "rejetée : perd après coûts selon ses auteurs"),
    # Fundamentals / others
    (47, "Fondamental", "Positionnement COT", "Positions des grands spéculateurs, analyse mensuelle", "D1-W", "FX", "n.c.", "ftmo.com/en/blog/how-do-our-best-ftmo-traders-trade/ (Paul) ; bot PAUL_COT_FUNDAMENTAL", T, OK, "rejetée ici : COT hebdomadaire absent des données locales"),
    (48, "Fondamental", "Trading de news (straddle)", "Ordres de part et d'autre avant une publication", "M1", "FX, indices", "n.c.", "pratique courante", H, "interdit à ±2 min sur compte Standard financé", "rejetée"),
    (49, "Arbitrage", "Paires cointégrées (stat arb)", "Écart EURUSD/GBPUSD en z-score", "H1", "FX", "n.c.", "bot STATISTICAL_ARBITRAGE", H, OK, "rejetée : deux jambes, désactivée en paper par le propriétaire"),
    (50, "Arbitrage", "Ratio or/argent", "Retour à la moyenne du ratio", "D1", "XAUUSD, XAGUSD", "n.c.", "classique", H, OK, "rejetée : deux jambes"),
    (51, "Carry", "Carry trade FX", "Long devise à taux élevé", "D1", "FX", "n.c.", "littérature carry", C, OK, "couverte par n°28"),
    (52, "Prix", "Swing Fibonacci (Juan, FTMO)", "Analyse descendante, Fibonacci, structure, séance de NY, GBPJPY", "H1-H4", "GBPJPY", "élevé", "ftmo.com/en/blog/how-do-our-best-ftmo-traders-trade/ ; bot JUAN_SWING_FIB", T, OK, "rejetée : discrétionnaire (version bot testée)"),
    (53, "Gestion", "Pyramidage (Pepijn, FTMO)", "Ajouts de positions sur la tendance en M5", "M5", "or, FX", "élevé", "ftmo.com/en/blog/how-do-our-best-ftmo-traders-trade/ ; bot PEPIJN_PYRAMID", T, "risque : empilement par idée interdit", "rejetée"),
    (54, "Gestion", "Grille / martingale", "Ajouts contre la position sans stop", "tous", "tous", "n.c.", "pratique courante", H, "interdite par le cahier des charges", "rejetée"),
    (55, "Gestion", "Hedging, arbitrage de latence", "Positions opposées, flux lent", "tous", "tous", "n.c.", "ftmo.com/en/forbidden-trading-practices/", H, "interdit par FTMO", "rejetée"),
    (56, "Volume", "Volume profile (POC, value area)", "Rebond sur le POC ou les bords de la value area", "M15-H1", "indices, or", "n.c.", "bot VOLUME_PROFILE", H, OK, "rejetée ici : pas de volume 2012-2026"),
    (57, "Volume", "Order flow / delta", "Déséquilibre acheteurs-vendeurs, absorption", "tick", "futures", "n.c.", "FTMO blog « Order Flow: Advanced Strategies »", H, OK, "rejetée : pas de données d'ordres"),
    (58, "Prix", "Wyckoff, Elliott, harmoniques", "Phases, vagues, figures", "H1-D1", "tous", "n.c.", "classique", H, OK, "rejetée : non codable sans arbitraire"),
]

FIELDS = ["id", "famille", "nom", "regles", "unite_de_temps", "symboles", "rr_annonce", "source", "preuve", "ftmo", "verdict"]


def main():
    out = Path(__file__).resolve().parent / "results"
    out.mkdir(exist_ok=True)
    with open(out / "strategy_census.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(FIELDS)
        w.writerows(ROWS)
    lines = ["| # | Famille | Stratégie | Règles | UT | Symboles | RR annoncé | Source | Preuve | FTMO | Verdict |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    lines += ["| " + " | ".join(str(x).replace("|", "/") for x in row) + " |" for row in ROWS]
    (out / "strategy_census.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    pre = [r for r in ROWS if r[-1].startswith("présélectionnée")]
    print(f"{len(ROWS)} strategies, {len(pre)} preselected:", ", ".join(f"{r[0]} {r[2]}" for r in pre))


if __name__ == "__main__":
    main()
