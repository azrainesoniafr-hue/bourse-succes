# SMC_ICT_BEST re-testée, 2026-11-09

La « meilleure » stratégie de décembre 2025, telle que le bot la trade aujourd'hui : trades produits par le simulateur de validation du bot (entrée à l'ouverture suivante, spread, glissement, commission, swap), 2020-01 à 2026-10, 8 symboles, 14 964 trades.
Analyse ajoutée après les résultats de l'étude régimes / sorties, descriptive. Code : `smc_focus.py`.

## En bref

- **Elle perd partout.** Espérance -0,220 R par trade en 2020-2023, -0,191 R en 2023-2026. 14 semestres négatifs sur 14, 16 paires symbole-période négatives sur 16.
- **Sur sa propre période de réglage** (juillet-décembre 2025), le bot fait -0,242 R par trade. Sur mars-octobre 2026, jamais vue par les réglages actuels (inchangés depuis le 2026-03-14) : -0,162 R.
- **Pas de marché baissier favorable.** En baissier -0,224 R (2020-2023) et -0,176 R (2023-2026), comme en haussier et en transition. Écart baissier moins le reste : p = 0,56 et 0,34 (bootstrap par mois), intervalle à 90 % qui contient 0. La règle de filtre fixée avant les résultats (garder les régimes positifs en 2020-2023 avec au moins 30 trades) ne garde un régime que sur 2 symboles sur 8 : GBPUSD en haussier, +0,002 R sur 357 trades en 2020-2023 puis -0,060 R sur 395 trades en 2023-2026 ; US100 en baissier, +0,087 R sur 302 trades en 2020-2023 puis +0,534 R sur 7 trades en 2023-2026.
- **Les sorties ne la sauvent pas.** Avec un objectif ou une sortie au temps, 1,8 % des 2 040 réglages gagnent en 2023-2026 et 0,3 % en 2020-2023. Les réglages choisis sont presque tous « pas d'objectif, pas de sortie au temps » (7 sur 8) : la position reste ouverte jusqu'au stop, souvent des mois, et le résultat suit la tendance du marché. Stop x2 : +0,123 R par trade en médiane, mieux sur 7 symboles sur 8, mais 0 symbole positif en 2023-2026.
- **Le bot dit la même chose.** La validation de nuit du 2026-11-09 trouve les mêmes nombres de trades par symbole, un Sharpe négatif partout, aucun symbole approuvé.

## D'où venait le +115 %

Les résultats de décembre 2025 sont dans `backtest-data/` (fichiers `SMC_ICT_BEST_backtest_*` et `ALL_SYMBOLS_backtest_*`). Dans l'ordre où ils ont été écrits :

