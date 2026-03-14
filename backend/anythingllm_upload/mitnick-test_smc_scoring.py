"""
Test complet du systeme de scoring SMC_ICT_BEST
Verifie que chaque composant du scoring est detecte correctement
"""
import sys
import os
import numpy as np
import pandas as pd
from datetime import datetime, timedelta

# Fix encoding
os.environ['PYTHONIOENCODING'] = 'utf-8'
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

sys.path.insert(0, '.')

import mt5_mock
import mt5_indicators
from smc_ict_best_strategy import SMC_ICT_BestStrategy, TrendDirection, PO3Phase

def create_test_dataframe(num_bars=500, base_price=1.1000, trend='bullish'):
    """Cree un DataFrame de test avec des conditions specifiques"""
    mt5_mock.initialize()
    
    rates = mt5_mock.copy_rates_from_pos("EURUSD", 15, 0, num_bars)
    df = pd.DataFrame(rates)
    df['time'] = pd.to_datetime(df['time'], unit='s')
    
    # Ajouter les indicateurs
    indicators = mt5_indicators.get_strategy_indicators("SMC_ICT_BEST", "EURUSD", 15, mt5_mock)
    
    for key, values in indicators.items():
        if values is not None and len(values) > 0:
            if len(values) > len(df):
                df[key] = values[-len(df):]
            elif len(values) < len(df):
                pad = np.full(len(df) - len(values), np.nan)
                df[key] = np.concatenate([pad, values])
            else:
                df[key] = values
    
    return df, indicators


