# Régimes de marché, sorties et order flow (étude du 2026-11-09)

Recherche seulement : aucun fichier de stratégie du bot modifié, rien de branché, aucun ordre. Règles, découpages et grilles écrits avant les résultats (`PLAN.md`, commit edba8a1) ; les corrections faites en route y sont datées.

## En bref

- **Régimes** : garder seulement les régimes (haussier, baissier, transition) où une stratégie gagnait avant n’améliore pas ses trades après : gain médian -0,002 R par trade, p = 0,578 contre des régimes tirés au hasard. Les écarts entre régimes vus avant sont du niveau du hasard (10 paires sur 170 sous p 0,05, 8,5 attendues).
- **SMC ICT** (demandé ensuite) : SMC_ICT_BEST perd environ 0,2 R par trade dans chacun des 14 semestres de 2020 à 2026, sur les 8 symboles, en marché baissier comme haussier. Son « +115 % » de décembre 2025 venait de réglages faits et jugés sur les mêmes 5 mois. Détail : [SMC_ICT.md](SMC_ICT.md).
- **Sorties** : optimiser stop, cible et gestion n’aide pas hors échantillon selon la règle écrite avant (42 paires mieux, 29 moins bien, gain médian +0,031 R par trade) ; paires positives après : 3 → 23.
- **Order flow** : 0 réglage retenu sur 1 589. Les indicateurs prédisent environ 1 % du mouvement suivant ; même sans spread ni glissement, la plupart des réglages perdent.
- **Correction du moteur de recherche** (commit b879ebe) : la perte maximale d'un trade stoppé comptait l'extrême de la barre au-delà du stop. Étude du 08-11 : taux des deux phases réussies inchangés ; seule williams_vb USDJPY bouge (phase 1 à 1 % de risque : 46 % → 52 %, perte max dépassée → 0 %).
- **Étendue** : l'extraction des trades du bot a été arrêtée à la demande du propriétaire une fois SMC ICT choisie : 17 stratégies du bot sur 28 ont des trades ici. Manquent TRADING_SASHA (3 symboles sur 8), TREND_BREAKOUT_D1, JUAN_SWING_FIB, PAUL_COT_FUNDAMENTAL, LONDON_BREAKOUT_XAU et les 5 lentes (BB_SQUEEZE_SCALPING, CHOON_SCALP, PEPIJN_PYRAMID, STATISTICAL_ARBITRAGE, TRIPLE_RSI_MEAN_REVERSION). MACRO_NEWS_SNIPER ne fait aucun trade dans ce simulateur ; SMC_ICT_LIQUIDITY n'est pas ré-extraite (même code que SMC_ICT_BEST).

## A. Les stratégies selon le régime de marché

Régime d'un jour : haussier si la clôture de la veille est au-dessus de la moyenne 200 jours et la 50 au-dessus de la 200, baissier dans le cas inverse, transition sinon. Chaque stratégie garde les régimes où elle gagnait avant (bot : 2020 à février 2023 ; recherche : 2012 à novembre 2020, au moins 30 trades par régime), puis on regarde après (bot : août 2023 à octobre 2026 ; recherche : novembre 2020 à octobre 2026) si les trades gardés font mieux que tous les trades.

| groupe | paires où le filtre change | mieux / moins bien après | gain médian par trade (R) | p signe | p mélange | espérance après, sans / avec filtre | écart IS > hasard (p<0,05) | verdict |
|---|---|---|---|---|---|---|---|---|
| 17 stratégies du bot, 8 symboles | 27 | 11 / 16 | -0,021 | 0,876 | 0,824 | -0,113 / -0,133 | 6 sur 72 (hasard : 3,6) | n'aide pas |
| 15 stratégies de l'étude du 08-11, 7 symboles | 40 | 22 / 18 | +0,009 | 0,318 | 0,156 | -0,011 / 0,006 | 4 sur 98 (hasard : 4,9) | n'aide pas |
| toutes | 67 | 33 / 34 | -0,002 | 0,596 | 0,578 | -0,055 / -0,038 | 10 sur 170 (hasard : 8,5) | n'aide pas |

« p signe » compte les paires comme indépendantes ; « p mélange » refait la même règle 300 fois avec les régimes tirés au hasard par mois entiers, ce qui garde la dépendance entre paires (ajouté après le premier essai, voir PLAN.md).

