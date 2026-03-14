"""
TRADING_SASHA optimizer — runs Grid/Random Search + Monte Carlo for all symbols.
Usage:
    python -m optimization.optimize_all_symbols
    python -m optimization.optimize_all_symbols --symbols EURUSD --samples 500
"""
import asyncio
import itertools
import json
import logging
import os
import random
import sys
import time
from datetime import datetime
from typing import Dict, List

import numpy as np

from optimization.metrics import BacktestMetrics
from optimization.monte_carlo import MonteCarloSimulator
from optimization.smc_backtest_engine import SMCBacktestEngine
from optimization.smc_parameter_grid import get_param_grid, get_default_params

logger = logging.getLogger(__name__)

SYMBOLS = ["EURUSD", "USDJPY", "GBPJPY", "XAUUSD",
           "GBPUSD", "XAGUSD", "US30.cash", "EURJPY"]


class TradingSashaOptimizer:
    def __init__(self):
        self.best = {}
        self.report_dir = os.path.join(os.path.dirname(__file__), "reports")
        os.makedirs(self.report_dir, exist_ok=True)

    async def optimize_all(self, symbols=None, bars=5000, timeframe="M15",
                           max_samples=2000, mc_sims=3000):
        symbols = symbols or SYMBOLS
        t0 = time.time()

        print("=" * 70)
        print("  TRADING_SASHA OPTIMIZATION")
        print("=" * 70)
        print(f"  Symbols: {', '.join(symbols)}")
        print(f"  Bars: {bars}  Timeframe: {timeframe}  Samples: {max_samples}")
        print("=" * 70)

        for symbol in symbols:
            print(f"\n{'─'*55}")
            print(f"  {symbol}")
            print(f"{'─'*55}")
            try:
                candles = await self._fetch(symbol, timeframe, bars)
                if len(candles) < 200:
                    print(f"  [!] Only {len(candles)} candles, skip"); continue
                self._add_mas(candles)
                print(f"  Loaded {len(candles)} candles")

                # Search
                top = await self._search(symbol, candles, max_samples)
                if not top:
                    print(f"  [!] No valid configs"); continue

                # Walk-Forward
                validated = self._walk_forward(candles, top)
                if not validated: validated = top[:3]

                # Monte Carlo
                robust = self._monte_carlo(validated, mc_sims)
                if not robust: robust = validated[:1]

                # Select best
                best = self._select(symbol, robust)
                self.best[symbol] = best

                print(f"  ✓ Sharpe={best['sharpe']:.2f}  WR={best['win_rate']:.1%}"
                      f"  PF={best['profit_factor']:.2f}  DD={best['max_dd']:.1%}"
                      f"  Trades={best['total_trades']}")

            except Exception as e:
                print(f"  [ERROR] {e}")
                import traceback; traceback.print_exc()

        if self.best:
            self._gen_strategy()
            self._gen_report()
            self._print_table()

        elapsed = time.time() - t0
        print(f"\n{'='*70}")
        print(f"  DONE — {elapsed/60:.1f} min — {len(self.best)}/{len(symbols)} symbols")
        print(f"{'='*70}")

    async def _fetch(self, symbol, tf, bars):
        import aiohttp
        tf_map = {"M1":1,"M5":5,"M15":15,"M30":30,"H1":16385,"H4":16388,"D1":16408}
        for base in ["http://localhost:8000/api", "http://127.0.0.1:8000/api"]:
            try:
                async with aiohttp.ClientSession() as s:
                    url = f"{base}/live/candles/{symbol}?timeframe={tf}&bars={bars}"
                    async with s.get(url, timeout=aiohttp.ClientTimeout(total=30)) as r:
                        if r.status == 200:
                            d = await r.json()
                            if d.get("success") and d.get("candles"):
                                return d["candles"]
            except: continue
        # Fallback: MT5 bridge direct
        try:
            async with aiohttp.ClientSession() as s:
                tf_int = tf_map.get(tf, 15)
                url = f"http://host.docker.internal:5000/mt5/rates?symbol={symbol}&timeframe={tf_int}&count={bars}"
                async with s.get(url, timeout=aiohttp.ClientTimeout(total=30)) as r:
                    if r.status == 200:
                        d = await r.json()
                        return [{"time":int(x["time"]),"open":float(x["open"]),"high":float(x["high"]),
                                 "low":float(x["low"]),"close":float(x["close"]),
                                 "tick_volume":int(x.get("tick_volume",0))} for x in d.get("rates",[])]
        except: pass
        return []

    @staticmethod
    def _add_mas(candles):
        import pandas as pd
        closes = [float(c["close"]) for c in candles]
        s = pd.Series(closes)
        mf, ms = s.rolling(9).mean(), s.rolling(21).mean()
        for i, c in enumerate(candles):
            c["ma_fast"] = round(float(mf.iloc[i]),6) if i >= 8 and not np.isnan(mf.iloc[i]) else None
            c["ma_slow"] = round(float(ms.iloc[i]),6) if i >= 20 and not np.isnan(ms.iloc[i]) else None

    async def _search(self, symbol, candles, max_samples):
        grid = get_param_grid(symbol)
        keys = list(grid.keys())
        vals = list(grid.values())
        total = 1
        for v in vals: total *= len(v)
        use = min(total, max_samples)
        print(f"  [Search] {total} possible → testing {use}")

        if total <= max_samples:
            combos = [dict(zip(keys, v)) for v in itertools.product(*vals)]
        else:
            combos = [{k: random.choice(v) for k,v in zip(keys,vals)} for _ in range(max_samples)]

        results = []
        for idx, params in enumerate(combos):
            try:
                engine = SMCBacktestEngine(params)
                trades = engine.run(candles)
                m = BacktestMetrics.analyze_trades(trades)
                if m["total_trades"] >= 15:
                    results.append({"params": params, "metrics": m, "trades": trades})
            except: continue
            if (idx+1) % 500 == 0:
                print(f"    {idx+1}/{len(combos)} tested — {len(results)} passed")
                await asyncio.sleep(0)

        print(f"  [Search] {len(results)} valid configs")
        results.sort(key=lambda x: x["metrics"].get("sharpe_ratio",0), reverse=True)
        filtered = [r for r in results if r["metrics"]["win_rate"] >= 0.40 and r["metrics"]["sharpe_ratio"] >= 0.1]
        if not filtered:
            filtered = [r for r in results if r["metrics"]["win_rate"] >= 0.35]
        print(f"  [Search] {len(filtered)} after quality filter")
        return filtered[:10]

    def _walk_forward(self, candles, configs):
        n = len(candles)
        split = int(n * 0.7)
        if split < 200 or n-split < 80: return configs
        in_s, out_s = candles[:split], candles[split:]
        print(f"  [WF] In-sample: {split} bars, Out-sample: {n-split} bars")
        ok = []
        for cfg in configs:
            try:
                e_in = SMCBacktestEngine(cfg["params"])
                t_in = e_in.run(in_s)
                m_in = BacktestMetrics.analyze_trades(t_in)
                e_out = SMCBacktestEngine(cfg["params"])
                t_out = e_out.run(out_s)
                m_out = BacktestMetrics.analyze_trades(t_out)
                si = m_in.get("sharpe_ratio", 0)
                so = m_out.get("sharpe_ratio", 0)
                wf = so/si if si > 0 else (1.0 if so > 0 else 0)
                wf = max(0, min(2, wf))
                if wf >= 0.25 and m_out["total_trades"] >= 3:
                    cfg["wf_score"] = round(wf, 4)
                    cfg["trades_oos"] = t_out
                    ok.append(cfg)
            except: continue
        print(f"  [WF] {len(ok)} passed (score >= 0.25)")
        return ok

    def _monte_carlo(self, configs, n_sims):
        sim = MonteCarloSimulator()
        ok = []
        for cfg in configs:
            trades = cfg.get("trades_oos", cfg.get("trades", []))
            if len(trades) < 8: trades = cfg.get("trades", [])
            if len(trades) < 8: continue
            mc = sim.run_simulations(trades=trades, n_simulations=min(n_sims, 2000), methods=["shuffle","bootstrap"])
            cfg["mc_p95_dd"] = round(mc["max_drawdown_distribution"]["p95"], 4)
            cfg["mc_sharpe_p50"] = round(mc["sharpe_distribution"]["p50"], 4)
            cfg["mc_ruin"] = mc["ruin_probability"]
            if abs(cfg["mc_p95_dd"]) < 0.30 and cfg["mc_sharpe_p50"] > 0.2:
                ok.append(cfg)
        print(f"  [MC] {len(ok)} robust")
        return ok

    def _select(self, symbol, configs):
        if not configs:
            return {"symbol": symbol, "params": get_default_params(),
                    "sharpe": 0, "win_rate": 0, "profit_factor": 0,
                    "max_dd": 0, "total_trades": 0, "wf_score": 0,
                    "mc_p95_dd": 0, "mc_sharpe_p50": 0, "composite": 0}
        for c in configs:
            m = c["metrics"]
            c["composite"] = (
                0.35 * min(m.get("sharpe_ratio",0), 3)/3
                + 0.25 * m.get("win_rate", 0)
                + 0.20 * min(c.get("wf_score", 0.5), 1.5)/1.5
                + 0.10 * (1 - min(abs(c.get("mc_p95_dd",0.15)), 0.3)/0.3)
                + 0.10 * min(m.get("profit_factor",0), 4)/4
            )
        configs.sort(key=lambda x: x["composite"], reverse=True)
        b = configs[0]
        return {"symbol": symbol, "params": b["params"],
                "sharpe": b["metrics"]["sharpe_ratio"],
                "win_rate": b["metrics"]["win_rate"],
                "profit_factor": b["metrics"]["profit_factor"],
                "max_dd": b["metrics"]["max_drawdown"],
                "total_trades": b["metrics"]["total_trades"],
                "net_pnl": b["metrics"]["net_pnl"],
                "avg_win": b["metrics"]["avg_win"],
                "avg_loss": b["metrics"]["avg_loss"],
                "expectancy": b["metrics"]["expectancy"],
                "wf_score": b.get("wf_score", 0),
                "mc_p95_dd": b.get("mc_p95_dd", 0),
                "mc_sharpe_p50": b.get("mc_sharpe_p50", 0),
                "mc_ruin": b.get("mc_ruin", 0),
                "composite": round(b["composite"], 4)}

    def _print_table(self):
        print(f"\n{'='*100}")
        print(f"  TRADING_SASHA — RESULTS")
        print(f"{'='*100}")
        hdr = f"{'Symbol':<12} {'Sharpe':>7} {'WR%':>6} {'PF':>6} {'MaxDD%':>7} {'Trades':>7} {'NetPnL':>9} {'WF':>5} {'MC_DD%':>7} {'MC_Ruin%':>8} {'Score':>6}"
        print(hdr)
        print("─"*100)
        for sym in SYMBOLS:
            if sym not in self.best: continue
            b = self.best[sym]
            print(f"{sym:<12} {b['sharpe']:>7.2f} {b['win_rate']*100:>5.1f}% {b['profit_factor']:>6.2f}"
                  f" {b['max_dd']*100:>6.1f}% {b['total_trades']:>7}"
                  f" {b['net_pnl']:>9.1f} {b['wf_score']:>5.2f}"
                  f" {b['mc_p95_dd']*100:>6.1f}% {b['mc_ruin']*100:>7.2f}% {b['composite']:>6.3f}")
        print("─"*100)
        n = len(self.best)
        if n:
            print(f"{'AVERAGE':<12}"
                  f" {sum(b['sharpe'] for b in self.best.values())/n:>7.2f}"
                  f" {sum(b['win_rate'] for b in self.best.values())/n*100:>5.1f}%"
                  f" {sum(b['profit_factor'] for b in self.best.values())/n:>6.2f}"
                  f" {sum(b['max_dd'] for b in self.best.values())/n*100:>6.1f}%"
                  f" {sum(b['total_trades'] for b in self.best.values())//n:>7}"
                  f" {sum(b['net_pnl'] for b in self.best.values())/n:>9.1f}")
        print(f"{'='*100}\n")

    def _gen_strategy(self):
        now = datetime.utcnow().isoformat()
        blocks = []
        for sym, cfg in self.best.items():
            lines = []
            for k, v in cfg["params"].items():
                if isinstance(v, str): lines.append(f'            "{k}": "{v}",')
                elif isinstance(v, bool): lines.append(f'            "{k}": {v},')
                elif v is None: lines.append(f'            "{k}": None,')
                else: lines.append(f'            "{k}": {v},')
            pblock = "\n".join(lines)
            blocks.append(f'        "{sym}": {{\n            # S={cfg["sharpe"]:.2f} WR={cfg["win_rate"]:.1%} PF={cfg["profit_factor"]:.2f}\n{pblock}\n        }},')
        sym_block = "\n".join(blocks)
        code = f'"""\nTRADING_SASHA Strategy — Generated {now}\n"""\nclass TradingSashaStrategy:\n    def __init__(self):\n        self.name = "TRADING_SASHA"\n        self.symbols_config = {{\n{sym_block}\n        }}\n'
        path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "strategies", "trading_sasha_strategy.py")
        with open(path, "w") as f: f.write(code)
        print(f"  ✓ Strategy saved: {path}")

    def _gen_report(self):
        n = len(self.best)
        report = {"name": "TRADING_SASHA", "generated": datetime.utcnow().isoformat(),
                  "symbols": {s: {k:v for k,v in c.items() if k != "params"} for s,c in self.best.items()},
                  "params": {s: c["params"] for s,c in self.best.items()},
                  "summary": {
                      "avg_sharpe": round(sum(c["sharpe"] for c in self.best.values())/n, 4),
                      "avg_wr": round(sum(c["win_rate"] for c in self.best.values())/n, 4),
                      "avg_pf": round(sum(c["profit_factor"] for c in self.best.values())/n, 4),
                      "total_trades": sum(c["total_trades"] for c in self.best.values()),
                      "total_pnl": round(sum(c["net_pnl"] for c in self.best.values()), 2),
                  }}
        path = os.path.join(self.report_dir, "TRADING_SASHA_report.json")
        with open(path, "w") as f: json.dump(report, f, indent=2, default=str)
        print(f"  ✓ Report saved: {path}")


async def main():
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--symbols", type=str, default=None)
    p.add_argument("--bars", type=int, default=5000)
    p.add_argument("--samples", type=int, default=2000)
    p.add_argument("--mc-sims", type=int, default=2000)
    args = p.parse_args()
    syms = args.symbols.split(",") if args.symbols else None
    opt = TradingSashaOptimizer()
    await opt.optimize_all(symbols=syms, bars=args.bars, max_samples=args.samples, mc_sims=args.mc_sims)

if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(main())
