#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Monte Carlo Simulation — Walk-Forward EURUSD Dec 2025
=====================================================
Resampling with replacement des trades du backtest pour :
  • Distribution de P&L sur N itérations
  • Percentiles 5%, 50%, 95% du capital final
  • Max Drawdown simulation
  • Sharpe-like ratio estimé
  • Probabilité de ruine (capital < 0)
"""
import sys, json, random
from pathlib import Path
from datetime import datetime

# ── UTF-8 ────────────────────────────────────────────────────────────────────
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ── Paths ────────────────────────────────────────────────────────────────────
ROOT   = Path(__file__).parent
DATA   = ROOT / "backtest-data"
OUTDIR = DATA / "monte_carlo"
OUTDIR.mkdir(exist_ok=True)

# ── Config ───────────────────────────────────────────────────────────────────
JSON_FILE   = DATA / "walkforward_eurusd_dec2025_20260511_000742.json"
N_ITERS     = 10_000
INIT_CAP    = 100_000.0
RISK_PCT    = 0.01          # 1% par trade (pour drawdown simulé)
SEED        = 42

random.seed(SEED)


# ─────────────────────────────────────────────────────────────────────────────
# 1. Chargement des trades
# ─────────────────────────────────────────────────────────────────────────────
print(f"\n📂 Chargement: {JSON_FILE.name}")
with open(JSON_FILE, encoding="utf-8") as f:
    bt = json.load(f)

trades = bt["trades"]
n_real = len(trades)
print(f"   {n_real} trades chargés")
print(f"   Win rate réel  : {bt['win_rate_pct']:.1f}%")
print(f"   Return réel   : {bt['total_return_pct']:+.1f}%")
print(f"   PF réel       : {bt['profit_factor']:.2f}")
print(f"   Max DD réel   : {bt['max_drawdown_pct']:.2f}%")

pnl_list = [float(t["pnl_dollars"]) for t in trades]
wins     = [p for p in pnl_list if p > 0]
losses   = [abs(p) for p in pnl_list if p <= 0]
avg_win  = sum(wins) / len(wins) if wins else 0
avg_loss = sum(losses) / len(losses) if losses else 0

print(f"\n🔄 Lancement Monte Carlo — {N_ITERS:,} itérations…")

# ─────────────────────────────────────────────────────────────────────────────
# 2. Simulation
# ─────────────────────────────────────────────────────────────────────────────
final_capitals     = []
max_dds            = []
sharpe_ratios      = []
ruin_count         = 0
trade_counts       = []

for i in range(N_ITERS):
    capital   = INIT_CAP
    equity    = [INIT_CAP]
    peak      = INIT_CAP
    max_dd    = 0.0
    daily_pnl = []
    year_days = 252
    risk_free = 0.02

    # ── Resample with replacement ─────────────────────────────────────────
    sampled = [random.choice(pnl_list) for _ in range(n_real)]

    for pnl in sampled:
        # ── Position sizing : 1% du capital courant par trade ─────────────
        risk_amount = capital * RISK_PCT
        # Lot size = risque / (avg_loss en $)
        # avg_loss = perte moyenne en $ par lot
        if avg_loss > 0:
            # Chaque trade a un avg_loss qui correspond à 1 lot std du backtest
            # On ajuste la taille pour risquer exactement risk_amount
            lot_size = risk_amount / avg_loss
            lot_size = min(max(lot_size, 0.01), 10.0)
        else:
            lot_size = 1.0

        # P&L ajusté = P&L du trade × rapport de taille vs backtest
        # backtest utilisait 1 lot de référence (avg_win ≈ $1124/lot)
        # On ramène le sampled pnl à 1 lot puis on applique lot_size
        pnl_adj = pnl * (lot_size / 1.0)
        capital += pnl_adj
        equity.append(capital)

        # ── Max Drawdown ──────────────────────────────────────────────────
        if capital > peak:
            peak = capital
        dd = (capital - peak) / peak * 100
        if dd < max_dd:
            max_dd = dd

        # ── Daily grouping (approx 5 trades/jour × 21 jours ouvrés/mois) ──
        daily_pnl.append(pnl_adj)

    final_capitals.append(capital)
    max_dds.append(max_dd)
    trade_counts.append(len(sampled))

    if capital <= 0:
        ruin_count += 1

    # ── Sharpe annualisé (rf = 2%) ──────────────────────────────────────────
    if daily_pnl:
        mean_d  = sum(daily_pnl) / len(daily_pnl)
        variance = sum((x - mean_d) ** 2 for x in daily_pnl) / len(daily_pnl)
        std_d   = variance ** 0.5
        ann_ret = mean_d * year_days
        ann_std = std_d * (year_days ** 0.5)
        if ann_std > 0:
            sharpe = (ann_ret - risk_free * capital) / ann_std
        else:
            sharpe = 0.0
        sharpe_ratios.append(sharpe)


# ─────────────────────────────────────────────────────────────────────────────
# 3. Résultats agrégés
# ─────────────────────────────────────────────────────────────────────────────
final_capitals.sort()
max_dds.sort()
sharpe_ratios.sort()

p5  = final_capitals[int(N_ITERS * 0.05)]
p50 = final_capitals[int(N_ITERS * 0.50)]
p95 = final_capitals[int(N_ITERS * 0.95)]

dd_p5  = max_dds[int(N_ITERS * 0.05)]
dd_p50 = max_dds[int(N_ITERS * 0.50)]
dd_p95 = max_dds[int(N_ITERS * 0.95)]

sharpe_p5  = sharpe_ratios[int(N_ITERS * 0.05)]
sharpe_p50 = sharpe_ratios[int(N_ITERS * 0.50)]
sharpe_p95 = sharpe_ratios[int(N_ITERS * 0.95)]

ruin_prob  = ruin_count / N_ITERS * 100

mean_final  = sum(final_capitals) / N_ITERS
mean_dd     = sum(max_dds) / N_ITERS
mean_sharpe = sum(sharpe_ratios) / N_ITERS

print(f"""
══════════════════════════════════════════════════════════════
  📊 MONTE CARLO — {N_ITERS:,} ITÉRATIONS