Paires qui perdaient dans les trois régimes avant (donc jamais tradées par la règle) : 102, total après -9835 R. Les écarter aide, mais c'est « ne pas trader ce qui perd », pas un effet de régime.

### Tes exemples : la famille SMC / ICT et VWAP

Espérance par trade en R, tous symboles réunis, coûts du validateur. n = nombre de trades. SMC_ICT_BEST en détail (historique de son réglage de décembre 2025, semestres, sens, sorties) : [SMC_ICT.md](SMC_ICT.md).

| stratégie | IS haussier | n IS haussier | IS baissier | n IS baissier | IS transition | n IS transition | OOS haussier | n OOS haussier | OOS baissier | n OOS baissier | OOS transition | n OOS transition |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| ICT_KILLZONE_JUDAS | -0,009 | 3 | – | – | – | – | +0,598 | 2 | -1,088 | 1 | – | – |
| KILLZONE_OB | -0,115 | 76 | -0,209 | 64 | +0,353 | 22 | -0,139 | 123 | -0,320 | 22 | +0,078 | 34 |
| LIQUIDITY_SWEEP | -0,224 | 4 242 | -0,131 | 2 673 | -0,174 | 1 203 | -0,157 | 6 012 | -0,139 | 1 552 | -0,288 | 1 590 |
| SILVER_BULLET | -0,481 | 67 | -0,308 | 47 | +0,081 | 17 | -0,204 | 109 | -0,539 | 19 | +0,174 | 31 |
| SMC_ICT_BEST | -0,199 | 3 951 | -0,224 | 2 271 | -0,282 | 1 151 | -0,190 | 4 992 | -0,176 | 1 312 | -0,211 | 1 287 |
| TJR_STRATEGY | -0,254 | 538 | -0,151 | 364 | -0,270 | 133 | -0,150 | 786 | -0,034 | 180 | -0,343 | 209 |
| TRADING_SASHA | -0,002 | 70 | -0,361 | 54 | +0,093 | 14 | -0,367 | 77 | +0,322 | 35 | +0,006 | 34 |
| VWAP_REVERSAL | -0,285 | 3 655 | -0,136 | 2 209 | -0,224 | 983 | -0,203 | 4 535 | -0,197 | 1 146 | -0,047 | 1 186 |

Par symbole :