| Lancement | Du | Au | Trades | Somme des % | Par symbole (%) | Coupés |
|---|---|---|---|---|---|---|
| 20251223_223452 | 2024-01-02 | 2024-12-27 | 327 | +12,8 | EURUSD -1, EURJPY +14 |  |
| 20251223_225215 | 2024-01-02 | 2024-12-30 | 1 062 | -0,7 | EURUSD -1, EURJPY +14, XAUUSD -21, GBPJPY +0, GBPUSD +7 |  |
| 20251223_232821 | 2025-07-02 | 2025-12-03 | 460 | +34,5 | EURUSD -13, EURJPY +10, XAUUSD +45, GBPJPY +5, GBPUSD -12 |  |
| 20251224_000602 | 2025-07-02 | 2025-12-03 | 213 | +46,8 | EURUSD -1, EURJPY +4, XAUUSD +29, GBPJPY +10, GBPUSD +4 |  |
| 20251224_001918 | 2025-07-02 | 2025-12-03 | 223 | +46,9 | EURUSD -2, EURJPY +13, XAUUSD +34, GBPJPY +5, GBPUSD -4 |  |
| 20251224_173728 | 2025-07-02 | 2025-12-03 | 213 | +46,8 | EURUSD -1, EURJPY +4, XAUUSD +29, GBPJPY +10, GBPUSD +4 |  |
| 20251224_174952 | 2025-07-02 | 2025-12-03 | 319 | +57,3 | EURUSD +3, EURJPY +19, XAUUSD +29, GBPJPY +12, GBPUSD -7 |  |
| 20251224_175541 | 2025-07-02 | 2025-12-03 | 274 | +64,1 | EURUSD +3, EURJPY +19, XAUUSD +29, GBPJPY +12 | GBPUSD |
| 20251224_182030 | 2025-07-02 | 2025-12-12 | 284 | +69,0 | EURUSD +1, EURJPY +19, XAUUSD +31, GBPJPY +18 | GBPUSD |
| 20251224_184500 | 2025-07-02 | 2025-12-12 | 240 | +81,9 | EURJPY +16, XAUUSD +39, GBPJPY +27 | EURUSD, GBPUSD |
| 20251224_213834 | 2025-07-04 | 2025-12-12 | 896 | +20,2 | XAUUSD +56, GBPJPY +12, EURJPY +34, US100 -11, US500 -2, EURUSD -21, GBPUSD -29, USDJPY -21 |  |
| 20251224_215845 | 2025-07-04 | 2025-12-12 | 466 | +78,4 | XAUUSD +27, GBPJPY +17, EURJPY +21, US100 +1, US500 +13, EURUSD -0, USDJPY +0 | GBPUSD |

- Testée d'abord sur 2024 : **-0,7 %** au total sur 5 symboles (XAUUSD -21 %).
- Puis réglée et jugée sur les mêmes 5 mois de 2025 : chaque lancement change des réglages et coupe les symboles perdants (GBPUSD, puis EURUSD). La somme monte de +35 % à +82 %, puis de +20 % à +78 % sur 8 symboles. L'en-tête « +115 % sur 6 mois » sort de ce processus : un résultat lu sur les données qui ont servi à régler.
- Ces tests de décembre n'entraient pas comme le bot (ordres limite en repli) et le code de l'époque n'est pas dans git (historique à partir du 2026-03-14) : je ne peux pas reproduire le +115 %. Les points hauts et bas sont confirmés avec les 5 bougies qui suivent : calculés sur tout l'historique d'un coup, ils voient le futur. Un correctif (non daté) coupe les données à la bougie courante (`autism max/LOOKAHEAD_FIX_SUMMARY.md`) ; je ne peux pas vérifier si les backtests de décembre en ont profité. Une telle fuite ne ferait que flatter le résultat, pas l'inverse.

## Par semestre

