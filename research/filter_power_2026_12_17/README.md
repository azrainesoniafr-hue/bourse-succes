# Are the validator's filters too strict? (owner, 2026-12-17)

Synthetic trades with a known net edge (mean R a trade after a 0.05 R cost, 2:1 payoff, sd ~1.4 R), placed at
random on EURUSD's FTMO bars 2020-2026, judged by the unchanged validator (N 58 732). 20 draws a cell. The 3
price-replay controls (random entries, exits +-20 %, shuffled prices) are set to "passed": synthetic trades have no
price path. Nothing stored. Run in the isolated backend image with backend/ at /app and this folder at /p:
`python /p/power.py 0.05,0.1,0.15,0.2,0.3,0.5 50,100,250,500,1000 20` and `python /p/risk.py`.

Approved (grid.txt):

| Net R a trade | 50 a year | 100 | 250 | 500 | 1 000 |
|---|---|---|---|---|---|
| +0.05 to +0.2 | 0 | 0 | 0 | 0 | 0 |
| +0.3 | 0 | 4/20 | 3/20 | 7/20 | 5/20 |
| +0.5 | 13/20 | 20/20 | 20/20 | | |

What rejects a real edge:
- DSR at N 58 732: t >= 5.92 (N 1 000: 4.90; N 100: 4.18; N 10: 3.22).
- FTMO loss from start p99 < 8 % and breach < 5 %, at live's risk (1 %, 0.5 % below the start): they reject every
  edge up to +0.2 R whatever the trade count, and most at +0.3 R. The same trades pass at lower risk (risk.txt):

| Net R | 1 % | 0.5 % | 0.25 % |
|---|---|---|---|
| +0.1 | 0/60 | 2/60 | 51/60 |
| +0.15 | 0/60 | 19/60 | 58/60 |
| +0.2 | 0/60 | 54/60 | 60/60 |
| +0.3 | 16/60 | 60/60 | 60/60 |

  (each 60 = 100, 250 and 1 000 trades a year, 20 draws each)
- By construction (read in _trade_controls): random entries move each trade by whole weeks and keep its hour and
  direction, so a rule whose edge is only time + direction (calendar, session) meets its own trades again and cannot
  reach p < 0.05.

Stored pairs (357 with trades): IS Sharpe >= 0.5 passes 5, IS p < 0.05 passes 5; the closest, EMA_PULLBACK
XAUUSD (80 trades, +0.39 R, sd 1.69, t 2.06) fails DSR (0.0287) and loss p99 (8.12 %). Its t is below the DSR bar
even at N 2 (2.16): the current strategies fail on their edge, not on the filters' strictness.
