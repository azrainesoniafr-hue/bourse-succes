#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
EMERGEANT-FTMO v4 - Trend Momentum + Dynamic Zone SL/TP
========================================================
Approche hybride:
  - H4 trend (EMA cross + swing structure) avec filtre regime
  - M15 pullback entry vers zone de support/resistance reelle
  - M5 confirmation momentum
  - SL = derriere le swing point reel le plus proche
  - TP = prochain swing point oppose reel
  - RR dynamique (JAMAIS de RR fixe)
  - Spread = 1x seulement (bug v3 corrige)
  - Regime filter: evite les marches choppy (ADX/DER)
"""

import pandas as pd
import numpy as np
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Any
import zipfile, json, time, warnings
warnings.filterwarnings('ignore')

BASE_DIR = Path(__file__).parent

# ============================================================================
# SYMBOLS
# ============================================================================

@dataclass
class Spec:
    pip: float; pv: float; spread: float; min_sl: float; max_lot: float
    prefix: str; dir: str
    hours: List[int] = field(default_factory=list)

SYM = {
    "EURUSD": Spec(0.0001, 10.0, 1.0, 10, 2.0, "EURUSD", "EURUSD", list(range(7,21))),
    "GBPUSD": Spec(0.0001, 10.0, 1.2, 10, 2.0, "GBPUSD", "GBPUSD", list(range(7,21))),
    "USDJPY": Spec(0.01, 6.7, 1.0, 10, 2.0, "USDJPY", "USDJPY", list(range(7,21))),
    "EURJPY": Spec(0.01, 6.7, 1.5, 12, 2.0, "EURJPY", "EURJPY", list(range(7,21))),
    "GBPJPY": Spec(0.01, 6.7, 2.0, 15, 2.0, "GBPJPY", "GBPJPY", list(range(7,21))),
    "XAUUSD": Spec(0.1, 10.0, 3.0, 20, 0.5, "XAUUSD", "XAUUSD", list(range(7,21))),
    "XAGUSD": Spec(0.01, 50.0, 3.0, 15, 0.2, "XAGUSD", "XAGUSD", list(range(7,21))),
}

@dataclass
class Params:
    min_rr: float = 1.3
    risk: float = 0.75
    max_dd_day: float = 4.0
    max_dd_tot: float = 8.0
    max_td: int = 4
    cooldown: int = 2
    trail_rr: float = 1.3
    trail_lock: float = 0.50
    sl_buf: float = 0.20
    h4_ema_f: int = 8
    h4_ema_s: int = 21
    m15_rsi_period: int = 10
    m15_rsi_ob: float = 65.0   # overbought for SELL entry
    m15_rsi_os: float = 35.0   # oversold for BUY entry
    regime_threshold: float = 0.25  # DER min for trending
    swing_lb: int = 5  # lookback for swing SL/TP
    tp_lookback: int = 30  # bars to look for TP zone

# ============================================================================
# DATA
# ============================================================================

def load_m1(sym, spec, start_yr=2024):
    d = BASE_DIR / spec.dir
    if not d.exists(): return pd.DataFrame()
    dfs = []
    for z in sorted(d.glob(f"HISTDATA_COM_ASCII_{spec.prefix}_M1*.zip")):
        y = z.stem.split('_M1')[-1][:4]
        if y.isdigit() and int(y) < start_yr: continue
        try:
            with zipfile.ZipFile(z) as zf:
                cs = [n for n in zf.namelist() if n.endswith('.csv')]
                if not cs: continue
                raw = zf.read(cs[0]).decode('utf-8', errors='ignore')
            rows = []
            for ln in raw.split('\n'):
                ln = ln.strip()
                if not ln or not ln[0].isdigit(): continue
                p = ln.split(';')
                if len(p) >= 5:
                    rows.append([p[0], float(p[1]), float(p[2]), float(p[3]), float(p[4])])
            if rows:
                df = pd.DataFrame(rows, columns=['dt','open','high','low','close'])
                df['dt'] = pd.to_datetime(df['dt'], format='%Y%m%d %H%M%S')
                df.set_index('dt', inplace=True)
                dfs.append(df)
                print(f"    {z.name}: {len(rows):,}")
        except: pass
    if not dfs: return pd.DataFrame()
    r = pd.concat(dfs).sort_index()
    return r[~r.index.duplicated(keep='first')]

def resample(df, tf):
    f = {'M5':'5min','M15':'15min','H1':'1h','H4':'4h'}[tf]
    return df.resample(f).agg({'open':'first','high':'max','low':'min','close':'last'}).dropna(subset=['open'])

# ============================================================================
# INDICATORS
# ============================================================================

def ema(data, period):
    out = np.empty_like(data, dtype=float)
    out[0] = data[0]
    k = 2.0 / (period + 1)
    for i in range(1, len(data)):
        out[i] = data[i] * k + out[i-1] * (1 - k)
    return out

def calc_atr(h, l, c, period=14):
    n = len(h)
    tr = np.empty(n)
    tr[0] = h[0] - l[0]
    for i in range(1, n):
        tr[i] = max(h[i]-l[i], abs(h[i]-c[i-1]), abs(l[i]-c[i-1]))
    out = np.full(n, np.nan)
    if n >= period:
        out[period-1] = np.mean(tr[:period])
        for i in range(period, n):
            out[i] = (out[i-1]*(period-1)+tr[i])/period
    return out

def calc_rsi(closes, period=10):
    n = len(closes)
    out = np.full(n, 50.0)
    if n < period + 1: return out
    deltas = np.diff(closes)
    gains = np.where(deltas > 0, deltas, 0)
    losses = np.where(deltas < 0, -deltas, 0)
    avg_g = np.mean(gains[:period])
    avg_l = np.mean(losses[:period])
    if avg_l > 0:
        out[period] = 100 - 100 / (1 + avg_g / avg_l)
    else:
        out[period] = 100
    for i in range(period + 1, n):
        avg_g = (avg_g * (period-1) + gains[i-1]) / period
        avg_l = (avg_l * (period-1) + losses[i-1]) / period
        if avg_l > 0:
            out[i] = 100 - 100 / (1 + avg_g / avg_l)
        else:
            out[i] = 100
    return out

def directional_efficiency(closes, period=20):
    """DER: mesure de tendance. 1=forte tendance, 0=choppy."""
    n = len(closes)
    out = np.full(n, 0.0)
    for i in range(period, n):
        net_move = abs(closes[i] - closes[i-period])
        total_move = sum(abs(closes[j] - closes[j-1]) for j in range(i-period+1, i+1))
        if total_move > 0:
            out[i] = net_move / total_move
    return out

def find_swings(h, l, lb=3):
    n = len(h)
    sh_i, sh_p, sl_i, sl_p = [], [], [], []
    for i in range(lb, n-lb):
        if h[i] >= max(h[max(0,i-lb):i+lb+1]):
            sh_i.append(i); sh_p.append(h[i])
        if l[i] <= min(l[max(0,i-lb):i+lb+1]):
            sl_i.append(i); sl_p.append(l[i])
    return sh_i, sh_p, sl_i, sl_p

# ============================================================================
# STRATEGY LOGIC
# ============================================================================

def analyze_bar(
    h4_c, h4_h, h4_l, h4_ema_f, h4_ema_s, h4_der, h4_atr, h4_idx,
    m15_c, m15_h, m15_l, m15_rsi, m15_atr, m15_idx,
    m5_o, m5_h, m5_l, m5_c, m5_idx,
    spec, params
):
    """
    Analyse complete: trend + regime + pullback + confirmation + zones SL/TP.
    Retourne (signal, entry, sl, tp, rr, sl_pips, lots_factor, info) ou None.
    """
    # === H4 TREND + REGIME ===
    if h4_idx < 25: return None
    ef = h4_ema_f[h4_idx]
    es = h4_ema_s[h4_idx]
    der = h4_der[h4_idx]

    # Regime filter: pas de trading en marche choppy
    if der < params.regime_threshold:
        return None

    # Direction: EMA cross + momentum confirmation
    if ef > es:
        direction = 'BULLISH'
        # Confirmer avec momentum: prix au-dessus de EMA slow
        if h4_c[h4_idx] < es: return None
    elif ef < es:
        direction = 'BEARISH'
        if h4_c[h4_idx] > es: return None
    else:
        return None

    # Premium/Discount H4 (eviter achat au sommet / vente au plancher)
    h4_recent_h = h4_h[max(0,h4_idx-20):h4_idx+1]
    h4_recent_l = h4_l[max(0,h4_idx-20):h4_idx+1]
    h4_rng = np.max(h4_recent_h) - np.min(h4_recent_l)
    if h4_rng > 0:
        h4_pct = (h4_c[h4_idx] - np.min(h4_recent_l)) / h4_rng * 100
        if direction == 'BULLISH' and h4_pct > 80: return None
        if direction == 'BEARISH' and h4_pct < 20: return None

    # === M15 PULLBACK ENTRY ===
    if m15_idx < 30: return None
    rsi = m15_rsi[m15_idx]
    rsi_prev = m15_rsi[m15_idx - 1]
    price = m15_c[m15_idx]

    signal = None
    if direction == 'BULLISH':
        # BUY: RSI etait oversold et remonte (pullback termine)
        if rsi_prev <= params.m15_rsi_os and rsi > params.m15_rsi_os:
            signal = 'BUY'
        # Alternative: prix touche zone basse du range et rebondit
        elif rsi < 45 and m15_c[m15_idx] > m15_c[m15_idx-1] and m15_c[m15_idx-1] < m15_c[m15_idx-2]:
            signal = 'BUY'
    else:
        if rsi_prev >= params.m15_rsi_ob and rsi < params.m15_rsi_ob:
            signal = 'SELL'
        elif rsi > 55 and m15_c[m15_idx] < m15_c[m15_idx-1] and m15_c[m15_idx-1] > m15_c[m15_idx-2]:
            signal = 'SELL'

    if signal is None:
        return None

    # === M5 CONFIRMATION ===
    if m5_idx < 5: return None
    m5_last_c = m5_c[m5_idx-1]
    m5_last_o = m5_o[m5_idx-1]
    m5_prev_l = m5_l[m5_idx-2]
    m5_prev_h = m5_h[m5_idx-2]

    if signal == 'BUY':
        if m5_last_c <= m5_last_o: return None  # must be bullish
        if m5_l[m5_idx-1] < m5_prev_l: return None  # need higher low (MSS)
    else:
        if m5_last_c >= m5_last_o: return None  # must be bearish
        if m5_h[m5_idx-1] > m5_prev_h: return None  # need lower high (MSS)

    # === DYNAMIC SL/TP ON REAL ZONES ===
    entry = price  # PAS de spread ajoute ici (corrige le bug v3)

    # Swing points M15 pour SL/TP
    sl_start = max(0, m15_idx - params.tp_lookback)
    m15_h_zone = m15_h[sl_start:m15_idx+1]
    m15_l_zone = m15_l[sl_start:m15_idx+1]
    sh_i, sh_p, sl_i, sl_p = find_swings(m15_h_zone, m15_l_zone, lb=params.swing_lb)

    # H4 swing points pour zones plus larges
    h4_sl_start = max(0, h4_idx - 15)
    h4_sh_i, h4_sh_p, h4_sl_i, h4_sl_p = find_swings(
        h4_h[h4_sl_start:h4_idx+1], h4_l[h4_sl_start:h4_idx+1], lb=2)

    atr_val = m15_atr[m15_idx]
    if np.isnan(atr_val) or atr_val <= 0:
        atr_val = np.mean(m15_h_zone - m15_l_zone)
    buf = atr_val * params.sl_buf

    if signal == 'BUY':
        # SL = dernier swing low reel sous le prix
        supports = [p for p in sl_p if p < entry]
        supports += [p for p in h4_sl_p if p < entry]
        supports += [np.min(m15_l_zone[-8:])]  # Recent low as fallback

        if supports:
            sl = max(supports) - buf  # Nearest support - buffer
        else:
            sl = entry - atr_val * 2.0

        if sl >= entry:
            sl = entry - spec.min_sl * spec.pip

        sl_dist = entry - sl
        sl_pips = sl_dist / spec.pip
        if sl_pips < spec.min_sl:
            sl = entry - spec.min_sl * spec.pip
            sl_dist = spec.min_sl * spec.pip
            sl_pips = spec.min_sl

        # TP = prochain swing high reel au-dessus du prix
        min_tp_price = entry + sl_dist * params.min_rr
        resistances = [p for p in sh_p if p > min_tp_price]
        resistances += [p for p in h4_sh_p if p > min_tp_price]
        resistances += [np.max(m15_h_zone)]  # Recent high

        if resistances:
            tp = min(resistances)  # Nearest resistance
        else:
            tp = entry + atr_val * 4.0

        if tp <= min_tp_price:
            tp = min_tp_price
        tp_dist = tp - entry

    else:  # SELL
        resistances = [p for p in sh_p if p > entry]
        resistances += [p for p in h4_sh_p if p > entry]
        resistances += [np.max(m15_h_zone[-8:])]

        if resistances:
            sl = min(resistances) + buf
        else:
            sl = entry + atr_val * 2.0

        if sl <= entry:
            sl = entry + spec.min_sl * spec.pip

        sl_dist = sl - entry
        sl_pips = sl_dist / spec.pip
        if sl_pips < spec.min_sl:
            sl = entry + spec.min_sl * spec.pip
            sl_dist = spec.min_sl * spec.pip
            sl_pips = spec.min_sl

        min_tp_price = entry - sl_dist * params.min_rr
        supports = [p for p in sl_p if p < min_tp_price]
        supports += [p for p in h4_sl_p if p < min_tp_price]
        supports += [np.min(m15_l_zone)]

        if supports:
            tp = max(supports)
        else:
            tp = entry - atr_val * 4.0

        if tp >= min_tp_price:
            tp = min_tp_price
        tp_dist = entry - tp

    rr = tp_dist / sl_dist if sl_dist > 0 else 0
    if rr < params.min_rr:
        return None

    return (signal, entry, sl, tp, rr, sl_pips, der, f"RSI={rsi:.0f} DER={der:.2f}")


# ============================================================================
# SIMULATION
# ============================================================================

def sim(sig, entry, sl, tp, m5i, m5_h, m5_l, m5_c, spec, params):
    """Simule le trade. Spread = 1x soustrait du PnL final."""
    sl_d = abs(entry - sl)
    trail_on = False
    trail = sl
    mx = min(len(m5_h), m5i + 800)

    for i in range(m5i + 1, mx):
        if sig == 'BUY':
            eff = trail if trail_on else sl
            if m5_l[i] <= eff:
                return i, eff, 'TRAIL' if trail_on else 'SL'
            if m5_h[i] >= tp:
                return i, tp, 'TP'
            ur = m5_h[i] - entry
            if ur >= sl_d * params.trail_rr:
                trail_on = True
                nt = m5_h[i] - sl_d * params.trail_lock
                if nt > trail: trail = nt
        else:
            eff = trail if trail_on else sl
            if m5_h[i] >= eff:  # Simplified: no spread on SL check (it's in PnL)
                return i, eff, 'TRAIL' if trail_on else 'SL'
            if m5_l[i] <= tp:
                return i, tp, 'TP'
            ur = entry - m5_l[i]
            if ur >= sl_d * params.trail_rr:
                nt = m5_l[i] + sl_d * params.trail_lock
                if not trail_on or nt < trail:
                    trail = nt
                trail_on = True

    li = min(mx-1, len(m5_c)-1)
    return li, m5_c[li], 'TIMEOUT'


def pnl_calc(sig, entry, exit_p, spec):
    """PnL avec 1x spread seulement."""
    if sig == 'BUY':
        return (exit_p - entry) / spec.pip - spec.spread
    else:
        return (entry - exit_p) / spec.pip - spec.spread


# ============================================================================
# BACKTEST
# ============================================================================

def backtest(sym, spec, h4, m15, m5, params, cap=10000.0,
             start=None, end=None, verbose=True):
    # Pre-compute
    h4_c = h4['close'].values; h4_h = h4['high'].values; h4_l = h4['low'].values
    h4_t = h4.index
    h4_ef = ema(h4_c, params.h4_ema_f)
    h4_es = ema(h4_c, params.h4_ema_s)
    h4_der = directional_efficiency(h4_c, 20)
    h4_atr = calc_atr(h4_h, h4_l, h4_c, 14)

    m15_c = m15['close'].values; m15_h = m15['high'].values; m15_l = m15['low'].values
    m15_t = m15.index
    m15_rsi = calc_rsi(m15_c, params.m15_rsi_period)
    m15_atr = calc_atr(m15_h, m15_l, m15_c, 14)

    m5_o = m5['open'].values; m5_h = m5['high'].values
    m5_l = m5['low'].values; m5_c = m5['close'].values; m5_t = m5.index

    si = max(40, np.searchsorted(m15_t, pd.Timestamp(start)) if start else 40)
    ei = np.searchsorted(m15_t, pd.Timestamp(end)) if end else len(m15_t)

    bal, peak = cap, cap
    trades, equity, dpnl = [], [cap], {}
    last_bar, td, cday, dsb, open_exit = -999, 0, '', cap, -1

    for mi in range(si, min(ei, len(m15_t)-1)):
        t = m15_t[mi]
        dk = str(t.date())
        if dk != cday: cday = dk; td = 0; dsb = bal
        if (bal-dsb)/cap*100 <= -params.max_dd_day: continue
        if (bal-peak)/cap*100 <= -params.max_dd_tot: break
        if t.weekday() >= 5: continue
        if t.hour not in spec.hours: continue
        if td >= params.max_td: continue
        if mi - last_bar < params.cooldown: continue
        if mi <= open_exit: continue

        hi = np.searchsorted(h4_t, t, side='right')-1
        m5i = np.searchsorted(m5_t, t, side='right')-1

        result = analyze_bar(
            h4_c, h4_h, h4_l, h4_ef, h4_es, h4_der, h4_atr, hi,
            m15_c, m15_h, m15_l, m15_rsi, m15_atr, mi,
            m5_o, m5_h, m5_l, m5_c, m5i,
            spec, params)

        if result is None: continue
        sig, entry, sl, tp, rr, slp, der, info = result

        # Position sizing (auto-adaptatif a la balance)
        rpct = params.risk / 100
        lots = min(max(round(bal * rpct / (slp * spec.pv), 2), 0.01), spec.max_lot)

        # Simulate
        exi, exp, out = sim(sig, entry, sl, tp, m5i, m5_h, m5_l, m5_c, spec, params)
        pnl_p = pnl_calc(sig, entry, exp, spec)
        pnl_usd = pnl_p * spec.pv * lots
        bal += pnl_usd
        if bal > peak: peak = bal

        trades.append({
            'sym': sym, 'dir': sig, 'et': str(t),
            'xt': str(m5_t[exi]) if exi < len(m5_t) else str(t),
            'entry': round(entry, 5), 'exit': round(exp, 5),
            'sl': round(sl, 5), 'tp': round(tp, 5),
            'rr': round(rr, 2), 'lots': lots,
            'pp': round(pnl_p, 1), 'pnl': round(pnl_usd, 2),
            'out': out, 'info': info,
        })
        equity.append(bal)
        dpnl[dk] = dpnl.get(dk, 0) + pnl_usd
        last_bar = mi; td += 1
        if exi < len(m5_t):
            open_exit = np.searchsorted(m15_t, m5_t[exi], side='right') - 1

    if verbose and trades:
        w = sum(1 for t in trades if t['pnl'] > 0)
        tot = sum(t['pnl'] for t in trades)
        print(f"  {sym}: {len(trades)}t WR{w/len(trades)*100:.0f}% "
              f"PnL${tot:+,.0f} Bal${bal:,.0f}")
    return trades, equity, dpnl


# ============================================================================
# METRICS + VALIDATION
# ============================================================================

def calc_metrics(trades, equity, dpnl, cap=10000):
    if not trades: return None
    w = [t for t in trades if t['pnl'] > 0]
    l = [t for t in trades if t['pnl'] <= 0]
    tot = sum(t['pnl'] for t in trades)
    gp = sum(t['pnl'] for t in w) if w else 0
    gl = abs(sum(t['pnl'] for t in l)) if l else 0.01
    eq = np.array(equity)
    pk = np.maximum.accumulate(eq)
    dd = (pk - eq) / cap * 100
    mdd = float(np.max(dd)) if len(dd) > 0 else 0
    mddd = max((abs(v)/cap*100 for v in dpnl.values() if v < 0), default=0)
    dr = list(dpnl.values())
    sh = float(np.mean(dr)/np.std(dr)*np.sqrt(252)) if len(dr) > 1 and np.std(dr) > 0 else 0
    mc, cs = 0, 0
    for t in trades:
        if t['pnl'] <= 0: cs += 1; mc = max(mc, cs)
        else: cs = 0
    mo = {}
    for t in trades:
        m = t['xt'][:7]; mo[m] = mo.get(m, 0) + t['pnl']
    wm = sum(1 for v in mo.values() if v > 0)
    aw = np.mean([t['pnl'] for t in w]) if w else 0
    al = np.mean([abs(t['pnl']) for t in l]) if l else 0.01
    return {
        'trades': len(trades), 'wr': round(len(w)/len(trades)*100, 1),
        'pf': round(gp/gl, 2), 'pnl': round(tot, 2), 'ret': round(tot/cap*100, 1),
        'aw': round(aw, 2), 'al': round(al, 2), 'arr': round(aw/al, 2) if al > 0 else 0,
        'mdd': round(mdd, 1), 'mddd': round(mddd, 1), 'sh': round(sh, 2),
        'mcl': mc, 'rf': round(tot/(mdd/100*cap), 2) if mdd > 0 else 0,
        'pwm': round(wm/len(mo)*100, 0) if mo else 0,
        'mo': {k: round(v, 2) for k, v in sorted(mo.items())},
        'bal': round(cap + tot, 2),
    }


def perm_test(trades, n=300):
    if len(trades) < 5: return 1.0
    pnls = np.array([t['pnl'] for t in trades])
    s = np.std(pnls)
    if s == 0: return 1.0
    obs = np.mean(pnls) / s
    c = 0
    for _ in range(n):
        rp = pnls * np.random.choice([-1, 1], len(pnls))
        rs = np.std(rp)
        if rs > 0 and np.mean(rp)/rs >= obs: c += 1
    return c / n


def walk_forward(sym, spec, h4, m15, m5, params, cap=10000):
    months = pd.date_range(m15.index[60], m15.index[-1], freq='MS')
    if len(months) < 5: return 0, []
    wins = []
    for i in range(3, len(months)-1):
        s, e = str(months[i].date()), str(months[min(i+1, len(months)-1)].date())
        tr, eq, dp = backtest(sym, spec, h4, m15, m5, params, cap, s, e, False)
        pnl = sum(t['pnl'] for t in tr) if tr else 0
        wins.append({'p': f"{s}", 'n': len(tr), 'pnl': round(pnl, 2)})
    pos = sum(1 for w in wins if w['pnl'] > 0)
    return round(pos/len(wins)*100, 0) if wins else 0, wins


# ============================================================================
# OPTIMIZATION
# ============================================================================

def optimize(sym, spec, h4, m15, m5, cap=10000):
    configs = [
        # (min_rr, risk, sl_buf, ema_f, ema_s, rsi_p, rsi_ob, rsi_os, der_thr, swing_lb, trail_rr, trail_lock, tp_lb)
        (1.3, 0.75, 0.20, 8,  21, 10, 65, 35, 0.25, 5, 1.3, 0.50, 30),
        (1.5, 0.75, 0.20, 8,  21, 10, 65, 35, 0.25, 5, 1.5, 0.50, 30),
        (1.3, 0.75, 0.15, 8,  21, 10, 65, 35, 0.25, 5, 1.3, 0.50, 30),
        (1.3, 1.0,  0.20, 8,  21, 10, 65, 35, 0.25, 5, 1.3, 0.50, 30),
        (1.3, 0.50, 0.20, 8,  21, 10, 65, 35, 0.25, 5, 1.3, 0.50, 30),
        (1.3, 0.75, 0.20, 8,  21, 14, 65, 35, 0.25, 5, 1.3, 0.50, 30),
        (1.3, 0.75, 0.20, 8,  21, 10, 60, 40, 0.25, 5, 1.3, 0.50, 30),
        (1.3, 0.75, 0.20, 8,  21, 10, 70, 30, 0.25, 5, 1.3, 0.50, 30),
        (1.3, 0.75, 0.20, 8,  21, 10, 65, 35, 0.20, 5, 1.3, 0.50, 30),
        (1.3, 0.75, 0.20, 8,  21, 10, 65, 35, 0.30, 5, 1.3, 0.50, 30),
        (1.3, 0.75, 0.20, 8,  21, 10, 65, 35, 0.15, 5, 1.3, 0.50, 30),
        (1.3, 0.75, 0.20, 5,  13, 10, 65, 35, 0.25, 3, 1.3, 0.50, 25),
        (1.3, 0.75, 0.20, 10, 30, 10, 65, 35, 0.25, 5, 1.3, 0.50, 35),
        (1.2, 0.75, 0.20, 8,  21, 10, 65, 35, 0.25, 5, 1.2, 0.50, 30),
        (1.3, 0.75, 0.25, 8,  21, 10, 65, 35, 0.25, 5, 1.5, 0.40, 30),
        (1.3, 0.75, 0.20, 8,  21, 10, 65, 35, 0.25, 5, 1.3, 0.60, 30),
        (1.0, 0.75, 0.20, 8,  21, 10, 65, 35, 0.20, 5, 1.0, 0.50, 30),
        (1.3, 0.75, 0.20, 8,  21, 8,  65, 35, 0.25, 4, 1.3, 0.50, 30),
        (1.3, 0.75, 0.20, 8,  21, 10, 62, 38, 0.22, 5, 1.3, 0.50, 30),
        (1.5, 1.0,  0.15, 8,  21, 10, 65, 35, 0.30, 5, 1.5, 0.50, 30),
    ]

    best_sc, best_p, best_m = -999, None, None

    for i, (mr, rk, sb, ef, es, rp, rob, ros, dt, slb, ta, tl, tplb) in enumerate(configs):
        p = Params(min_rr=mr, risk=rk, sl_buf=sb, h4_ema_f=ef, h4_ema_s=es,
                   m15_rsi_period=rp, m15_rsi_ob=rob, m15_rsi_os=ros,
                   regime_threshold=dt, swing_lb=slb, trail_rr=ta, trail_lock=tl,
                   tp_lookback=tplb)
        tr, eq, dp = backtest(sym, spec, h4, m15, m5, p, cap, verbose=False)
        if not tr or len(tr) < 5: continue
        m = calc_metrics(tr, eq, dp, cap)
        if not m: continue

        # Score: Sharpe penalise par DD, bonus si PF>1
        ddp = 1.0 if m['mdd'] < 8 else max(0.1, 1 - (m['mdd']-8)*0.15)
        sc = m['sh'] * np.sqrt(m['trades']) * ddp
        if m['pf'] > 1.0: sc *= 1.5
        if m['pf'] > 1.5: sc *= 1.3

        if sc > best_sc:
            best_sc = sc; best_p = p; best_m = m
            print(f"    [{sym}] #{i}: {m['trades']}t WR{m['wr']}% PF{m['pf']} "
                  f"Sh{m['sh']} DD{m['mdd']}% ${m['pnl']:+,.0f} Sc{sc:.1f}")
    return best_p, best_m


# ============================================================================
# MAIN
# ============================================================================

def main():
    t0 = time.time()
    print("="*70)
    print("  EMERGEANT-FTMO v4 - Trend Momentum + Dynamic Zones")
    print("  SL/TP = real swing zones | Regime filter | 1x spread")
    print("="*70)

    CAP = 10000.0
    TS, TE = "2025-07-01", "2026-02-28"
    print(f"  Test: {TS} -> {TE} | Cap: ${CAP:,.0f}")

    all_r, all_t, gdp, bp = {}, [], {}, {}

    for sym, spec in SYM.items():
        print(f"\n{'='*50}\n  {sym}\n{'='*50}")
        df = load_m1(sym, spec, 2024)
        if df.empty: continue
        print(f"  {len(df):,} M1 ({df.index[0]} -> {df.index[-1]})")

        h4, m15, m5 = resample(df,'H4'), resample(df,'M15'), resample(df,'M5')
        print(f"  H4:{len(h4)} M15:{len(m15)} M5:{len(m5)}")

        print(f"  Optimizing...")
        best_p, best_m = optimize(sym, spec, h4, m15, m5, CAP)
        if not best_p: print(f"  [SKIP]"); continue
        bp[sym] = best_p

        print(f"\n  Final {TS}->{TE}...")
        tr, eq, dp = backtest(sym, spec, h4, m15, m5, best_p, CAP, TS, TE)
        if tr:
            m = calc_metrics(tr, eq, dp, CAP)
            if m:
                m['pv'] = round(perm_test(tr), 3)
                all_r[sym] = m; all_t.extend(tr)
                for d, p in dp.items(): gdp[d] = gdp.get(d, 0) + p
                print(f"  Perm p={m['pv']:.3f}")

        wf_pr, wf_w = walk_forward(sym, spec, h4, m15, m5, best_p, CAP)
        if sym in all_r:
            all_r[sym]['wf'] = wf_pr
            print(f"  WF: {wf_pr:.0f}% pass")
            for w in wf_w:
                if w['n'] > 0: print(f"    {w['p']}: {w['n']}t ${w['pnl']:+,.0f}")

    el = time.time() - t0
    print(f"\n\n{'='*70}\n  REPORT ({el:.0f}s)\n{'='*70}")

    if not all_t: print("  No trades!"); return
    tot = sum(t['pnl'] for t in all_t)
    w = sum(1 for t in all_t if t['pnl'] > 0)
    gp = sum(t['pnl'] for t in all_t if t['pnl'] > 0)
    gl = abs(sum(t['pnl'] for t in all_t if t['pnl'] <= 0)) or 0.01

    for s, m in sorted(all_r.items()):
        ck = sum([m['sh']>=0.5, m.get('pv',1)<0.05, m.get('wf',0)>=50, m['mdd']<8])
        print(f"  {s} [{ck}/4]: {m['trades']}t WR{m['wr']}% PF{m['pf']} "
              f"Sh{m['sh']} DD{m['mdd']}% ${m['pnl']:+,.0f}")
        if 'mo' in m:
            print(f"    " + ' '.join(f"{k[-2:]}:${v:+,.0f}" for k, v in m['mo'].items()))

    print(f"\n  GLOBAL: {len(all_t)}t WR{w/len(all_t)*100:.0f}% PF{gp/gl:.2f} ${tot:+,.0f}")

    out = {'v': 'v4', 'period': f'{TS}->{TE}', 'cap': CAP,
           'symbols': all_r,
           'global': {'trades': len(all_t), 'pnl': round(tot,2),
                      'wr': round(w/len(all_t)*100,1), 'pf': round(gp/gl,2)},
           'params': {s: vars(p) for s, p in bp.items()},
           'trades': all_t[:300]}
    of = BASE_DIR / "emergeant_v4_results.json"
    with open(of, 'w') as f: json.dump(out, f, indent=2, default=str)
    print(f"  Saved: {of}")

if __name__ == '__main__':
    main()
