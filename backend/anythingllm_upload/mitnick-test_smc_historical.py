"""
Test SMC_ICT_BEST scoring sur donnees historiques reelles (HISTDATA)
"""
import sys
import os
import zipfile
import numpy as np
import pandas as pd
from datetime import datetime, timedelta
from pathlib import Path

# Fix encoding
os.environ['PYTHONIOENCODING'] = 'utf-8'
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

sys.path.insert(0, '.')

from smc_ict_best_strategy import SMC_ICT_BestStrategy, TrendDirection, PO3Phase
import mt5_indicators

# Chemin vers les donnees
DATA_DIR = Path(__file__).parent.parent / "backtest data"


def load_histdata_zip(zip_path: Path) -> pd.DataFrame:
    """Charge un fichier HISTDATA zip et retourne un DataFrame M1"""
    try:
        with zipfile.ZipFile(zip_path, 'r') as z:
            csv_files = [f for f in z.namelist() if f.endswith('.csv') or f.endswith('.txt')]
            if not csv_files:
                return None
            
            with z.open(csv_files[0]) as f:
                content = f.read().decode('utf-8')
                lines = content.strip().split('\n')
                
                data = []
                for line in lines:
                    if ';' in line:
                        parts = line.split(';')
                    else:
                        parts = line.split(',')
                    
                    if len(parts) >= 5:
                        try:
                            dt_str = parts[0].strip()
                            if ' ' in dt_str:
                                dt = datetime.strptime(dt_str, '%Y%m%d %H%M%S')
                            else:
                                dt = datetime.strptime(dt_str, '%Y%m%d%H%M%S')
                            
                            data.append({
                                'time': dt,
                                'open': float(parts[1]),
                                'high': float(parts[2]),
                                'low': float(parts[3]),
                                'close': float(parts[4]),
                                'tick_volume': float(parts[5]) if len(parts) > 5 else 100
                            })
                        except:
                            continue
                
                if data:
                    df = pd.DataFrame(data)
                    df = df.sort_values('time').reset_index(drop=True)
                    return df
    except Exception as e:
        print(f"Erreur chargement {zip_path}: {e}")
    return None


