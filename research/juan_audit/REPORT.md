# Unités des backtests et JUAN_SWING_FIB (25/11/2026)

Lecture seule : aucune stratégie, aucun fichier du bot modifié. Demande : vérifier les unités (« tu te trompes sur tes unités »).

## 1. Unités : dollars par point et par lot (18 symboles, MT5 en direct, `units.py`)
Moteur, validateur et Paper : même valeur que MT5 à 0 % près sur 12 symboles, jusqu'à +1,6 % (USDCAD) ; Paper +2,7 % sur EURJPY,
GBPJPY, AUDJPY. Aucune erreur de facteur 10 ou 100. (Les valeurs de secours du Live diffèrent pour BTCUSD ×100 et USDCAD +42 %, mais ne
servent que si MT5 ne répond pas, et réduisent le lot.)

## 2. Chalom refait à la main (`hand_chalom.py`, pandas seul, sans le moteur)
US100 : 57 jours communs sur 60, écart max 0,004 R. US500 : 59 sur 60, 0,009 R. L'unité est juste, mais **1 R Chalom = 3 ATR = 1 126 points
de Nasdaq** (213 sur US500) : un gain moyen de 264 points ne vaut que 0,25 R. Pour JUAN, 1 R sur US100 vaut quelques centaines de points.

**Le « +1,0 R en 3 ans » de mon rapport était fragile** : quand US100 et US500 donnent un signal le même jour, une seule position est prise ;
j'avais pris US100 (ordre du fichier). US500 d'abord : +3,0 R ; tirage au sort : +2,0 R en moyenne (0,85 à 3,44) (`tie_chalom.py`). Toujours trop
petit pour un challenge.

## 3. Le vrai écart d'unité trouvé : la taille du lot dans le validateur et le BacktestEngine
Le Live et le Paper calculent le lot sur un stop d'au moins `MIN_SL_PIPS` (15 pips sur EURUSD, 5 $ sur l'or…) et sans plafond de lot. Le
validateur divise par le stop réel, sans plancher, avec un maximum de 2 lots, et sans la commission. Sur JUAN, **44 % des trades ont un stop
plus serré que ce plancher**. Exemple : AUDJPY du 04/11/2026, stop de 3,5 pips : +51,6 R et +2 254 $ dans le validateur, +8,6 R du compte en
Live. Le signe du résultat change pour US500, USDJPY (+31 R brut, −17 R du compte) et l'or (−7 brut, +28 R du compte).

