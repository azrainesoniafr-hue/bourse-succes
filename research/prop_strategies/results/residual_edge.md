# Residual edge test (rules fixed in PLAN.md before the run)

Out-of-sample daily R, 2013-01-02 to 2026-10-31. Alpha in R per day, one-sided HAC p-values. M1 = own symbol, M2 = + momentum factor, M3 = + US500 (US100 for US500).

| Pair | Trades | Mean R/day | Alpha M1 | Beta M1 (R per 1 %) | R² M1 | p M1 | p Holm M1 | p M2 | p M3 | Blocks > 0 | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|
| ibs US100 | 562 | +0.0118 | +0.0112 | +0.009 | 0.002 | 0.002 | 0.039 | 0.002 | 0.002 | 6/7 | RESIDUAL_EDGE |
| nr7 USDJPY | 548 | +0.0196 | +0.0194 | +0.010 | 0.000 | 0.016 | 0.270 | 0.016 | 0.015 | 6/7 | RESIDUAL_FRAGILE |
| williams_vb USDJPY | 2351 | +0.0224 | +0.0213 | +0.072 | 0.001 | 0.114 | 1.000 | 0.114 | 0.097 | 5/7 | RESIDUAL_FRAGILE |
| donchian GBPJPY | 723 | +0.0173 | +0.0178 | -0.028 | 0.000 | 0.134 | 1.000 | 0.125 | 0.144 | 6/7 | RESIDUAL_FRAGILE |
| ttm_squeeze XAUUSD | 665 | +0.0124 | +0.0128 | -0.013 | 0.000 | 0.138 | 1.000 | 0.137 | 0.132 | 6/7 | RESIDUAL_FRAGILE |
| ema_cross_adx USDJPY | 1116 | +0.0058 | +0.0063 | -0.031 | 0.000 | 0.366 | 1.000 | 0.366 | 0.359 | 5/7 | RESIDUAL_FRAGILE |
| nr7 EURUSD | 512 | +0.0020 | +0.0020 | +0.011 | 0.000 | 0.376 | 1.000 | 0.383 | 0.367 | 4/7 | RESIDUAL_FRAGILE |
| ttm_squeeze USDJPY | 1225 | +0.0025 | +0.0027 | -0.011 | 0.000 | 0.435 | 1.000 | 0.435 | 0.454 | 3/7 | RESIDUAL_FRAGILE |
| supertrend GBPJPY | 929 | -0.0008 | -0.0011 | +0.018 | 0.000 | 0.540 | 1.000 | 0.512 | 0.562 | 4/7 | RESIDUAL_FRAGILE |
| supertrend USDJPY | 1162 | -0.0020 | -0.0018 | -0.016 | 0.000 | 0.560 | 1.000 | 0.559 | 0.593 | 4/7 | RESIDUAL_FRAGILE |
| donchian XAUUSD | 599 | -0.0029 | -0.0028 | -0.003 | 0.000 | 0.593 | 1.000 | 0.596 | 0.588 | 4/7 | RESIDUAL_FRAGILE |
| ibs US500 | 476 | -0.0001 | -0.0008 | +0.014 | 0.008 | 0.620 | 1.000 | 0.619 | 0.603 | 4/7 | RESIDUAL_FRAGILE |
| ibs XAUUSD | 427 | -0.0008 | -0.0012 | +0.011 | 0.005 | 0.661 | 1.000 | 0.664 | 0.720 | 3/7 | RESIDUAL_FRAGILE |
| nr7 GBPJPY | 502 | -0.0026 | -0.0025 | -0.007 | 0.000 | 0.665 | 1.000 | 0.667 | 0.671 | 2/7 | RESIDUAL_FRAGILE |
| nr7 GBPUSD | 508 | -0.0036 | -0.0036 | -0.002 | 0.000 | 0.710 | 1.000 | 0.697 | 0.685 | 3/7 | RESIDUAL_FRAGILE |
| supertrend EURUSD | 1192 | -0.0110 | -0.0109 | +0.011 | 0.000 | 0.820 | 1.000 | 0.836 | 0.810 | 2/7 | RESIDUAL_FRAGILE |
| donchian GBPUSD | 663 | -0.0123 | -0.0123 | +0.014 | 0.000 | 0.861 | 1.000 | 0.870 | 0.880 | 2/7 | RESIDUAL_FRAGILE |
| ema_cross_adx GBPJPY | 933 | -0.0247 | -0.0244 | -0.019 | 0.000 | 0.923 | 1.000 | 0.908 | 0.926 | 3/7 | RESIDUAL_FRAGILE |