def resample_to_timeframe(df_m1: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """Resample M1 data to higher timeframe"""
    df = df_m1.copy()
    df.set_index('time', inplace=True)
    
    tf_map = {
        'M5': '5T',
        'M15': '15T',
        'H1': '1H',
        'H4': '4H',
        'D1': '1D'
    }
    
    resampled = df.resample(tf_map[timeframe]).agg({
        'open': 'first',
        'high': 'max',
        'low': 'min',
        'close': 'last',
        'tick_volume': 'sum'
    }).dropna()
    
    resampled.reset_index(inplace=True)
    return resampled


def calculate_indicators_for_df(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """Calcule les indicateurs SMC/ICT pour un DataFrame"""
    # Convertir en format numpy pour les fonctions d'indicateurs
    rates = df.to_records(index=False)
    
    # MA Fast (9)
    ma_fast = np.full(len(df), np.nan)
    for i in range(9, len(df)):
        ma_fast[i] = df.iloc[i-9:i]['close'].mean()
    df['ma_fast'] = ma_fast
    
    # MA Slow (21)
    ma_slow = np.full(len(df), np.nan)
    for i in range(21, len(df)):
        ma_slow[i] = df.iloc[i-21:i]['close'].mean()
    df['ma_slow'] = ma_slow
    
    # ATR (14)
    atr = np.full(len(df), np.nan)
    for i in range(14, len(df)):
        tr_values = []
        for j in range(i-14, i):
            high = df.iloc[j]['high']
            low = df.iloc[j]['low']
            prev_close = df.iloc[j-1]['close'] if j > 0 else df.iloc[j]['open']
            tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
            tr_values.append(tr)
        atr[i] = np.mean(tr_values)
    df['atr'] = atr
    
    # FVG (Fair Value Gaps)
    fvg_bullish_upper = np.full(len(df), 0.0)
    fvg_bullish_lower = np.full(len(df), 0.0)
    fvg_bearish_upper = np.full(len(df), 0.0)
    fvg_bearish_lower = np.full(len(df), 0.0)
    
    last_bull_upper, last_bull_lower = 0.0, 0.0
    last_bear_upper, last_bear_lower = 0.0, 0.0
    
    for i in range(2, len(df)):
        # Bullish FVG
        if df.iloc[i]['low'] > df.iloc[i-2]['high']:
            last_bull_lower = df.iloc[i-2]['high']
            last_bull_upper = df.iloc[i]['low']
        
        # Bearish FVG
        if df.iloc[i]['high'] < df.iloc[i-2]['low']:
            last_bear_upper = df.iloc[i-2]['low']
            last_bear_lower = df.iloc[i]['high']
        
        fvg_bullish_upper[i] = last_bull_upper
        fvg_bullish_lower[i] = last_bull_lower
        fvg_bearish_upper[i] = last_bear_upper
        fvg_bearish_lower[i] = last_bear_lower
    
    df['fvg_bullish_upper'] = fvg_bullish_upper
    df['fvg_bullish_lower'] = fvg_bullish_lower
    df['fvg_bearish_upper'] = fvg_bearish_upper
    df['fvg_bearish_lower'] = fvg_bearish_lower
    
    # Order Blocks
    ob_bullish_upper = np.full(len(df), 0.0)
    ob_bullish_lower = np.full(len(df), 0.0)
    ob_bearish_upper = np.full(len(df), 0.0)
    ob_bearish_lower = np.full(len(df), 0.0)
    
    last_ob_bull_upper, last_ob_bull_lower = 0.0, 0.0
    last_ob_bear_upper, last_ob_bear_lower = 0.0, 0.0
    
    for i in range(20, len(df)):
        # Bullish OB: derniere bougie bearish avant mouvement haussier
        for j in range(i-1, max(i-20, 0), -1):
            if df.iloc[j]['close'] < df.iloc[j]['open']:  # Bearish candle
                if j < i-1 and df.iloc[j+1]['close'] > df.iloc[j+1]['open']:
                    if df.iloc[i]['close'] > df.iloc[j]['high'] * 1.0005:
                        last_ob_bull_lower = df.iloc[j]['low']
                        last_ob_bull_upper = df.iloc[j]['high']
                        break
        
        # Bearish OB
        for j in range(i-1, max(i-20, 0), -1):
            if df.iloc[j]['close'] > df.iloc[j]['open']:  # Bullish candle
                if j < i-1 and df.iloc[j+1]['close'] < df.iloc[j+1]['open']:
                    if df.iloc[i]['close'] < df.iloc[j]['low'] * 0.9995:
                        last_ob_bear_upper = df.iloc[j]['high']
                        last_ob_bear_lower = df.iloc[j]['low']
                        break
        
        ob_bullish_upper[i] = last_ob_bull_upper
        ob_bullish_lower[i] = last_ob_bull_lower
        ob_bearish_upper[i] = last_ob_bear_upper
        ob_bearish_lower[i] = last_ob_bear_lower
    
    df['ob_bullish_upper'] = ob_bullish_upper
    df['ob_bullish_lower'] = ob_bullish_lower
    df['ob_bearish_upper'] = ob_bearish_upper
    df['ob_bearish_lower'] = ob_bearish_lower
    
    # Liquidity Zones
    liquidity_bullish = np.full(len(df), 0.0)
    liquidity_bearish = np.full(len(df), 0.0)
    
    for i in range(50, len(df)):
        window = df.iloc[i-50:i]
        liquidity_bullish[i] = window['low'].min()
        liquidity_bearish[i] = window['high'].max()
    
    df['liquidity_bullish'] = liquidity_bullish
    df['liquidity_bearish'] = liquidity_bearish
    
    # BOS / CHoCH (persistants)
    bos = np.full(len(df), 0.0)
    choch = np.full(len(df), 0.0)
    
    trend = 0
    last_swing_high = 0.0
    last_swing_low = float('inf')
    last_bos_signal, last_bos_bar = 0.0, -100
    last_choch_signal, last_choch_bar = 0.0, -100
    persistence = 10
    
    for i in range(6, len(df)):
        current_high = df.iloc[i]['high']
        current_low = df.iloc[i]['low']
        
        window_highs = df.iloc[max(0,i-3):i+1]['high'].values
        window_lows = df.iloc[max(0,i-3):i+1]['low'].values
        
        is_swing_high = current_high >= max(window_highs) * 0.9998
        is_swing_low = current_low <= min(window_lows) * 1.0002
        
        if is_swing_high and last_swing_high > 0:
            if current_high > last_swing_high * 1.0001:
                if trend >= 0:
                    last_bos_signal, last_bos_bar = 1.0, i
                else:
                    last_choch_signal, last_choch_bar = 1.0, i
                trend = 1
            last_swing_high = current_high
        
        if is_swing_low and last_swing_low < float('inf'):
            if current_low < last_swing_low * 0.9999:
                if trend <= 0:
                    last_bos_signal, last_bos_bar = -1.0, i
                else:
                    last_choch_signal, last_choch_bar = -1.0, i
                trend = -1
            last_swing_low = current_low
        
        bos[i] = last_bos_signal if i - last_bos_bar <= persistence else 0.0
        choch[i] = last_choch_signal if i - last_choch_bar <= persistence else 0.0
    
    df['bos'] = bos
    df['choch'] = choch
    
    return df


def test_on_historical_data():
    """Test le scoring SMC_ICT_BEST sur donnees historiques"""
    
    print("=" * 80)
    print("TEST SMC_ICT_BEST SUR DONNEES HISTORIQUES REELLES")
    print("=" * 80)
    
    strategy = SMC_ICT_BestStrategy()
    
    # Charger les donnees EURUSD 2024
    symbol = "EURUSD"
    zip_path = DATA_DIR / "EURUSD" / "HISTDATA_COM_ASCII_EURUSD_M12024.zip"
    
    print(f"\n[CHARGEMENT] {zip_path}...")
    
    if not zip_path.exists():
        print(f"[ERREUR] Fichier non trouve: {zip_path}")
        return
    
    df_m1 = load_histdata_zip(zip_path)
    if df_m1 is None or len(df_m1) == 0:
        print("[ERREUR] Impossible de charger les donnees")
        return
    
    print(f"[OK] {len(df_m1)} barres M1 chargees")
    print(f"    Periode: {df_m1.iloc[0]['time']} -> {df_m1.iloc[-1]['time']}")
    
    # Resampler vers M15, H4, M5
    print("\n[RESAMPLING] Conversion vers M15, H4, M5...")
    df_m15 = resample_to_timeframe(df_m1, 'M15')
    df_h4 = resample_to_timeframe(df_m1, 'H4')
    df_m5 = resample_to_timeframe(df_m1, 'M5')
    
    print(f"    M15: {len(df_m15)} barres")
    print(f"    H4 : {len(df_h4)} barres")
    print(f"    M5 : {len(df_m5)} barres")
    
    # Calculer les indicateurs
    print("\n[INDICATEURS] Calcul des indicateurs SMC/ICT...")
    df_m15 = calculate_indicators_for_df(df_m15, symbol)
    df_h4 = calculate_indicators_for_df(df_h4, symbol)
    df_m5 = calculate_indicators_for_df(df_m5, symbol)
    print("[OK] Indicateurs calcules")
    
    # Tester sur un echantillon de barres
    print("\n[TEST] Analyse des signaux sur 100 barres aleatoires...")
    
    test_indices = np.random.choice(range(200, len(df_m15)-100), size=100, replace=False)
    test_indices.sort()
    
    # Compteurs
    signals = {'BUY': 0, 'SELL': 0, 'HOLD': 0}
    detections = {key: 0 for key in strategy.WEIGHTS.keys()}
    total_bullish_score = 0
    total_bearish_score = 0
    high_confidence_signals = []
    
    for idx in test_indices:
        # Trouver l'index H4 et M5 correspondant
        m15_time = df_m15.iloc[idx]['time']
        
        h4_idx = len(df_h4[df_h4['time'] <= m15_time]) - 1
        m5_idx = len(df_m5[df_m5['time'] <= m15_time]) - 1
        
        if h4_idx < 50 or m5_idx < 50:
            continue
        
        # Obtenir le signal
        signal, confidence, details = strategy.get_signal(
            df_m15=df_m15,
            index_m15=idx,
            indicators_m15={},
            symbol=symbol,
            df_h4=df_h4.iloc[max(0,h4_idx-50):h4_idx+1].reset_index(drop=True),
            df_m5=df_m5.iloc[max(0,m5_idx-100):m5_idx+1].reset_index(drop=True)
        )
        
        signals[signal] += 1
        total_bullish_score += details.get('bullish_score', 0)
        total_bearish_score += details.get('bearish_score', 0)
        
        if signal != 'HOLD' and confidence >= 50:
            high_confidence_signals.append({
                'time': m15_time,
                'signal': signal,
                'confidence': confidence,
                'bullish_score': details.get('bullish_score', 0),
                'bearish_score': details.get('bearish_score', 0),
                'reasons': details.get('reasons', [])[:5]
            })
        
        # Analyser les composants detectes
        current = df_m15.iloc[idx]
        current_price = current['close']
        
        # Verifier chaque composant
        if current.get('bos', 0) != 0:
            detections['bos'] += 1
        if current.get('choch', 0) != 0:
            detections['choch'] += 1
        if current.get('ma_fast', 0) != current.get('ma_slow', 0):
            detections['ma_alignment'] += 1
        
        # FVG
        if current.get('fvg_bullish_lower', 0) > 0:
            if current['fvg_bullish_lower'] <= current_price <= current['fvg_bullish_upper']:
                detections['fvg'] += 1
        if current.get('fvg_bearish_upper', 0) > 0:
            if current['fvg_bearish_lower'] <= current_price <= current['fvg_bearish_upper']:
                detections['fvg'] += 1
        
        # Order Blocks
        if current.get('ob_bullish_lower', 0) > 0:
            if current['ob_bullish_lower'] * 0.995 <= current_price <= current['ob_bullish_upper'] * 1.005:
                detections['order_block'] += 1
        
        # EQH/EQL
        eqh_eql = strategy.detect_equal_highs_lows(df_m15, idx)
        if eqh_eql['eqh_detected']:
            detections['eqh'] += 1
        if eqh_eql['eql_detected']:
            detections['eql'] += 1
        
        # Liquidity Sweep
        sweep = strategy.detect_liquidity_sweep(df_m15, idx, eqh_eql.get('eqh_level'), eqh_eql.get('eql_level'))
        if sweep['buyside_sweep'] or sweep['sellside_sweep']:
            detections['liquidity_sweep'] += 1
        
        # Displacement
        disp = strategy.detect_displacement(df_m15, idx)
        if disp['bullish_displacement'] or disp['bearish_displacement']:
            detections['displacement'] += 1
    
    # =========================================================================
    # RAPPORT
    # =========================================================================
    
    print("\n" + "=" * 80)
    print("RESULTATS SUR DONNEES HISTORIQUES EURUSD 2024")
    print("=" * 80)
    
    print(f"\n[SIGNAUX] Distribution sur {len(test_indices)} barres:")
    print(f"    BUY  : {signals['BUY']:>3} ({signals['BUY']/len(test_indices)*100:.1f}%)")
    print(f"    SELL : {signals['SELL']:>3} ({signals['SELL']/len(test_indices)*100:.1f}%)")
    print(f"    HOLD : {signals['HOLD']:>3} ({signals['HOLD']/len(test_indices)*100:.1f}%)")
    
    print(f"\n[SCORES MOYENS]")
    print(f"    Score Bullish moyen: {total_bullish_score/len(test_indices):.1f} pts")
    print(f"    Score Bearish moyen: {total_bearish_score/len(test_indices):.1f} pts")
    print(f"    Seuil requis       : {strategy.MIN_CONFLUENCE} pts")
    
    print(f"\n[DETECTIONS] Composants detectes:")
    print("-" * 50)
    for key in sorted(detections.keys(), key=lambda x: -strategy.WEIGHTS.get(x, 0)):
        count = detections[key]
        weight = strategy.WEIGHTS.get(key, 0)
        pct = count / len(test_indices) * 100
        icon = "[OK]" if count > 0 else "[!!]"
        print(f"    {icon} {key:<25} : {count:>3} ({pct:>5.1f}%) - {weight} pts")
    
    detected = sum(1 for v in detections.values() if v > 0)
    print(f"\n    Composants actifs: {detected}/{len(detections)} ({detected/len(detections)*100:.1f}%)")
    
    if high_confidence_signals:
        print(f"\n[SIGNAUX HAUTE CONFIANCE] ({len(high_confidence_signals)} signaux)")
        print("-" * 70)
        for sig in high_confidence_signals[:10]:  # Top 10
            print(f"    {sig['time']} | {sig['signal']:>4} | Conf: {sig['confidence']:.0f}% | Bull: {sig['bullish_score']:.0f} | Bear: {sig['bearish_score']:.0f}")
            if sig['reasons']:
                print(f"        Raisons: {sig['reasons'][:3]}")
    
    print("\n" + "=" * 80)
    print("TEST TERMINE")
    print("=" * 80)


if __name__ == "__main__":
    test_on_historical_data()
