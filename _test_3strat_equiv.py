import sys, time
sys.path.insert(0, '/app')
import numpy as np
import pandas as pd
from datetime import timedelta

from strategy_validation.data_loader import CSVDataLoader
from strategy_validation.validator import StrategyValidator
import strategies.implementations.liquidity_sweep_strategy as ls
import strategies.implementations.ict_killzone_judas_strategy as judas
import strategies.implementations.trading_sasha_strategy as sasha

loader = CSVDataLoader()
print('chargement EURUSD M15/H4/M5...')
df_m15 = loader.load('EURUSD', 'M15')
df_h4 = loader.load('EURUSD', 'H4')
df_m5 = loader.load('EURUSD', 'M5')
df_m15 = StrategyValidator._ensure_indicator_columns(df_m15)
df_h4 = StrategyValidator._ensure_indicator_columns(df_h4)
df_m5 = StrategyValidator._ensure_indicator_columns(df_m5)
print(f'M15={len(df_m15)} H4={len(df_h4)} M5={len(df_m5)} cols={list(df_h4.columns)}')

rng = np.random.default_rng(1)
fails = 0

# ── 1. liquidity_sweep._h4_ema200_direction : fast path ema_200 vs ewm recalcul
print('\n[1] _h4_ema200_direction fast path vs recalcul')
n_h4 = len(df_h4)
for i in rng.choice(np.arange(300, n_h4), size=60, replace=False):
    p = df_h4.iloc[:i+1]
    a = ls._h4_ema200_direction(p)                              # fast path (ema_200 present)
    b = ls._h4_ema200_direction(p.drop(columns=['ema_200']))    # fallback = ancien comportement
    if a != b:
        fails += 1
        print(f'  MISMATCH i={i}: fast={a} ref={b}')
print('  OK' if fails == 0 else f'  {fails} mismatches')

# ── 2. liquidity_sweep._get_key_levels : nouveau (borne 300) vs ancien (complet)
print('\n[2] _get_key_levels borne 300 vs historique complet')

def _get_key_levels_ref(df, df_h4):
    """Copie EXACTE de l'ancien code (sans la borne 300)."""
    levels = {"highs": [], "lows": []}
    atr_val = ls._atr(df)
    tol = atr_val * 0.5
    try:
        if hasattr(df.index[0], "hour"):
            idx = df.index
            today = pd.Timestamp(idx[-1]).normalize()
            yesterday_mask = (idx >= today - pd.Timedelta(days=1)) & (idx < today)
            yday = df.loc[yesterday_mask]
            if len(yday) > 0:
                levels["PDH"] = float(yday["high"].max())
                levels["PDL"] = float(yday["low"].min())
                levels["highs"].append(levels["PDH"])
                levels["lows"].append(levels["PDL"])
    except Exception:
        pass
    if df_h4 is not None and len(df_h4) >= 20:
        sub = df_h4.iloc[-20:]
        levels["h4_high"] = float(sub["high"].max())
        levels["h4_low"] = float(sub["low"].min())
        levels["highs"].append(levels["h4_high"])
        levels["lows"].append(levels["h4_low"])
    sub = df.iloc[-60:]
    swing_highs, swing_lows = [], []
    for i in range(2, len(sub) - 2):
        h = float(sub["high"].iloc[i])
        l = float(sub["low"].iloc[i])
        if h >= float(sub["high"].iloc[i-2:i+3].max()) * 0.9999:
            swing_highs.append(h)
        if l <= float(sub["low"].iloc[i-2:i+3].min()) * 1.0001:
            swing_lows.append(l)
    for i in range(len(swing_highs) - 1):
        for j in range(i + 1, len(swing_highs)):
            if abs(swing_highs[i] - swing_highs[j]) <= tol:
                levels["highs"].append((swing_highs[i] + swing_highs[j]) / 2)
    for i in range(len(swing_lows) - 1):
        for j in range(i + 1, len(swing_lows)):
            if abs(swing_lows[i] - swing_lows[j]) <= tol:
                levels["lows"].append((swing_lows[i] + swing_lows[j]) / 2)
    if swing_highs:
        levels["highs"].extend(swing_highs[-3:])
    if swing_lows:
        levels["lows"].extend(swing_lows[-3:])
    levels["highs"] = sorted(set(round(v, 5) for v in levels["highs"]), reverse=True)
    levels["lows"] = sorted(set(round(v, 5) for v in levels["lows"]))
    return levels

f2 = 0
n15 = len(df_m15)
for i in rng.choice(np.arange(400, n15), size=80, replace=False):
    t = df_m15.index[i]
    p4 = df_h4.index.searchsorted(t, side='right')
    p15 = df_m15.iloc[:i+1]
    h4p = df_h4.iloc[:p4]
    a = ls._get_key_levels(p15, h4p)
    b = _get_key_levels_ref(p15, h4p)
    if a != b:
        f2 += 1
        if f2 <= 4:
            print(f'  MISMATCH i={i}:\n    new={a}\n    ref={b}')
print('  OK' if f2 == 0 else f'  {f2} mismatches')
fails += f2

# ── 3. ict_killzone_judas : bloc tmp borne 1000 vs complet
print('\n[3] ICT_KILLZONE_JUDAS bloc tmp (pdh/pdl/asian/midnight/eq)')
ny_tz = judas._ny_timezone()

