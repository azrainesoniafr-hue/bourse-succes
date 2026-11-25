# Chalom : stratégies des salons, testées avec leur méthode (25/11/2026)

Règles écrites avant tout calcul (`PLAN.md`, commit 89949c0). Aucun fichier de stratégie existante modifié. Rien de branché, rien de poussé.

## Verdict court

Sur 10 règles venues des messages Discord, **2 passent l'étape 1** (R2 et R3 : acheter le creux sur US100 et US500, en journalier). À l'ouverture unique de la période finale, **R2 et R3 sont positives et significatives à 5 %, mais ne sont pas validées** : leur Deflated Sharpe est de 1e-7 (0,95 exigé, 5 560 essais), l'effet est petit, concentré sur 2024, et pour le Nasdaq il ne dépasse pas la simple tendance.

## Étape 1 : construction + validation (2012 à novembre 2023)

| Règle | Trades | Espérance | p (dates groupées) | IS / VAL | Résultat |
|---|---|---|---|---|---|
| R1 Nuit Nasdaq (EMA10 > SMA30) | 2 218 | −0,004 R | 0,84 | −0,001 / −0,015 | échoue |
| **R2 Acheter le creux (2 signaux sur 4, SMA200)** | 423 | **+0,070 R** | 0,0024 | +0,069 / +0,073 | **passe** |
| **R3 même chose, filtre Kaufman** | 206 | **+0,104 R** | 0,0019 | +0,126 / +0,047 | **passe** |
| R4 Cassure AMT-ORB (M1, US100, US500, or) | 5 502 | −0,113 R | 1,0 | −0,124 / −0,078 | échoue |
| R5 EMA 15 / SMA 30 (H1) | 20 751 | −0,125 R | 1,0 | −0,121 / −0,135 | échoue |
| R6 Pullback or (EMA + ADX, M15) | 2 737 | −0,103 R | 1,0 | −0,105 / −0,097 | échoue |
| R7 Expansion Nasdaq 10 h | 517 | +0,039 R | 0,19 | +0,028 / +0,073 | échoue (p, hasard 0,35) |
| R8 Trois bougies (H4) | 5 551 | −0,005 R | 0,63 | −0,015 / +0,023 | échoue |
| R9 Jour suivant (D1) | 27 601 | −0,026 R | 0,99 | −0,027 / −0,023 | échoue |
| R10 Rotation momentum (hebdo) | 207 | +0,168 R | 0,09 | +0,009 / +0,758 | échoue (sans les 5 meilleurs : −0,037 R) |

Conditions écrites à l'avance : 100 trades, p < 0,05 / 11 avec trades groupés par date, positif en IS et en VAL, positif avec coûts × 2, avec une bougie de retard, 75 % des réglages voisins positifs, placebo à dates décalées p < 0,05, 60 % des années positives, positif sans les 5 meilleurs. R2 et R3 les remplissent toutes ; les autres échouent.

## Étape 2 : période finale (12/11/2023 → 31/10/2026), ouverte une fois

| | R2 acheter le creux | R3 avec Kaufman |
|---|---|---|
| Trades | 120 | 67 |
| Espérance | +0,074 R | +0,105 R |
| p | 0,020 | 0,029 |
| Facteur de profit | 1,72 | 1,97 |
| Par an, pooled | +3,0 R | +2,4 R |
| Deflated Sharpe (5 560 essais) | 1e-7 | 7e-8 |
| US30 sur bougies FTMO (réplication) | +0,038 R, 77 trades (p 0,21) | 41 trades, non applicable |
| Mêmes symboles sur bougies FTMO | +0,066 R | +0,099 R |
| Depuis la publication (08/2025) | +0,043 R, 57 trades | +0,120 R, 35 trades |
| Verdict | **candidate, pas validée** | **candidate (réplication non applicable)** |

## Attaque des résultats

1. **Le Nasdaq n'a pas mieux que le hasard** en période finale : placebo à dates décalées, US100 p = 0,41 (R2) et 0,15 (R3) ; US500 p = 0,036 et 0,032. La part US100 de l'effet est de la tendance.
2. **Échantillon effectif** : US100 et US500 sont corrélés (0,95) et souvent en trade le même jour. Avec un seul trade par jour : +0,051 R, p = 0,098 (R2) et +0,057 R, p = 0,146 (R3). Donc le seuil de 5 % n'est plus tenu.
3. **Concentration** : 2024 = +0,135 R sur 47 trades (R2) ; 2025 et 2026 ≈ +0,01 et +0,03 R. 2022 est négatif (−0,32 R) : elles perdent en marché baissier.
4. **Sans les 10 meilleurs trades** : +0,032 R et +0,026 R (toujours positif, mais mince).
5. **Deflated Sharpe** : avec 11 essais (ceux de cette étude seule) 0,13 ; avec 2 essais 0,83. Il faut donc 1 ou 2 essais au total pour qu'il passe, or nous en avons fait plus de 5 000.
6. **Dans l'esprit du bot** : sous la règle des positions du bot (une position à la fois sur des indices corrélés), le panier gelé donne **+1,0 R sur 72 trades** en 3 ans, pas +8,9 R. **Correction du 25/11/2026 : ce +1,0 R dépend de l'ordre du fichier (US100 servi avant US500 le même jour). US500 d'abord : +3,0 R ; tirage au sort : +2,0 R en moyenne (0,85 à 3,44), voir `../juan_audit/REPORT.md`. Reste trop petit.** Aucun challenge FTMO n'aurait été réussi à 0,5 % ou 1 % de risque (0 % des départs, 100 % « non terminés » : trop peu de trades).
7. **Le risque FTMO** : stop à 3 ATR (4,9 % du prix sur US100, 3,3 % sur US500), soit une position de 20 à 30 % du compte à 1 % de risque, environ 40 trades par an au total : on ne peut pas atteindre +10 % en un challenge avec cet effet.

## Test S : stop sur clôture de bougie (15 règles existantes, lues, jamais modifiées)

Mesure prévue : +0,016 R en IS et +0,017 R en VAL. **Fausse** : j'ai mesuré dans l'unité du stop « dur » (2× plus large), ce qui divise la taille par deux. Dans l'unité du stop d'origine : −0,004 R (p 0,14) en IS et −0,004 R (p 0,20) en VAL ; 33 % et 43 % des paires font mieux. Conclusion : **pas de preuve que le stop sur clôture aide**. L'annonce d'un membre (« bien meilleur dans 99,9 % des cas ») n'est pas confirmée chez nous.

## Ce qu'on a vérifié avant de lire

`test_chalom.py` : anticipation de l'avenir sur les 10 règles, simulateur géré = moteur sur 137 trades sans gestion, stop sur clôture et partiel sur cas à la main, placebo sensé. Règles gelées et seuils écrits avant les calculs, période finale ouverte une fois (`results/TEST_OPENED.json`).

## Limites

- Règles décrites par des membres sans preuve ; mes choix d'interprétation sont dans `PLAN.md`.
- HistData a des trous en 2023 ; une position par symbole ; pas de slippage intrabar au-delà du modèle ; coûts en points mis à l'échelle du prix (référence 2025-10 à 2026-10).
- L'effet des R2 et R3 est petit (≈ 3 % par an à 1 % de risque, pooled) ; il ne paie pas un challenge FTMO.