| stratégie | symbole | trades avant | avant haussier | avant baissier | avant transition | après haussier | après baissier | après transition | régimes gardés | p écart avant |
|---|---|---|---|---|---|---|---|---|---|---|
| ICT_KILLZONE_JUDAS | EURJPY | 0 | – | – | – | -1,134 | – | – | aucun | – |
| ICT_KILLZONE_JUDAS | EURUSD | 0 | – | – | – | – | -1,088 | – | aucun | – |
| ICT_KILLZONE_JUDAS | GBPJPY | 1 | +2,229 | – | – | – | – | – | aucun | – |
| ICT_KILLZONE_JUDAS | USDJPY | 2 | -1,127 | – | – | +2,329 | – | – | aucun | – |
| KILLZONE_OB | EURJPY | 18 | +0,460 | +1,675 | -1,109 | +0,310 | -1,110 | +0,098 | aucun | – |
| KILLZONE_OB | EURUSD | 24 | -0,514 | -1,060 | +0,787 | +0,393 | +0,388 | +0,214 | aucun | – |
| KILLZONE_OB | GBPJPY | 23 | -0,024 | -1,097 | -0,235 | -0,228 | -0,254 | +1,194 | aucun | – |
| KILLZONE_OB | GBPUSD | 22 | +0,075 | -0,078 | -1,065 | +0,258 | -0,231 | +0,229 | aucun | – |
| KILLZONE_OB | US100 | 25 | -0,143 | -0,392 | +0,681 | -0,209 | – | -0,152 | aucun | – |
| KILLZONE_OB | USDJPY | 15 | -0,637 | +0,265 | -1,105 | +0,012 | -1,065 | -1,193 | aucun | – |
| KILLZONE_OB | XAGUSD | 17 | +0,304 | -0,756 | +1,881 | -1,106 | -0,158 | -1,134 | aucun | – |
| KILLZONE_OB | XAUUSD | 18 | -1,064 | +0,655 | +1,759 | -0,432 | – | +0,109 | aucun | – |
| LIQUIDITY_SWEEP | EURJPY | 1 027 | -0,217 | -0,027 | -0,037 | -0,088 | -0,172 | +0,184 | aucun | +0,384 |
| LIQUIDITY_SWEEP | EURUSD | 1 102 | -0,458 | -0,074 | +0,024 | -0,306 | +0,068 | -0,183 | transition | +0,038 |
| LIQUIDITY_SWEEP | GBPJPY | 1 048 | -0,261 | +0,263 | -0,199 | -0,178 | +0,009 | -0,124 | baissier | +0,128 |
| LIQUIDITY_SWEEP | GBPUSD | 1 035 | -0,049 | -0,116 | -0,188 | +0,048 | -0,336 | -0,257 | aucun | +0,820 |
| LIQUIDITY_SWEEP | US100 | 1 186 | -0,216 | -0,090 | +0,060 | -0,100 | +0,144 | -0,376 | transition | +0,545 |
| LIQUIDITY_SWEEP | USDJPY | 1 071 | -0,125 | -0,209 | +0,002 | -0,103 | -0,141 | -0,642 | transition | +0,703 |
| LIQUIDITY_SWEEP | XAGUSD | 593 | -0,341 | -0,447 | -0,342 | -0,372 | -0,508 | -0,471 | aucun | +0,798 |
| LIQUIDITY_SWEEP | XAUUSD | 1 056 | -0,213 | -0,216 | -0,551 | -0,214 | -0,151 | -0,373 | aucun | +0,109 |
| SILVER_BULLET | EURJPY | 21 | -0,672 | +1,152 | +0,528 | +0,030 | +1,246 | +3,851 | aucun | – |
| SILVER_BULLET | EURUSD | 19 | -0,270 | -0,625 | -0,451 | -0,493 | -1,468 | -0,166 | aucun | – |
| SILVER_BULLET | GBPJPY | 12 | -0,404 | – | +2,174 | -0,702 | +0,490 | -0,072 | aucun | – |
| SILVER_BULLET | GBPUSD | 22 | -0,656 | -0,200 | +1,336 | +0,448 | -1,124 | -1,096 | aucun | – |
| SILVER_BULLET | US100 | 16 | -0,752 | -1,043 | -1,030 | -0,627 | – | +0,670 | aucun | – |
| SILVER_BULLET | USDJPY | 12 | +0,504 | +1,417 | +3,625 | +0,171 | -1,123 | +0,617 | aucun | – |
| SILVER_BULLET | XAGUSD | 11 | -1,136 | -0,804 | -1,138 | -0,097 | -1,092 | -1,133 | aucun | – |
| SILVER_BULLET | XAUUSD | 18 | -0,665 | -0,709 | -1,120 | -0,387 | -1,047 | +0,451 | aucun | – |
| SMC_ICT_BEST | EURJPY | 866 | -0,139 | -0,095 | -0,321 | -0,244 | -0,189 | -0,098 | aucun | +0,421 |
| SMC_ICT_BEST | EURUSD | 936 | -0,075 | -0,128 | -0,061 | -0,308 | -0,230 | -0,212 | aucun | +0,906 |
| SMC_ICT_BEST | GBPJPY | 942 | -0,265 | -0,121 | -0,369 | -0,266 | -0,140 | -0,122 | aucun | +0,466 |
| SMC_ICT_BEST | GBPUSD | 890 | +0,002 | -0,197 | -0,154 | -0,060 | -0,085 | -0,290 | haussier | +0,222 |
| SMC_ICT_BEST | US100 | 973 | -0,112 | +0,087 | -0,124 | -0,025 | +0,534 | +0,063 | baissier | +0,106 |
| SMC_ICT_BEST | USDJPY | 801 | -0,167 | -0,194 | -0,005 | -0,095 | -0,176 | -0,085 | aucun | +0,680 |
| SMC_ICT_BEST | XAGUSD | 1 099 | -0,580 | -0,552 | -0,636 | -0,408 | -0,372 | -0,656 | aucun | +0,736 |
| SMC_ICT_BEST | XAUUSD | 866 | -0,140 | -0,423 | -0,256 | -0,160 | +0,048 | +0,121 | aucun | +0,073 |
| TJR_STRATEGY | EURJPY | 139 | -0,193 | -0,562 | -0,442 | -0,016 | -0,080 | -0,830 | aucun | +0,664 |
| TJR_STRATEGY | EURUSD | 157 | -0,431 | -0,052 | -0,273 | +0,081 | -0,199 | -0,118 | aucun | +0,524 |
| TJR_STRATEGY | GBPJPY | 141 | -0,224 | -0,169 | -0,396 | -0,124 | +0,000 | -0,060 | aucun | +0,896 |
| TJR_STRATEGY | GBPUSD | 160 | -0,150 | -0,030 | -0,540 | -0,341 | +0,416 | -0,152 | aucun | +0,669 |
| TJR_STRATEGY | US100 | 128 | -0,133 | -0,128 | -0,044 | -0,200 | -0,010 | -0,728 | aucun | +0,987 |
| TJR_STRATEGY | USDJPY | 111 | -0,399 | -0,306 | -0,532 | -0,113 | +0,189 | -0,699 | aucun | +0,906 |
| TJR_STRATEGY | XAGUSD | 106 | -0,567 | -0,096 | +0,172 | -0,368 | -0,776 | -0,769 | aucun | +0,091 |
| TJR_STRATEGY | XAUUSD | 93 | -0,126 | -0,434 | +0,207 | -0,061 | +0,304 | -0,380 | aucun | – |
| TRADING_SASHA | EURUSD | 57 | -0,043 | -0,618 | -0,072 | -0,627 | -0,053 | +0,184 | aucun | – |
| TRADING_SASHA | GBPUSD | 27 | -0,017 | -0,028 | -1,066 | -0,264 | +0,020 | -0,793 | aucun | – |
| TRADING_SASHA | USDJPY | 54 | +0,030 | -0,229 | +1,358 | -0,169 | +0,703 | +0,595 | haussier | – |
| VWAP_REVERSAL | EURJPY | 950 | -0,502 | -0,542 | -0,376 | -0,425 | -0,398 | -0,051 | aucun | +0,623 |
| VWAP_REVERSAL | EURUSD | 943 | -0,171 | -0,118 | +0,069 | -0,153 | -0,004 | -0,128 | transition | +0,542 |
| VWAP_REVERSAL | GBPJPY | 767 | -0,234 | -0,315 | -0,260 | -0,153 | +0,112 | -0,024 | aucun | +0,875 |
| VWAP_REVERSAL | GBPUSD | 988 | -0,359 | -0,011 | -0,174 | -0,069 | -0,352 | +0,107 | aucun | +0,023 |
| VWAP_REVERSAL | US100 | 944 | +0,007 | +0,012 | -0,131 | -0,060 | -0,369 | +0,143 | haussier+baissier | +0,788 |
| VWAP_REVERSAL | USDJPY | 788 | -0,235 | -0,231 | -0,616 | -0,271 | -0,244 | -0,091 | aucun | +0,113 |
| VWAP_REVERSAL | XAGUSD | 538 | -0,384 | -0,237 | -0,348 | -0,231 | -0,348 | -0,298 | aucun | +0,581 |
| VWAP_REVERSAL | XAUUSD | 929 | -0,386 | -0,148 | -0,069 | -0,258 | -0,247 | -0,390 | aucun | +0,022 |