## 4. JUAN_SWING_FIB
| | Trades | Gagnants | Résultat |
|---|---|---|---|
| Live (fermés, depuis le 16/11) | 7 | 2 | −25 $, −0,12 R |
| Live (3 ouverts le 25/11, 16:05 UTC) | 3 | | +6,2 R latents (BTC +5,1) |
| Paper (06/11 au 25/11) | 13 | 5 | **+1 361 $, +30,3 R** (or +14,7, argent +9,4, GBPJPY +6,8, EURUSD +6,0) |
| Rejeu du validateur, mêmes bougies FTMO | | | retrouve les trades : or +13,98 R (réel +14,67), EURUSD +5,81 (+5,99), UKOIL −1,06 (−1,03) |
| **Backtest 4,3 ans, bougies FTMO, 18 symboles** | 3 850 | 16 % | **−300 R du compte** (−0,078 R par trade ; aucune preuve d'un gain, p = 0,98) |
| Même chose avec la règle du compte (3 positions, corrélation, 1 par symbole, ordre du Live) | 1 295 | 15 % | **−128 R** (−0,10 R par trade) ; 40 ordres au hasard : 0 % positifs (−206 à −34) |

Par année (R du compte, toutes les positions) : 2022 −4, 2023 −191, 2024 −44, 2025 **+34**, 2026 −96. Sans les 10 meilleurs trades : −484 R.

Une journée à +3 R arrive **71 à 76 fois en 4 ans** (sur ~650 jours de trading) : c'est vrai, et cela ne rend pas la stratégie gagnante, car
84 % des trades perdent environ 1 R. Une fenêtre de 19 jours à +13,6 % (le Paper) arrive dans 5 % des cas, une à −5 % ou pire dans 35 %.
Challenge phase 1 (un départ par mois, P&L réalisé seulement, 46 départs, risque divisé par deux sous le capital) : 10 réussis à 1 %, 7 à 0,5 %, le reste échoue.

## 5. Limites
- Par symbole, le validateur attend 4 h après une sortie et ne prend pas un second signal tant qu'il est en position ; le compte est
  simulé après coup. Ni filtre de sentiment, ni news, ni limite de trades par heure.
- Coûts : spread fixe du moteur, commission 6 $, swaps. Stop et objectif dans la même bougie : stop.
- H1 et H4 refaits à partir du M15 FTMO, identiques à ceux de MT5 (écart 0) ; D1 lu chez MT5.
- JUAN est gelé, rien n'a été choisi à partir de ces résultats. Les trois semaines du Paper font partie des 4 ans.
- `fetch_bars.py` lit les bougies par le pont ; `longrun.py` tourne dans l'image du bot (réseau coupé) avec les montages indiqués dedans.

## 6. Correction (même jour, « Oui, corrige »)
`backtesting/sizing.py` donne au validateur et au BacktestEngine le lot du Live. JUAN, 4 ans, 18 symboles, comptes séparés de 10 000 $ :
somme −12 218 $ au lieu de −31 595 $, 3 876 trades au lieu de 3 850 (un refus libère la place d'un signal suivant). Signes qui changent : US500 (+),
USDJPY (−) ; l'or passe de −1 218 $ à −208 $. Toujours perdant. Les 10 meilleures paires de la validation : aucune approuvée avant ni après
(la plus proche, EMA_PULLBACK sur l'or : Sharpe hors échantillon 0,41 → 0,62, Deflated Sharpe 0,05 → 0,40, 0,95 exigé).

## 7. Validation complète rejouée avec le lot du Live (25/11, soir ; `val_symbol.py`, `val_compare.py`)
8 symboles avec données × 22 stratégies = 176 tests, comparés aux 220 de la nuit (44 n'ont pas de données, 8 sont MOMENTUM_CROSS_ASSET sans
ses symboles D1) : 168 paires comparables.

| 168 paires | Avant | Après |
|---|---|---|
| Approuvées | 0 | 0 |
| Sharpe in-sample > 0 | 21 | 16 |
| Sharpe walk-forward > 0 | 27 | 28 |
| Sharpe in-sample moyen | −0,713 | −0,715 |
| Sharpe walk-forward moyen | −0,790 | −0,701 |
| Drawdown moyen (médiane) | 34,5 % (20,4) | 26,2 % (17,5) |
| Sharpe ≥ 0,5 / p < 0,05 / p WF < 0,05 / pass rate ≥ 0,5 | 5 / 3 / 1 / 0 | 4 / 3 / 2 / 0 |

- Le drawdown baisse sur 149 paires sur 168. L'ancien validateur forçait 0,01 lot même quand ce lot dépassait le risque : SMC_ICT_BEST
  sur l'argent descendait à −144 % de drawdown, c'est-à-dire sous zéro ; −70 % maintenant.
- Les nombres de trades ne changent que sur l'or et l'argent (refus du lot minimum, qui libèrent la place d'un autre signal), et de 2 trades
  sur 3 paires GBPJPY. TREND_BREAKOUT_D1 sur l'argent : 31 → 1.
- Passent négatives : JUAN EURJPY et USDJPY, PAUL_COT EURUSD et XAGUSD, SILVER_BULLET USDJPY, TREND_BREAKOUT_D1 XAGUSD. ASIAN_RANGE
  sur l'or : 0,55 → 0,00.
- Les plus proches de l'approbation restent EMA_PULLBACK XAUUSD (DSR 0,40) et ORB_LONDON_OPEN GBPUSD (0,19), très loin de 0,95, et aucune
  ne passe le taux de réussite des fenêtres (0,29 et 0,08 pour 0,50 exigé). Rien n'a été choisi à partir de ces résultats.

Erreur de ma part corrigée : le premier passage des deux SMC_ICT donnait 0 trade, parce que je n'avais pas monté `FTMO_SMC_ICT_BEST.py`
dans le conteneur isolé (échec d'import muet). Les 16 tests ont été refaits avec le fichier, en lecture seule.

Correction (26/11) : la ligne des seuils comptait d'abord les p walk-forward ≤ 0,15 (6 puis 5) ; le validateur exige < 0,05
(`THRESHOLD_WF_PVALUE`) : 1 puis 2 paires.

## 8. Les 18 symboles du Live dans la validation de nuit (26/11 ; `val_new_symbols.py`)
Demande : « essais et données FTMO » (liste tirée des exports Discord, points 2 et 4).

- **Données** : 9 symboles du Live n'avaient aucun historique (AUDUSD, US30, NZDUSD, USDCAD, USDCHF, AUDJPY, BTCUSD, USOIL, UKOIL).
  Le chargeur lit maintenant les bougies M15 de FTMO (MT5, 2022-11 au 06/11/2026, la veille du test en avant après lequel la validation
  ne lit rien ; BTCUSD depuis 2023-12) quand HistData manque : `backtest-data/ftmo/make_csv.py`. Contrôle : identiques aux bougies que
  le pont renvoie, écart 0 sur 3 288 à 3 932 bougies communes par symbole. Pas de téléchargement. US500 avait déjà HistData.
- **Le lecteur CSV du chargeur n'avait jamais marché** (`errors=` n'existe pas dans pandas ; l'erreur était avalée). Corrigé.
- **Limite** : rien de plus fin que M15. 13 stratégies sur 22 demandent des bougies M5 ; sur les 9 symboles FTMO elles répondent « No backtest
  data for M5 » au lieu d'un résultat inventé, et le stop gagne quand stop et objectif tombent dans la même bougie M15. Pour les tester il
  faudrait des bougies M1 (Dukascopy, téléchargement à approuver). JUAN n'a pas besoin de M5.
- **Nombre d'essais** : 270 → 6 046 (5 560 réglages de la recherche + 27 stratégies × 18 symboles). Le Deflated Sharpe devient plus exigeant ;
  aucun verdict ne change, rien n'était approuvé.
- **Durée** : la nuit tourne sur 2 processus, chacun avec ses symboles (ses bougies). Estimation d'après les temps mesurés : 6 à 7 h au lieu de
  9 h 30 aujourd'hui pour 10 symboles. Prend effet au prochain redémarrage du backend (la liste des symboles et les voies sont dans le
  processus principal) ; le nouveau chargeur et le nombre d'essais servent dès cette nuit.
- **Contrôle** : les 168 résultats de la nuit du 26/11 sont identiques à mon rejeu isolé du 25/11 (trades, Sharpe IS et WF).

**Résultat des 10 nouveaux symboles** (220 tests, rejeu isolé, rien en base) : 0 approuvée. 100 paires avec trades, 117 sans M5, 3 sans trade.
Sharpe in-sample positif : 6 sur 100 ; walk-forward positif : 15. Aucune ne passe le taux de fenêtres gagnantes (0,50) ni le Deflated Sharpe.
Les meilleurs Sharpe walk-forward (PAUL_COT AUDUSD 1,25, TREND_BREAKOUT_D1 BTCUSD 1,15) reposent sur 10 et 13 trades. Pétrole : très
négatif partout (Sharpe in-sample moyen −2,7 sur UKOIL, −2,9 sur USOIL).

JUAN_SWING_FIB sur ses symboles sans historique :

| Symbole | Trades | Sharpe IS | Sharpe WF | Fenêtres gagnantes | Drawdown |
|---|---|---|---|---|---|
| AUDJPY | 127 | 0,45 | 0,27 | 34 % | 16 % |
| US30 | 196 | −0,04 | 0,25 | 29 % | 32 % |
| US500 (HistData) | 313 | 0,15 | −0,01 | 32 % | 26 % |
| AUDUSD | 206 | −0,60 | −0,68 | 34 % | 19 % |
| BTCUSD | 149 | −0,69 | −0,61 | 25 % | 22 % |
| USDCHF | 177 | −1,00 | −0,66 | 26 % | 17 % |
| NZDUSD | 172 | −0,84 | −0,92 | 26 % | 20 % |
| USOIL | 135 | −2,27 | −1,52 | 10 % | 7 % |
| USDCAD | 171 | −1,11 | −1,82 | 16 % | 28 % |
| UKOIL | 155 | −1,51 | −2,51 | 9 % | 9 % |

JUAN est donc maintenant validée sur ses 18 symboles : non approuvée sur aucun.