def _tmp_block(df, now_ny, bounded):
    """Replique le bloc de la strategie ; bounded=True = nouveau code."""
    if bounded:
        df_tail = df.iloc[-1000:] if len(df) > 1000 else df
    else:
        df_tail = df
    df_utc_idx = judas._utc_index(df_tail)
    df_ny_idx = df_utc_idx.tz_convert(ny_tz)
    tmp = pd.DataFrame({"high": df_tail["high"].values, "low": df_tail["low"].values,
                        "close": df_tail["close"].values}, index=df_ny_idx)
    tmp["ny_date"] = tmp.index.date
    today = now_ny.date()
    prev_days = sorted([d for d in tmp["ny_date"].unique().tolist() if d < today])
    if prev_days:
        prev_day = prev_days[-1]
        prev_day_df = tmp[tmp["ny_date"] == prev_day]
        pdh = float(prev_day_df["high"].max())
        pdl = float(prev_day_df["low"].min())
    else:
        pdh = float(tmp["high"].iloc[-96:].max())
        pdl = float(tmp["low"].iloc[-96:].min())
    day_start = pd.Timestamp(now_ny.year, now_ny.month, now_ny.day, tz=ny_tz)
    asian_start = day_start - timedelta(hours=4)
    asian_df = tmp[(tmp.index >= asian_start) & (tmp.index < day_start)]
    if asian_df.empty:
        asian_df = tmp.iloc[-64:]
    asian_high = float(asian_df["high"].max())
    asian_low = float(asian_df["low"].min())
    midnight_rows = tmp[(tmp.index.date == today) & (tmp.index.hour == 0)]
    if midnight_rows.empty:
        today_rows = tmp[tmp.index.date == today]
        midnight_open = float(today_rows["close"].iloc[0]) if not today_rows.empty else float(tmp["close"].iloc[-1])
    else:
        midnight_open = float(midnight_rows["close"].iloc[0])
    recent_h = tmp["high"].iloc[-40:]
    recent_l = tmp["low"].iloc[-40:]
    eq_high = float(recent_h.nlargest(min(2, len(recent_h))).mean())
    eq_low = float(recent_l.nsmallest(min(2, len(recent_l))).mean())
    return (pdh, pdl, asian_high, asian_low, midnight_open, eq_high, eq_low)

f3 = 0
for i in rng.choice(np.arange(1200, n15), size=80, replace=False):
    p15 = df_m15.iloc[:i+1]
    now_utc = judas._utc_timestamp(p15.index[-1])
    if now_utc.tzinfo is None:
        now_utc = now_utc.tz_localize("UTC")
    else:
        now_utc = now_utc.tz_convert("UTC")
    now_ny = now_utc.tz_convert(ny_tz)
    a = _tmp_block(p15, now_ny, bounded=True)
    b = _tmp_block(p15, now_ny, bounded=False)
    if a != b:
        f3 += 1
        if f3 <= 4:
            print(f'  MISMATCH i={i} t={p15.index[-1]}:\n    new={a}\n    ref={b}')
print('  OK' if f3 == 0 else f'  {f3} mismatches')
fails += f3

# ── 4. trading_sasha._safe_filter_by_time : borne 1000 vs complet
print('\n[4] _safe_filter_by_time borne 1000 (lectures en queue)')

def _safe_filter_ref(df, current_time):
    """Copie EXACTE de l'ancien code (sans la borne 1000)."""
    if df is None or len(df) == 0:
        return df
    if not hasattr(df, 'index'):
        return df
    idx0 = df.index[0]
    if isinstance(idx0, (int, float, np.integer)):
        ts = int(current_time.timestamp()) if hasattr(current_time, 'timestamp') else current_time
        return df[df.index <= ts]
    ct = pd.Timestamp(current_time)
    if ct.tzinfo is not None and (not hasattr(df.index, 'tz') or df.index.tz is None):
        ct = ct.tz_localize(None)
    return df[df.index <= ct]

f4 = 0
# H4 (gate1 lit les 20 dernieres) et M5 (gate3 lit les 21 dernieres)
for frame, name, tail in ((df_h4, 'H4', 25), (df_m5, 'M5', 25)):
    nn = len(frame)
    for i in rng.choice(np.arange(1500, nn), size=60, replace=False):
        p = frame.iloc[:i+1]
        ct = p.index[-1]
        a = sasha._safe_filter_by_time(p, ct)
        b = _safe_filter_ref(p, ct)
        # les appelants ne lisent que la queue -> comparer les 25 dernieres lignes
        if not a.tail(tail).equals(b.tail(tail)) or len(a) != min(len(b), 1000 if len(p) > 1000 else len(p)):
            # len(a) differe forcement si tronque ; ce qui compte = queue identique
            if not a.tail(tail).equals(b.tail(tail)):
                f4 += 1
                if f4 <= 4:
                    print(f'  MISMATCH {name} i={i}: tail new={len(a)} ref={len(b)}')
print('  OK' if f4 == 0 else f'  {f4} mismatches')
fails += f4

print(f'\nTOTAL: {fails} mismatches')
print('EQUIVALENCE 3 STRATEGIES OK' if fails == 0 else 'EQUIVALENCE FAILED')