### Année par année (stratégies du bot, tous symboles réunis)

Espérance par trade en R. 2023 ne compte que janvier-février et août-décembre (période exclue par le validateur).

| stratégie | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|
| ASIAN_RANGE | +0,082 | -0,084 | -0,008 | -0,035 | -0,065 | +0,030 | -0,023 |
| EMA_PULLBACK | -0,049 | -0,078 | +0,106 | -0,122 | +0,247 | +0,393 | -0,385 |
| ICT_KILLZONE_JUDAS | -1,126 | +0,550 | – | – | -1,111 | – | +2,329 |
| KILLZONE_OB | -0,118 | -0,128 | +0,051 | +0,125 | -0,011 | -0,197 | -0,448 |
| LIQUIDITY_SWEEP | -0,055 | -0,324 | -0,162 | -0,191 | -0,141 | -0,171 | -0,220 |
| MOMENTUM_CROSS_ASSET | +0,099 | +0,150 | -0,275 | -0,012 | +0,080 | +0,782 | -0,298 |
| MOVING_AVERAGE | -0,133 | -0,176 | -0,158 | -0,177 | -0,199 | -0,119 | -0,099 |
| ORB_LONDON_OPEN | -0,165 | -0,218 | -0,085 | -0,248 | -0,061 | -0,088 | -0,037 |
| QNN_REGIME | -0,068 | -0,265 | -0,042 | -0,416 | +0,105 | -0,302 | -0,566 |
| RSI_STRATEGY | -0,167 | -0,297 | -0,184 | -0,118 | -0,006 | -0,188 | -0,106 |
| SILVER_BULLET | -0,150 | -0,328 | -0,585 | +0,144 | -0,009 | -0,275 | -0,494 |
| SMC_ICT_BEST | -0,202 | -0,270 | -0,184 | -0,230 | -0,200 | -0,211 | -0,149 |
| TJR_STRATEGY | -0,359 | -0,214 | -0,118 | -0,257 | -0,162 | -0,105 | -0,151 |
| TRADING_SASHA | -0,182 | -0,070 | -0,112 | -0,505 | -0,472 | +0,258 | +0,166 |
| TREND_RSI_PULLBACK | -0,162 | -0,199 | -0,134 | -0,234 | -0,095 | -0,169 | -0,168 |
| VOLUME_PROFILE | -0,147 | -0,160 | -0,107 | -0,058 | -0,181 | -0,157 | -0,090 |
| VWAP_REVERSAL | -0,278 | -0,226 | -0,155 | -0,247 | -0,116 | -0,210 | -0,194 |