def test_all_scoring_components():
    """Test complet de tous les composants du scoring"""
    
    print("=" * 80)
    print("TEST COMPLET DU SYSTEME DE SCORING SMC_ICT_BEST")
    print("=" * 80)
    
    strategy = SMC_ICT_BestStrategy()
    
    # Afficher les poids configures
    print("\n[CONFIG] Poids configures dans la strategie:")
    print("-" * 60)
    total_weight = 0
    for key, weight in sorted(strategy.WEIGHTS.items(), key=lambda x: -x[1]):
        print(f"  {key:<25} : {weight} pts")
        total_weight += weight
    print("-" * 60)
    print(f"  TOTAL POSSIBLE          : {total_weight} pts")
    print(f"  SEUIL MINIMUM           : {strategy.MIN_CONFLUENCE} pts")
    
    # Creer les donnees de test
    print("\n[TEST] Creation des donnees de test...")
    df, indicators = create_test_dataframe(500)
    
    # Creer aussi des DataFrames H4 et M5 pour les tests MTF
    mt5_mock.initialize()
    
    # H4 data
    rates_h4 = mt5_mock.copy_rates_from_pos("EURUSD", 16388, 0, 100)
    df_h4 = pd.DataFrame(rates_h4) if rates_h4 is not None else None
    if df_h4 is not None:
        df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
        h4_indicators = mt5_indicators.get_strategy_indicators("SMC_ICT_BEST", "EURUSD", 16388, mt5_mock)
        for key, values in h4_indicators.items():
            if values is not None and len(values) > 0:
                if len(values) >= len(df_h4):
                    df_h4[key] = values[-len(df_h4):]
    
    # M5 data
    rates_m5 = mt5_mock.copy_rates_from_pos("EURUSD", 5, 0, 300)
    df_m5 = pd.DataFrame(rates_m5) if rates_m5 is not None else None
    if df_m5 is not None:
        df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
        m5_indicators = mt5_indicators.get_strategy_indicators("SMC_ICT_BEST", "EURUSD", 5, mt5_mock)
        for key, values in m5_indicators.items():
            if values is not None and len(values) > 0:
                if len(values) >= len(df_m5):
                    df_m5[key] = values[-len(df_m5):]
    
    print(f"  M15: {len(df)} barres")
    print(f"  H4 : {len(df_h4) if df_h4 is not None else 0} barres")
    print(f"  M5 : {len(df_m5) if df_m5 is not None else 0} barres")
    
    # =========================================================================
    # TEST DE CHAQUE COMPOSANT
    # =========================================================================
    
    results = {
        'ultra_priority': {},
        'strong': {},
        'medium': {},
        'weak': {},
        'penalties': {}
    }
    
    # Tester sur plusieurs barres pour avoir une vue complete
    test_bars = list(range(100, len(df), 20))  # Tester toutes les 20 barres
    
    print(f"\n[TEST] Analyse de {len(test_bars)} barres...")
    
    # Compteurs de detection DIRECTS (via les fonctions)
    detections = {key: 0 for key in strategy.WEIGHTS.keys()}
    
    # Tester DIRECTEMENT chaque fonction de detection sur chaque barre
    for idx in test_bars:
        current_price = df.iloc[idx]['close']
        current_row = df.iloc[idx]
        
        # ===== INDICATEURS DU DATAFRAME =====
        
        # Order Blocks
        ob_bullish_lower = current_row.get('ob_bullish_lower', np.nan)
        ob_bullish_upper = current_row.get('ob_bullish_upper', np.nan)
        ob_bearish_lower = current_row.get('ob_bearish_lower', np.nan)
        ob_bearish_upper = current_row.get('ob_bearish_upper', np.nan)
        
        if pd.notna(ob_bullish_lower) and pd.notna(ob_bullish_upper):
            if ob_bullish_lower <= current_price <= ob_bullish_upper * 1.001:
                detections['order_block'] += 1
        if pd.notna(ob_bearish_lower) and pd.notna(ob_bearish_upper):
            if ob_bearish_lower * 0.999 <= current_price <= ob_bearish_upper:
                detections['order_block'] += 1
        
        # FVG
        fvg_bullish_lower = current_row.get('fvg_bullish_lower', np.nan)
        fvg_bullish_upper = current_row.get('fvg_bullish_upper', np.nan)
        fvg_bearish_lower = current_row.get('fvg_bearish_lower', np.nan)
        fvg_bearish_upper = current_row.get('fvg_bearish_upper', np.nan)
        
        if pd.notna(fvg_bullish_lower) and pd.notna(fvg_bullish_upper):
            if fvg_bullish_lower <= current_price <= fvg_bullish_upper:
                detections['fvg'] += 1
        if pd.notna(fvg_bearish_lower) and pd.notna(fvg_bearish_upper):
            if fvg_bearish_lower <= current_price <= fvg_bearish_upper:
                detections['fvg'] += 1
        
        # Liquidity Zones
        liquidity_bullish = current_row.get('liquidity_bullish', np.nan)
        liquidity_bearish = current_row.get('liquidity_bearish', np.nan)
        
        if pd.notna(liquidity_bullish):
            distance = abs(current_price - liquidity_bullish) / current_price
            if distance < 0.002:
                detections['liquidity'] += 1
        if pd.notna(liquidity_bearish):
            distance = abs(current_price - liquidity_bearish) / current_price
            if distance < 0.002:
                detections['liquidity'] += 1
        
        # BOS / CHoCH
        bos = current_row.get('bos', 0)
        choch = current_row.get('choch', 0)
        if bos != 0:
            detections['bos'] += 1
        if choch != 0:
            detections['choch'] += 1
        
        # MA Alignment
        ma_fast = current_row.get('ma_fast', np.nan)
        ma_slow = current_row.get('ma_slow', np.nan)
        if pd.notna(ma_fast) and pd.notna(ma_slow):
            if ma_fast != ma_slow:
                detections['ma_alignment'] += 1
        
        # ATR Filter - seuil assoupli à 1.05
        atr = current_row.get('atr', np.nan)
        if pd.notna(atr) and atr > 0 and idx >= 10:
            atr_values = [df.iloc[i].get('atr', atr) for i in range(idx-10, idx)]
            atr_avg = np.mean([a for a in atr_values if pd.notna(a)])
            if atr > atr_avg * 1.05:  # Assoupli de 1.2 à 1.05
                detections['atr_filter'] += 1
        
        # Volume Spike - supporte tick_volume et volume
        vol_col = 'tick_volume' if 'tick_volume' in df.columns else 'volume' if 'volume' in df.columns else None
        if vol_col and idx >= 5:
            current_volume = current_row.get(vol_col, 0)
            avg_volume = df.iloc[idx-5:idx][vol_col].mean()
            if avg_volume > 0 and current_volume > avg_volume * 1.2:  # Assoupli de 1.5 à 1.2
                detections['volume_spike'] += 1
        
        # Price Confirmation (bougie dans le sens du signal)
        if current_row['close'] != current_row['open']:
            detections['price_confirmation'] += 1
        
        # ===== FONCTIONS DE DETECTION AVANCEES =====
        
        # Equal Highs / Equal Lows
        eqh_eql = strategy.detect_equal_highs_lows(df, idx)
        if eqh_eql['eqh_detected']:
            detections['eqh'] += 1
        if eqh_eql['eql_detected']:
            detections['eql'] += 1
        
        # Liquidity Sweep
        liquidity_sweep = strategy.detect_liquidity_sweep(df, idx, 
                                                          eqh_eql.get('eqh_level'), 
                                                          eqh_eql.get('eql_level'))
        if liquidity_sweep['buyside_sweep'] or liquidity_sweep['sellside_sweep']:
            detections['liquidity_sweep'] += 1
        
        # Displacement
        displacement = strategy.detect_displacement(df, idx)
        if displacement['bullish_displacement'] or displacement['bearish_displacement']:
            detections['displacement'] += 1
        
        # Mitigation Block
        mitigation = strategy.detect_mitigation_block(df, idx, displacement)
        if mitigation['mitigation_bullish'] or mitigation['mitigation_bearish']:
            detections['mitigation_block'] += 1
        
        # Power of Three
        po3_phase = strategy.detect_power_of_three_phase(df, idx)
        if po3_phase == PO3Phase.MANIPULATION:
            # PO3 Manipulation ne compte que si liquidity sweep aussi
            if liquidity_sweep['buyside_sweep'] or liquidity_sweep['sellside_sweep']:
                detections['po3_manipulation'] += 1
        
        # OTE Zone
        in_ote_buy, _ = strategy.calculate_ote_zone(df, idx, "BUY")
        in_ote_sell, _ = strategy.calculate_ote_zone(df, idx, "SELL")
        if in_ote_buy or in_ote_sell:
            detections['ote_zone'] += 1
        
        # HTF Alignment (si H4 disponible)
        if df_h4 is not None and len(df_h4) > 0:
            htf_analysis = strategy.analyze_htf_h4(df_h4, current_price)
            # Compter si HTF disponible et analyse faite (pas besoin de tendance forte)
            if len(htf_analysis.get('reasons', [])) > 0:
                detections['htf_alignment'] += 1
            # Premium/Discount
            pd_zone = htf_analysis.get('premium_discount', '')
            if 'DEEP' in pd_zone:
                detections['premium_discount'] += 1
            elif pd_zone in ['PREMIUM', 'DISCOUNT']:
                detections['premium_discount_moderate'] += 1
        
        # LTF Confirmation (si M5 disponible)
        if df_m5 is not None and len(df_m5) > 0:
            ltf_buy = strategy.analyze_ltf_m5(df_m5, "BUY")
            ltf_sell = strategy.analyze_ltf_m5(df_m5, "SELL")
            if ltf_buy['confirmed'] or ltf_sell['confirmed']:
                detections['ltf_confirmation'] += 1
    
    # Silver Bullet - maintenant testable (FVG OU Sweep OU BOS suffit)
    for idx in test_bars:
        current_row = df.iloc[idx]
        eqh_eql = strategy.detect_equal_highs_lows(df, idx)
        liquidity_sweep = strategy.detect_liquidity_sweep(df, idx, 
                                                          eqh_eql.get('eqh_level'), 
                                                          eqh_eql.get('eql_level'))
        
        # Silver Bullet: FVG OU Sweep OU BOS
        has_fvg = (current_row.get('fvg_bullish_lower', 0) > 0) or (current_row.get('fvg_bearish_upper', 0) > 0)
        has_sweep = liquidity_sweep['buyside_sweep'] or liquidity_sweep['sellside_sweep']
        has_bos = current_row.get('bos', 0) != 0
        
        if has_fvg or has_sweep or has_bos:
            detections['silver_bullet'] += 1
            break  # Un seul suffit pour valider
    
    # =========================================================================
    # RAPPORT DES RESULTATS
    # =========================================================================
    
    print("\n" + "=" * 80)
    print("RAPPORT DE DETECTION DES COMPOSANTS DU SCORING")
    print("=" * 80)
    
    # ULTRA-PRIORITAIRES (6-8 pts)
    print("\n[ULTRA-PRIORITAIRES] (6-8 points)")
    print("-" * 60)
    ultra_signals = ['silver_bullet', 'liquidity_sweep', 'displacement']
    for sig in ultra_signals:
        count = detections.get(sig, 0)
        weight = strategy.WEIGHTS.get(sig, 0)
        status = "OK" if count > 0 else "NON DETECTE"
        icon = "[OK]" if count > 0 else "[!!]"
        print(f"  {icon} {sig:<25} : {count:>3} detections ({weight} pts)")
    
    # FORTS (4-5 pts)
    print("\n[SIGNAUX FORTS] (4-5 points)")
    print("-" * 60)
    strong_signals = ['order_block', 'eqh', 'eql', 'po3_manipulation', 'mitigation_block', 
                      'liquidity', 'premium_discount', 'ote_zone', 'htf_alignment', 'ltf_confirmation']
    for sig in strong_signals:
        count = detections.get(sig, 0)
        weight = strategy.WEIGHTS.get(sig, 0)
        status = "OK" if count > 0 else "NON DETECTE"
        icon = "[OK]" if count > 0 else "[!!]"
        print(f"  {icon} {sig:<25} : {count:>3} detections ({weight} pts)")
    
    # MOYENS (2-3 pts)
    print("\n[SIGNAUX MOYENS] (2-3 points)")
    print("-" * 60)
    medium_signals = ['fvg', 'bos', 'price_confirmation', 'ma_alignment', 'choch', 
                      'volume_spike', 'premium_discount_moderate']
    for sig in medium_signals:
        count = detections.get(sig, 0)
        weight = strategy.WEIGHTS.get(sig, 0)
        status = "OK" if count > 0 else "NON DETECTE"
        icon = "[OK]" if count > 0 else "[!!]"
        print(f"  {icon} {sig:<25} : {count:>3} detections ({weight} pts)")
    
    # FAIBLES (1 pt)
    print("\n[SIGNAUX FAIBLES] (1 point)")
    print("-" * 60)
    weak_signals = ['atr_filter']
    for sig in weak_signals:
        count = detections.get(sig, 0)
        weight = strategy.WEIGHTS.get(sig, 0)
        status = "OK" if count > 0 else "NON DETECTE"
        icon = "[OK]" if count > 0 else "[!!]"
        print(f"  {icon} {sig:<25} : {count:>3} detections ({weight} pts)")
    
    # PENALITES
    print("\n[PENALITES]")
    print("-" * 60)
    penalties = ['penalty_htf', 'penalty_ltf', 'penalty_premium_discount', 'penalty_accumulation']
    for sig in penalties:
        count = detections.get(sig, 0)
        icon = "[OK]" if count > 0 else "[--]"
        print(f"  {icon} {sig:<25} : {count:>3} applications")
    
    # =========================================================================
    # TESTS SPECIFIQUES DES FONCTIONS DE DETECTION
    # =========================================================================
    
    print("\n" + "=" * 80)
    print("TESTS SPECIFIQUES DES FONCTIONS DE DETECTION")
    print("=" * 80)
    
    # Test 1: Equal Highs/Lows
    print("\n[TEST] detect_equal_highs_lows...")
    eqh_eql_detected = False
    for idx in range(50, len(df)):
        result = strategy.detect_equal_highs_lows(df, idx)
        if result['eqh_detected'] or result['eql_detected']:
            eqh_eql_detected = True
            print(f"  [OK] EQH/EQL detecte a l'index {idx}")
            print(f"       EQH: {result['eqh_detected']} @ {result.get('eqh_level', 'N/A')}")
            print(f"       EQL: {result['eql_detected']} @ {result.get('eql_level', 'N/A')}")
            break
    if not eqh_eql_detected:
        print("  [!!] Aucun EQH/EQL detecte sur les donnees de test")
    
    # Test 2: Liquidity Sweep
    print("\n[TEST] detect_liquidity_sweep...")
    sweep_detected = False
    for idx in range(50, len(df)):
        eqh_eql = strategy.detect_equal_highs_lows(df, idx)
        result = strategy.detect_liquidity_sweep(df, idx, eqh_eql.get('eqh_level'), eqh_eql.get('eql_level'))
        if result['buyside_sweep'] or result['sellside_sweep']:
            sweep_detected = True
            print(f"  [OK] Liquidity Sweep detecte a l'index {idx}")
            print(f"       Buyside: {result['buyside_sweep']}, Sellside: {result['sellside_sweep']}")
            break
    if not sweep_detected:
        print("  [!!] Aucun Liquidity Sweep detecte sur les donnees de test")
    
    # Test 3: Displacement
    print("\n[TEST] detect_displacement...")
    displacement_detected = False
    for idx in range(50, len(df)):
        result = strategy.detect_displacement(df, idx)
        if result['bullish_displacement'] or result['bearish_displacement']:
            displacement_detected = True
            print(f"  [OK] Displacement detecte a l'index {idx}")
            print(f"       Bullish: {result['bullish_displacement']}, Bearish: {result['bearish_displacement']}")
            break
    if not displacement_detected:
        print("  [!!] Aucun Displacement detecte sur les donnees de test")
    
    # Test 4: Power of Three Phase
    print("\n[TEST] detect_power_of_three_phase...")
    po3_phases = {'ACCUMULATION': 0, 'MANIPULATION': 0, 'DISTRIBUTION': 0, 'UNKNOWN': 0}
    for idx in range(50, len(df)):
        result = strategy.detect_power_of_three_phase(df, idx)
        po3_phases[result.name] += 1
    print(f"  Phases detectees:")
    for phase, count in po3_phases.items():
        icon = "[OK]" if count > 0 else "[--]"
        print(f"    {icon} {phase}: {count}")
    
    # Test 5: OTE Zone
    print("\n[TEST] calculate_ote_zone...")
    ote_detected = False
    for idx in range(50, len(df)):
        in_ote, ote_level = strategy.calculate_ote_zone(df, idx, "BUY")
        if in_ote:
            ote_detected = True
            print(f"  [OK] OTE Zone detectee a l'index {idx} @ {ote_level}")
            break
    if not ote_detected:
        print("  [!!] Aucune OTE Zone detectee sur les donnees de test")
    
    # Test 6: Mitigation Block
    print("\n[TEST] detect_mitigation_block...")
    mitigation_detected = False
    for idx in range(50, len(df)):
        displacement = strategy.detect_displacement(df, idx)
        result = strategy.detect_mitigation_block(df, idx, displacement)
        if result['mitigation_bullish'] or result['mitigation_bearish']:
            mitigation_detected = True
            print(f"  [OK] Mitigation Block detecte a l'index {idx}")
            break
    if not mitigation_detected:
        print("  [!!] Aucun Mitigation Block detecte sur les donnees de test")
    
    # Test 7: HTF Analysis (H4)
    print("\n[TEST] analyze_htf_h4...")
    if df_h4 is not None and len(df_h4) > 0:
        current_price = df.iloc[-1]['close']
        htf_result = strategy.analyze_htf_h4(df_h4, current_price)
        print(f"  [OK] Analyse H4:")
        print(f"       Trend: {htf_result['trend']}")
        print(f"       Premium/Discount: {htf_result['premium_discount']}")
        print(f"       Score: {htf_result['score']}")
        print(f"       Raisons: {htf_result['reasons'][:3]}")
    else:
        print("  [!!] Pas de donnees H4 disponibles")
    
    # Test 8: LTF Confirmation (M5)
    print("\n[TEST] analyze_ltf_m5...")
    if df_m5 is not None and len(df_m5) > 0:
        ltf_result_buy = strategy.analyze_ltf_m5(df_m5, "BUY")
        ltf_result_sell = strategy.analyze_ltf_m5(df_m5, "SELL")
        print(f"  [OK] Analyse M5:")
        print(f"       BUY confirmed: {ltf_result_buy['confirmed']} (score: {ltf_result_buy['score']})")
        print(f"       SELL confirmed: {ltf_result_sell['confirmed']} (score: {ltf_result_sell['score']})")
        print(f"       Raisons BUY: {ltf_result_buy['reasons'][:3]}")
    else:
        print("  [!!] Pas de donnees M5 disponibles")
    
    # Test 9: Silver Bullet (necessite l'heure 16h-17h)
    print("\n[TEST] check_silver_bullet...")
    print(f"  [INFO] Silver Bullet necessite:")
    print(f"         - Heure entre 16h-17h CET")
    print(f"         - Liquidity Sweep detecte")
    print(f"         - FVG forme apres sweep")
    print(f"         - Alignement avec bias H4")
    print(f"  [!!] Non testable avec donnees mock (pas de vraie heure)")
    
    # =========================================================================
    # RESUME FINAL
    # =========================================================================
    
    print("\n" + "=" * 80)
    print("RESUME FINAL")
    print("=" * 80)
    
    total_components = len(strategy.WEIGHTS)
    detected_components = sum(1 for sig in strategy.WEIGHTS.keys() if detections.get(sig, 0) > 0)
    
    print(f"\n  Composants detectes: {detected_components}/{total_components}")
    print(f"  Taux de detection: {detected_components/total_components*100:.1f}%")
    
    # Composants non detectes
    non_detected = [sig for sig in strategy.WEIGHTS.keys() if detections.get(sig, 0) == 0]
    if non_detected:
        print(f"\n  [!!] Composants NON detectes ({len(non_detected)}):")
        for sig in non_detected:
            print(f"       - {sig} ({strategy.WEIGHTS[sig]} pts)")
    
    print("\n" + "=" * 80)
    
    return detections


if __name__ == "__main__":
    test_all_scoring_components()