| Semestre | Trades | Gagnants | Espérance (R) | Total (R) | EURJPY | EURUSD | GBPJPY | GBPUSD | US100 | USDJPY | XAGUSD | XAUUSD |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2020-S1 | 1 175 | 30 % | -0,19 | -221,18 | -34,62 | -20,12 | -42,54 | +15,31 | -34,72 | -10,15 | -102,15 | +7,83 |
| 2020-S2 | 1 207 | 29 % | -0,21 | -258,91 | -64,69 | +5,11 | -52,85 | -7,39 | -9,16 | -12,92 | -83,12 | -33,88 |
| 2021-S1 | 1 030 | 28 % | -0,27 | -277,47 | -8,62 | -29,74 | -34,79 | +5,31 | -7,55 | -27,34 | -105,14 | -69,60 |
| 2021-S2 | 1 091 | 29 % | -0,27 | -294,35 | -53,43 | -28,53 | +0,15 | -22,04 | -22,86 | -26,43 | -105,46 | -35,74 |
| 2022-S1 | 1 253 | 29 % | -0,19 | -240,17 | +10,57 | -8,93 | -74,71 | -18,03 | +17,84 | -29,80 | -122,01 | -15,10 |
| 2022-S2 | 1 241 | 29 % | -0,18 | -218,24 | +7,75 | -8,89 | -24,60 | -56,04 | +8,90 | -11,12 | -78,29 | -55,94 |
| 2023-S1 | 376 | 28 % | -0,29 | -108,72 | -5,36 | -0,16 | -17,25 | -17,10 | -2,54 | -8,78 | -40,93 | -16,60 |
| 2023-S2 | 925 | 30 % | -0,21 | -190,32 | -42,25 | -7,18 | -25,70 | -45,21 | -9,57 | +11,03 | -62,27 | -9,18 |
| 2024-S1 | 1 005 | 31 % | -0,19 | -193,57 | -3,96 | -46,41 | +3,58 | -0,05 | +16,97 | -30,87 | -107,52 | -25,32 |
| 2024-S2 | 1 139 | 28 % | -0,21 | -235,04 | -27,33 | -36,42 | -5,00 | -31,05 | -14,27 | -13,74 | -82,58 | -24,67 |
| 2025-S1 | 1 223 | 30 % | -0,18 | -218,04 | -26,98 | -49,82 | -24,04 | -2,34 | -3,30 | -18,39 | -86,76 | -6,42 |
| 2025-S2 | 1 315 | 28 % | -0,24 | -318,01 | -45,17 | -61,59 | -70,14 | -27,44 | +5,98 | -38,22 | -70,44 | -11,00 |
| 2026-S1 | 1 153 | 28 % | -0,17 | -190,49 | -30,52 | -34,79 | -33,49 | -18,92 | -5,40 | -13,38 | -24,13 | -29,85 |
| 2026-S2 | 831 | 30 % | -0,13 | -105,78 | -9,41 | -10,99 | -33,69 | -5,44 | -5,27 | -10,70 | -32,92 | +2,63 |

Colonnes par symbole : total en R.

## Par régime de tendance et sens

| Période | Régime | Sens | Trades | Gagnants | Espérance (R) | Total (R) |
|---|---|---|---|---|---|---|
| 2020-2023 | baissier | tous | 2 271 | 29 % | -0,224 | -508,248 |
| 2020-2023 | baissier | achat | 1 124 | 30 % | -0,190 | -214,121 |
| 2020-2023 | baissier | vente | 1 147 | 29 % | -0,256 | -294,127 |
| 2020-2023 | haussier | tous | 3 951 | 30 % | -0,199 | -786,426 |
| 2020-2023 | haussier | achat | 2 064 | 31 % | -0,169 | -348,042 |
| 2020-2023 | haussier | vente | 1 887 | 28 % | -0,232 | -438,384 |
| 2020-2023 | transition | tous | 1 151 | 28 % | -0,282 | -324,359 |
| 2020-2023 | transition | achat | 571 | 30 % | -0,231 | -132,183 |
| 2020-2023 | transition | vente | 580 | 26 % | -0,331 | -192,176 |
| 2023-2026 | baissier | tous | 1 312 | 29 % | -0,176 | -230,602 |
| 2023-2026 | baissier | achat | 633 | 31 % | -0,151 | -95,744 |
| 2023-2026 | baissier | vente | 679 | 28 % | -0,199 | -134,859 |
| 2023-2026 | haussier | tous | 4 992 | 29 % | -0,190 | -948,938 |
| 2023-2026 | haussier | achat | 2 658 | 31 % | -0,149 | -395,214 |
| 2023-2026 | haussier | vente | 2 334 | 27 % | -0,237 | -553,724 |
| 2023-2026 | transition | tous | 1 287 | 28 % | -0,211 | -271,708 |
| 2023-2026 | transition | achat | 650 | 27 % | -0,228 | -148,510 |
| 2023-2026 | transition | vente | 637 | 29 % | -0,193 | -123,198 |

## Par symbole