![régimes](charts/regime_heatmap.png)

## B. Stop, cible, breakeven, trailing, sortie au temps

Entrées réelles de chaque stratégie du bot, sorties rejouées avec 270 réglages : stop ×0,5 à ×2, cible 1 à 3 R, la sienne ou aucune, breakeven ou trailing à 1 R, sortie après 4 h ou 24 h. Réglage choisi sur 2020-février 2023 (zone stable, pas le meilleur point), lu sur août 2023-octobre 2026. Coûts du moteur de recherche (spread FTMO heure par heure).

- Paires : 72. Le réglage choisi fait mieux après sur 42, moins bien sur 29 (p signe 0,077). Gain médian +0,031 R par trade.
- Paires positives après : 3 avec les sorties d'origine, 23 avec les sorties optimisées. Total après : -7651 R contre -2348 R.
- Verdict selon la règle écrite avant : l’optimisation des sorties n’aide pas.
- Dont 38 paires où le réglage choisi n'a ni cible ni sortie au temps : il garde la position jusqu'au stop, souvent des mois, et gagne surtout la dérive du marché (hausse des indices et de l'or en 2023-2026). Sans elles : 25 mieux, 8 moins bien, gain médian +0,049 R, p signe 0,002, paires positives après 9 (calcul ajouté après l'essai, description seulement). Une partie du gain des stops plus larges est mécanique : spread et commission sont fixes en prix, donc pèsent deux fois moins en R avec un stop deux fois plus large. Cela réduit la perte, sans créer d'avantage.

### Effet d'un seul changement par rapport aux sorties d'origine

Médiane sur toutes les paires de la différence d'espérance par trade (R), avant et après, et part des paires améliorées après.

| changement | avant | après | paires améliorées après |
|---|---|---|---|
| stop x0.5 | -0,167 | -0,133 | 9 % |
| stop x0.75 | -0,053 | -0,038 | 24 % |
| stop x1.5 | +0,038 | +0,036 | 76 % |
| stop x2 | +0,063 | +0,055 | 81 % |
| target 1R | +0,006 | +0,002 | 52 % |
| target 1.5R | +0,002 | -0,000 | 48 % |
| target 2R | -0,007 | -0,005 | 47 % |
| target 3R | +0,005 | +0,005 | 56 % |
| no target | +0,055 | -0,250 | 47 % |
| break-even 1R | -0,004 | +0,001 | 51 % |
| trailing 1R | -0,005 | +0,003 | 51 % |
| time 16 bars | +0,006 | -0,003 | 47 % |
| time 96 bars | +0,001 | +0,000 | 47 % |

### Par stratégie (espérance après, tous symboles réunis)

Réglage : stop × / cible (−1 = la sienne, nan = aucune) / gestion (0 aucune, 1 breakeven, 2 trailing) / barres avant sortie (0 = sans).