══════════════════════════════════════════════════════════════

  STRATÉGIE    : FTMO_SMC_ICT_BEST / EURUSD / Déc 2025
  TRADES/BT    : {n_real} trades resamplés avec remplacement
  CAPITAL INIT  : ${INIT_CAP:,.0f}

══════════════════════════════════════════════════════════════
  💰 CAPITAL FINAL
──────────────────────────────────────────────────────────────
  P5  ( Très mauvais ) : ${p5:>12,.0f}  ({p5/INIT_CAP-1:+.1f}%)
  P50 ( Médiane )       : ${p50:>12,.0f}  ({p50/INIT_CAP-1:+.1f}%)
  P95 ( Excellent )     : ${p95:>12,.0f}  ({p95/INIT_CAP-1:+.1f}%)
  Moyenne               : ${mean_final:>12,.0f}  ({mean_final/INIT_CAP-1:+.1f}%)

══════════════════════════════════════════════════════════════
  📉 MAX DRAWDOWN
──────────────────────────────────────────────────────────────
  P5  ( Pire )  : {dd_p5:.2f}%
  P50 ( Typique ): {dd_p50:.2f}%
  P95 ( Meilleur): {dd_p95:.2f}%
  Moyenne       : {mean_dd:.2f}%

══════════════════════════════════════════════════════════════
  📈 SHARPE ESTIMÉ (annualisé, rf=2%)
──────────────────────────────────────────────────────────────
  P5  ( Pire )  : {sharpe_p5:+.2f}
  P50 ( Typique ): {sharpe_p50:+.2f}
  P95 ( Excellent):{sharpe_p95:+.2f}
  Moyenne       : {mean_sharpe:+.2f}

══════════════════════════════════════════════════════════════
  ⚠️  PROBABILITÉ DE RUINE (capital ≤ 0)
──────────────────────────────────────────────────────────────
  {ruin_count} / {N_ITERS} = {ruin_prob:.2f}%
  → {"✅ ACCEPTABLE (< 1%)" if ruin_prob < 1 else "🔴 RISQUÉ (> 1%) — réduire le risque par trade"}

══════════════════════════════════════════════════════════════
""")

# ── Conclusion ────────────────────────────────────────────────────────────────
if mean_sharpe >= 1.5 and ruin_prob < 1:
    verdict = "✅ ROBUSTE — stratégie potentiellement viable en live"
elif mean_sharpe >= 1.0 and ruin_prob < 5:
    verdict = "🟡 ACCEPTABLE — surveiller en paper avant live"
else:
    verdict = "🔴 FRAGILE — backtest sur-optimisé ou stratégie non robuste"

print(f"  VERDICT : {verdict}\n")

# ─────────────────────────────────────────────────────────────────────────────
# 4. Sauvegarde JSON
# ─────────────────────────────────────────────────────────────────────────────
ts      = datetime.now().strftime("%Y%m%d_%H%M%S")
outfile = OUTDIR / f"monte_carlo_eurusd_dec2025_{ts}.json"
summary = {
    "strategy":       "FTMO_SMC_ICT_BEST",
    "symbol":         "EURUSD",
    "period":         "2025-12-01 to 2025-12-31",
    "n_iterations":   N_ITERS,
    "n_trades_real":  n_real,
    "initial_capital": INIT_CAP,
    "capital_final": {
        "p5":    round(p5, 2),
        "p50":   round(p50, 2),
        "p95":   round(p95, 2),
        "mean":  round(mean_final, 2),
        "return_pct_p50": round((p50 / INIT_CAP - 1) * 100, 2),
    },
    "max_drawdown": {
        "p5":    round(dd_p5, 2),
        "p50":   round(dd_p50, 2),
        "p95":   round(dd_p95, 2),
        "mean":  round(mean_dd, 2),
    },
    "sharpe_annualized": {
        "p5":    round(sharpe_p5, 2),
        "p50":   round(sharpe_p50, 2),
        "p95":   round(sharpe_p95, 2),
        "mean":  round(mean_sharpe, 2),
    },
    "ruin_prob_pct":    round(ruin_prob, 3),
    "verdict":          verdict,
    "timestamp":        datetime.now().isoformat(),
}

with open(outfile, "w", encoding="utf-8") as f:
    json.dump(summary, f, indent=2, ensure_ascii=False)

print(f"   💾 JSON sauvegardé: {outfile.name}")

# ── Bonus : histogramme texte brut ────────────────────────────────────────────
print(f"\n📊 Distribution capital final (10 bins) :")
cap_min = min(final_capitals)
cap_max = max(final_capitals)
nbins   = 10
bin_width = (cap_max - cap_min) / nbins
bins = [0] * nbins
for c in final_capitals:
    idx = min(int((c - cap_min) / bin_width), nbins - 1)
    bins[idx] += 1

max_count = max(bins)
bar_max   = 40
for i, count in enumerate(bins):
    lo  = cap_min + i * bin_width
    hi  = lo + bin_width
    pct = count / N_ITERS * 100
    bar_len = int(bar_max * count / max_count)
    bar = "█" * bar_len + "░" * (bar_max - bar_len)
    print(f"  ${lo/1000:5.0f}k–${hi/1000:5.0f}k  {bar}  {pct:4.1f}%")