| Symbole | Période | Trades | Gagnants | Espérance (R) | Total (R) |
|---|---|---|---|---|---|
| EURJPY | 2020-2023 | 866 | 29 % | -0,171 | -148,413 |
| EURJPY | 2023-2026 | 837 | 28 % | -0,222 | -185,612 |
| EURUSD | 2020-2023 | 936 | 31 % | -0,098 | -91,267 |
| EURUSD | 2023-2026 | 962 | 26 % | -0,257 | -247,194 |
| GBPJPY | 2020-2023 | 942 | 27 % | -0,262 | -246,596 |
| GBPJPY | 2023-2026 | 854 | 28 % | -0,221 | -188,463 |
| GBPUSD | 2020-2023 | 890 | 28 % | -0,112 | -99,982 |
| GBPUSD | 2023-2026 | 849 | 27 % | -0,154 | -130,446 |
| US100 | 2020-2023 | 973 | 32 % | -0,051 | -50,094 |
| US100 | 2023-2026 | 1 020 | 33 % | -0,015 | -14,855 |
| USDJPY | 2020-2023 | 801 | 31 % | -0,158 | -126,537 |
| USDJPY | 2023-2026 | 999 | 31 % | -0,114 | -114,265 |
| XAGUSD | 2020-2023 | 1 099 | 28 % | -0,580 | -637,101 |
| XAGUSD | 2023-2026 | 1 072 | 28 % | -0,435 | -466,613 |
| XAUUSD | 2020-2023 | 866 | 27 % | -0,253 | -219,043 |
| XAUUSD | 2023-2026 | 998 | 31 % | -0,104 | -103,800 |

## Sorties (270 réglages par symbole, choisis sur 2020-2023, lus sur 2023-2026)

| Symbole | Base 2020-2023 | Base 2023-2026 | Stop | Objectif | Gestion | Sortie temps | Choisi 2020-2023 | Trades 2023-2026 | Choisi 2023-2026 |
|---|---|---|---|---|---|---|---|---|---|
| EURJPY | -0,207 | -0,302 | x0.75 | aucun | BE 1R | aucune | +2,743 | 192 | -0,631 |
| EURUSD | -0,112 | -0,285 | x1.5 | aucun | trailing 1R | aucune | -0,083 | 519 | -0,162 |
| GBPJPY | -0,345 | -0,307 | x0.75 | aucun | BE 1R | aucune | -0,464 | 277 | -0,793 |
| GBPUSD | -0,165 | -0,181 | x2 | aucun | BE 1R | aucune | +0,649 | 53 | -0,627 |
| US100 | -0,053 | -0,020 | x0.5 | aucun | BE 1R | aucune | +1,023 | 123 | +2,689 |
| USDJPY | -0,211 | -0,162 | x0.5 | aucun | aucune | aucune | +12,820 | 48 | +0,568 |
| XAGUSD | -0,585 | -0,417 | x1.5 | aucun | aucune | aucune | -1,101 | 22 | +0,137 |
| XAUUSD | -0,237 | -0,088 | x2 | 3 R | aucune | aucune | -0,141 | 165 | -0,157 |

Base = la sortie de la stratégie re-simulée avec les coûts du moteur de recherche (un peu plus chers que ceux du validateur). Un réglage sans objectif ni sortie au temps garde la position jusqu'au stop : peu de trades, résultat porté par la tendance (US100 en hausse depuis 2023).

## Paper trading

Quatre comptes paper depuis le 2026-11-06 : SMC_ICT, SMC_ICT_LIQUIDITY, SMC_ICT_BOOST, SMC_ICT_BEST. Les quatre prennent les mêmes trades (le paramètre `min_confidence` qui les distingue n'est jamais lu). 4 trades chacun au 2026-11-09, tous perdants, -2,3 %. Trop peu pour conclure seul, cohérent avec le backtest.

## Limites

- Entrées du bot : ouverture de la bougie suivante (le wrapper entre même une bougie en retard, voir `AUDIT_STRATEGIES.md` 2.18). Une version avec ordres limite en repli, comme en décembre 2025, n'est pas testée ici.
- SMC_ICT, SMC_ICT_LIQUIDITY et SMC_ICT_BOOST ne sont pas ré-extraites : même code, même résultat attendu.
- Régimes calculés sur les clôtures journalières HistData (SMA 50/200), pas sur un indice du dollar ou du marché.
