"""Table of the optimiser's results (results/*.json) with Benjamini-Hochberg across the pairs, as PLAN.md says.
    python -I summary.py [results dir]   -> results/SUMMARY.md   (numpy, pandas and scipy: the bot image has them)
"""
import glob
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# The module file alone: importing the strategy_validation package would start its scheduler imports.
_spec = importlib.util.spec_from_file_location(
    "optimizer", os.path.join(HERE, "..", "..", "backend", "strategy_validation", "optimizer.py"))
_mod = importlib.util.module_from_spec(_spec)
sys.modules["optimizer"] = _mod   # dataclasses look their module up there
_spec.loader.exec_module(_mod)
benjamini_hochberg = _mod.benjamini_hochberg

folder = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "results")
rows = [json.load(open(p)) for p in sorted(glob.glob(os.path.join(folder, "*.json")))]
done = [r for r in rows if "error" not in r and r.get("verdict") not in (None, "no_trades")]
survive = dict(zip([(r["strategy"], r["symbol"]) for r in done], benjamini_hochberg([r["p_value"] for r in done])))


def fmt(x, k=3):
    return "—" if x is None else f"{x:+.{k}f}"


lines = ["# Optimiser results", "",
         f"{len(rows)} pairs, {len(done)} judged, {sum(r['verdict'] == 'candidate' for r in done)} candidates by V1-V6, "
         f"{sum(survive.values())} surviving Benjamini-Hochberg (q 0.10) on V2.", "",
         "| strategy | symbol | trades | own R/signal (test) | optimised | p | rho | better segments | verdict | last setting |",
         "|---|---|---|---|---|---|---|---|---|---|"]
for r in rows:
    if "error" in r:
        lines.append(f"| {r['strategy']} | {r['symbol']} | — | — | — | — | — | — | error: {r['error'][:60]} | — |")
        continue
    if r.get("verdict") == "no_trades":
        lines.append(f"| {r['strategy']} | {r['symbol']} | 0 | — | — | — | — | — | no trades | — |")
        continue
    verdict = r["verdict"] + (" (BH)" if survive.get((r["strategy"], r["symbol"])) else "")
    lines.append(f"| {r['strategy']} | {r['symbol']} | {r['trades']} | {fmt(r['own_mean_r'])} | {fmt(r['optimised_mean_r'])} "
                 f"| {r['p_value']:.3f} | {fmt(r['selection_transfer_rho'], 2)} | {r['segments_better_share']:.0%} | {verdict} "
                 f"| {r['last_setting']} |")
judged = [r for r in done if r["own_mean_r"] is not None and r["optimised_mean_r"] is not None]
if judged:
    better = sum(r["optimised_mean_r"] > r["own_mean_r"] for r in judged)
    rhos = [r["selection_transfer_rho"] for r in judged if r["selection_transfer_rho"] is not None]
    lines += ["", f"Optimised better out of sample on {better} of {len(judged)} pairs; mean selection transfer rho "
                  f"{sum(rhos) / len(rhos):+.2f} over {len(rhos)} pairs." if rhos else ""]
open(os.path.join(folder, "SUMMARY.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
print("\n".join(lines))