| stratégie | paires | origine après | optimisé après | réglage le plus choisi |
|---|---|---|---|---|
| ASIAN_RANGE | 8 | +0,001 | -0,017 | 0.5 / nan / 0.0 / 96.0 |
| EMA_PULLBACK | 1 | +0,027 | -0,111 | 0.75 / nan / 2.0 / 0.0 |
| LIQUIDITY_SWEEP | 8 | -0,183 | -0,177 | 0.5 / nan / 0.0 / 0.0 |
| MOVING_AVERAGE | 8 | -0,139 | +0,027 | 2.0 / 3.0 / 0.0 / 0.0 |
| ORB_LONDON_OPEN | 4 | -0,083 | -0,039 | 1.0 / 2.0 / 0.0 / 96.0 |
| RSI_STRATEGY | 8 | -0,102 | -0,235 | 1.0 / nan / 0.0 / 0.0 |
| SMC_ICT_BEST | 8 | -0,218 | -0,088 | 0.75 / nan / 1.0 / 0.0 |
| TJR_STRATEGY | 8 | -0,183 | -0,001 | 0.5 / nan / 0.0 / 0.0 |
| TRADING_SASHA | 2 | -0,058 | -0,409 | 0.5 / nan / 0.0 / 16.0 |
| TREND_RSI_PULLBACK | 8 | -0,158 | -0,209 | 0.75 / nan / 1.0 / 0.0 |
| VOLUME_PROFILE | 8 | -0,132 | -0,100 | 0.5 / nan / 0.0 / 0.0 |
| VWAP_REVERSAL | 8 | -0,166 | -0,179 | 0.5 / nan / 0.0 / 0.0 |

## C. La stratégie order flow

### Ce que les données permettent

Le forex au comptant et les CFD n'ont pas de bande centrale : ni volume échangé, ni côté agresseur, ni carnet. Avec 2,1 milliards de cotations HistData (bid/ask, janvier 2020 à février 2026, 9 symboles), on mesure par minute le nombre de cotations (volume tick), les hausses et baisses du mid (règle du tick) et le déséquilibre de Cont, Kukanov et Stoikov (2014) avec des tailles toutes égales à 1. C'est un **proxy d'order flow**, pas un footprint.

Contrôles : les M1 HistData sont exactement ces ticks agrégés (100 % identiques, aucun décalage d'horloge). Le nombre de cotations par barre M15 suit le tick_volume de ton terminal FTMO (oct. 2025-fév. 2026) :

| symbole | barres | corrélation brute | corrélation à heure égale |
|---|---|---|---|
| EURUSD | +10174,000 | +0,911 | +0,760 |
| GBPUSD | +10173,000 | +0,876 | +0,694 |
| XAUUSD | +9672,000 | +0,894 | +0,789 |
| US100 | +9325,000 | +0,983 | +0,955 |

Le fichier « ticks MT5 » de backtest-data est du HistData converti : la direction du flux n'a pas pu être comparée à celle du broker.

### Pouvoir prédictif (avant 2023, description seulement)

Corrélation de rang entre l'indicateur à la clôture d'une barre M15 et le mouvement de la barre suivante, une fois retiré le mouvement de la barre elle-même. 0,01 = 1 %.

| indicateur | EURUSD | GBPJPY | GBPUSD | US100 | US500 | USDJPY | XAUUSD |
|---|---|---|---|---|---|---|---|
| cvd_ofi_norm | -0,0024 | -0,0005 | -0,0009 | -0,0033 | -0,0071 | +0,0100 | +0,0052 |
| eff | +0,0018 | +0,0029 | +0,0001 | -0,0055 | -0,0035 | -0,0001 | +0,0020 |
| log_rvol | -0,0021 | -0,0063 | -0,0037 | -0,0022 | -0,0037 | -0,0068 | +0,0077 |
| ofi_ratio | +0,0109 | +0,0002 | +0,0125 | -0,0035 | -0,0050 | +0,0123 | +0,0030 |
| tick_ratio | +0,0081 | +0,0027 | +0,0150 | +0,0068 | -0,0026 | +0,0136 | +0,0025 |
| vwap_dist_atr | -0,0189 | -0,0146 | -0,0142 | -0,0028 | -0,0056 | -0,0066 | -0,0116 |

### Six familles, 1 589 réglages

OF1 divergence de delta sur un extrême, OF2 absorption, OF3 cassure d'initiative, OF4 pullback VWAP + CVD de session, OF5 divergence de CVD, OF6 gradient boosting réentraîné chaque trimestre sur tous ces indicateurs. Part des réglages gagnants et espérance médiane par trade sur 2020-sept. 2024, 7 symboles :

| famille | coûts | réglages gagnants | espérance médiane (R) |
|---|---|---|---|
| OF1 | réels | 3 % | -0,351 |
| OF1 | sans spread ni glissement | 20 % | -0,090 |
| OF2 | réels | 4 % | -0,223 |
| OF2 | sans spread ni glissement | 24 % | -0,057 |
| OF3 | réels | 12 % | -0,198 |
| OF3 | sans spread ni glissement | 31 % | -0,072 |
| OF4 | réels | 0 % | -0,150 |
| OF4 | sans spread ni glissement | 18 % | -0,045 |
| OF5 | réels | 0 % | -0,186 |
| OF5 | sans spread ni glissement | 7 % | -0,038 |
| OF6 | réels | 29 % | -0,029 |
| OF6 | sans spread ni glissement | 48 % | +0,112 |

### Walk-forward (12 mois pour choisir, 3 pour trader) puis test final (oct. 2024-fév. 2026, lu une fois)

| famille | symbole | trades WF | espérance WF | PF WF | Deflated Sharpe | trades test | espérance test |
|---|---|---|---|---|---|---|---|
| OF4 | EURUSD | 245 | +0,052 | +1,106 | +0,000 | 197 | -0,086 |
| OF4 | USDJPY | 110 | +0,036 | +1,078 | +0,000 | 212 | -0,020 |
| OF3 | XAUUSD | 43 | -0,022 | +0,964 | +0,000 | 9 | +0,171 |
| OF3 | US500 | 107 | -0,034 | +0,950 | +0,000 | 48 | +0,032 |
| OF1 | US100 | 132 | -0,105 | +0,839 | +0,000 | 17 | +0,038 |
| OF4 | XAUUSD | 66 | -0,117 | +0,812 | +0,000 | 196 | +0,083 |
| OF6 | EURUSD | 8 | -0,151 | +0,777 | +0,000 | 0 | – |
| OF4 | GBPUSD | 164 | -0,158 | +0,730 | +0,000 | 157 | -0,151 |
| OF4 | GBPJPY | 92 | -0,190 | +0,694 | +0,000 | 144 | -0,168 |
| OF2 | US100 | 99 | -0,248 | +0,627 | +0,000 | 60 | -0,116 |
| OF2 | GBPUSD | 62 | -0,276 | +0,576 | +0,000 | 45 | -0,283 |
| OF3 | GBPUSD | 53 | -0,322 | +0,576 | +0,000 | 11 | -0,308 |
| OF4 | US100 | 77 | -0,338 | +0,505 | +0,000 | 184 | -0,176 |
| OF2 | US500 | 98 | -0,346 | +0,497 | +0,000 | 63 | +0,092 |
| OF3 | USDJPY | 10 | -0,385 | +0,439 | +0,000 | 10 | +0,125 |
| OF1 | XAUUSD | 30 | -0,389 | +0,546 | +0,000 | 53 | -0,094 |
| OF4 | US500 | 71 | -0,419 | +0,403 | +0,000 | 188 | -0,184 |
| OF1 | USDJPY | 14 | -0,437 | +0,507 | +0,000 | 10 | -0,705 |
| OF2 | GBPJPY | 31 | -0,628 | +0,312 | +0,000 | 71 | -0,442 |
| OF1 | GBPUSD | 15 | -0,639 | +0,283 | +0,000 | 21 | -0,741 |
| OF3 | EURUSD | 20 | -0,664 | +0,238 | +0,000 | 9 | +0,422 |
| OF3 | GBPJPY | 3 | -1,041 | +0,000 | +0,000 | 2 | -1,058 |
| OF2 | EURUSD | 4 | -1,065 | +0,000 | +0,000 | 32 | -0,089 |

Paires sans aucune ligne : jamais un trimestre où le meilleur réglage était positif sur les 12 mois d'avant. Retenues selon la règle écrite avant : 0 sur 42.

OF6 (modèle appris), prédictions toutes hors échantillon, 7 symboles réunis, 2021-sept. 2024 :

| seuil | trades | espérance (R) |
|---|---|---|
| +0,550 | +1389,000 | -0,171 |
| +0,600 | +326,000 | -0,089 |
| +0,650 | +50,000 | -0,216 |

### Robustesse et challenge des deux paires positives en walk-forward

| paire | contrôle | période | trades | espérance ou part |
|---|---|---|---|---|
| OF4 EURUSD | spread x1.5, slippage x2 | 2020-2024 | +584,000 | -0,047 |
| OF4 EURUSD | spread x1.5, slippage x2 | TEST | +198,000 | -0,106 |
| OF4 EURUSD | entry 1 bar late | 2020-2024 | +580,000 | -0,094 |
| OF4 EURUSD | entry 1 bar late | TEST | +205,000 | -0,100 |
| OF4 EURUSD | no spread or slippage (commission kept) | 2020-2024 | +581,000 | +0,045 |
| OF4 EURUSD | no spread or slippage (commission kept) | TEST | +196,000 | -0,042 |
| OF4 EURUSD | 5 neighbours, share positive | 2020-2024 | – | +0,000 |
| OF4 EURUSD | 5 neighbours, share positive | TEST | – | +0,000 |
| OF4 EURUSD | same setting on GBPUSD | 2020-2024 | +540,000 | -0,087 |
| OF4 EURUSD | same setting on GBPUSD | TEST | +152,000 | -0,125 |
| OF4 USDJPY | spread x1.5, slippage x2 | 2020-2024 | +606,000 | -0,134 |
| OF4 USDJPY | spread x1.5, slippage x2 | TEST | +212,000 | -0,043 |
| OF4 USDJPY | entry 1 bar late | 2020-2024 | +617,000 | -0,164 |
| OF4 USDJPY | entry 1 bar late | TEST | +212,000 | -0,075 |
| OF4 USDJPY | no spread or slippage (commission kept) | 2020-2024 | +606,000 | -0,058 |
| OF4 USDJPY | no spread or slippage (commission kept) | TEST | +212,000 | +0,011 |
| OF4 USDJPY | 5 neighbours, share positive | 2020-2024 | – | +0,000 |
| OF4 USDJPY | 5 neighbours, share positive | TEST | – | +0,000 |
| OF4 USDJPY | same setting on GBPJPY | 2020-2024 | +695,000 | -0,159 |
| OF4 USDJPY | same setting on GBPJPY | TEST | +200,000 | -0,201 |

| paire | risque % | réussite | coupe-circuit -8 % | pas fini | trades hors éch. | espérance |
|---|---|---|---|---|---|---|
| OF4 EURUSD | +0,500 | +0,000 | +0,516 | +0,484 | 442 | -0,010 |
| OF4 EURUSD | +0,750 | +0,000 | +0,908 | +0,092 | 442 | -0,010 |
| OF4 EURUSD | +1,000 | +0,004 | +0,980 | +0,016 | 442 | -0,010 |
| OF4 USDJPY | +0,500 | +0,000 | +0,170 | +0,830 | 322 | -0,001 |
| OF4 USDJPY | +0,750 | +0,000 | +0,764 | +0,236 | 322 | -0,001 |
| OF4 USDJPY | +1,000 | +0,000 | +0,918 | +0,082 | 322 | -0,001 |

## Limites

- Données HistData (bid, une seule source) ; spreads FTMO mesurés sur 2025-2026 appliqués à toutes les années.
- Régime défini par une seule règle (moyennes 50/200 jours), choisie avant ; d'autres définitions n'ont pas été essayées exprès (chaque essai de plus serait un test de plus).
- Sorties : les entrées restent celles produites avec les sorties d'origine. Une sortie plus courte ne crée pas de trade de plus, ce qui la désavantage un peu. Pas de délai de 16 barres après une sortie, contrairement au validateur.
- Order flow : proxy à partir des cotations, pas de vrai volume. Seul un flux de futures (CME, avec côté agresseur) donnerait un order flow réel ; il est payant et n'a pas été testé.
- Les stratégies du bot ont été rejouées par leur propre simulateur (`StrategyValidator._simulate`), coûts fixes du bot ; la partie B utilise le moteur de recherche (coûts horaires), d'où des chiffres de base différents.

## Fichiers

`research/regime_orderflow/` : `PLAN.md`, scripts (`extract_bot.py`, `ticks.py`, `regimes.py`, `exits.py`, `exits_run.py`, `orderflow.py`, `of_*.py`), `results/` (CSV, JSON, graphiques). Données dans `data/` (ignoré par git).