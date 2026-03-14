"""
Symbol Profiles - Paramètres optimisés par symbole
Chaque paire a des caractéristiques uniques qui nécessitent des paramètres différents
"""

SYMBOL_PROFILES = {
    'EURUSD': {
        'name': 'Euro/Dollar',
        'characteristics': 'Range-bound, faible volatilité',
        'optimal_timeframe': 'M15',
        
        # VP Settings
        'vp_lookback': 60,  # Plus long (range = besoin contexte large)
        'vp_buckets': 50,   # Plus de résolution
        'near_val_threshold': 0.5,  # Plus large (range = faux signaux si trop serré)
        'near_vah_threshold': 0.5,
        'near_poc_threshold': 0.4,
        
        # Delta Settings
        'delta_threshold': 500,  # Plus élevé (bcp de bruit en range)
        'delta_sustained_bars': 5,
        
        # Candle Patterns
        'good_body_ratio': 0.45,
        'strong_body_ratio': 0.65,  # Bougies très fortes seulement
        'wick_ratio': 1.3,
        
        # Risk Management
        'sl_atr_mult': 1.2,  # SL plus large (range = faux SL si serré)
        'tp_atr_mult': 2.5,  # R:R réduit mais réaliste
        
        # Sessions (heures UTC)
        'session_hours': [7, 8, 9, 13, 14, 15],
        
        # Setups Activés
        'setups_enabled': ['vp_of_confluence'],  # Setup 1 seulement
        'min_score': 9  # Très sélectif
    },
    
    'GBPUSD': {
        'name': 'Pound/Dollar',
        'characteristics': 'Trending, haute volatilité',
        'optimal_timeframe': 'M15',
        
        # VP Settings - plus permissifs pour plus de trades
        'vp_lookback': 80,
        'vp_buckets': 40,
        'near_val_threshold': 0.6,  # Augmenté
        'near_vah_threshold': 0.6,  # Augmenté
        'near_poc_threshold': 0.5,  # Augmenté
        
        # Delta Settings - seuil réduit
        'delta_threshold': 250,  # Réduit de 400 à 250
        'delta_sustained_bars': 3,
        
        # Candle Patterns
        'good_body_ratio': 0.35,  # Plus permissif
        'strong_body_ratio': 0.50,  # Plus permissif
        'wick_ratio': 1.2,
        
        # Risk Management
        'sl_atr_mult': 1.0,
        'tp_atr_mult': 5.0,  # R:R élevé
        
        # Sessions - plus larges
        'session_hours': [7, 8, 9, 10, 13, 14, 15, 16],
        
        # Setups
        'setups_enabled': ['vp_of_confluence', 'poc_rejection', 'delta_momentum'],
        'min_score': 6  # Réduit de 7 à 6
    },
    
    'USDJPY': {
        'name': 'Dollar/Yen',
        'characteristics': 'Interventions BoJ, moves erratiques',
        'optimal_timeframe': 'M15',
        
        # VP Settings
        'vp_lookback': 80,
        'vp_buckets': 40,
        'near_val_threshold': 0.6,  # Plus large (moves soudains)
        'near_vah_threshold': 0.6,
        'near_poc_threshold': 0.5,
        
        # Delta Settings
        'delta_threshold': 600,  # Très élevé (filtrer bruit)
        'delta_sustained_bars': 5,
        
        # Candle Patterns
        'good_body_ratio': 0.50,
        'strong_body_ratio': 0.70,  # Très strict
        'wick_ratio': 1.3,
        
        # Risk Management
        'sl_atr_mult': 1.5,  # SL très large (interventions)
        'tp_atr_mult': 2.0,  # R:R conservatif
        
        # Sessions
        'session_hours': [7, 8, 13, 14],  # Éviter Asian (interventions)
        
        # Setups
        'setups_enabled': ['vp_of_confluence'],  # Setup 1 uniquement
        'min_score': 9,
        
        # Filtre spécial
        'volatility_filter': True  # Skip si ATR > 1.5× moyenne
    },
    
    'XAUUSD': {
        'name': 'Gold',
        'characteristics': 'News-driven, gaps, haute volatilité',
        'optimal_timeframe': 'M15',
        
        # VP Settings
        'vp_lookback': 60,
        'vp_buckets': 30,
        'near_val_threshold': 1.0,  # Très large (gold volatil)
        'near_vah_threshold': 1.0,
        'near_poc_threshold': 0.8,
        
        # Delta Settings
        'delta_threshold': 800,  # Très élevé (bcp volume gold)
        'delta_sustained_bars': 3,
        
        # Candle Patterns
        'good_body_ratio': 0.50,
        'strong_body_ratio': 0.70,
        'wick_ratio': 1.2,
        
        # Risk Management
        'sl_atr_mult': 2.0,  # SL très large (gaps)
        'tp_atr_mult': 3.0,  # R:R réduit
        
        # Sessions
        'session_hours': [7, 8, 13, 14, 15],
        
        # Setups
        'setups_enabled': ['vp_of_confluence'],
        'min_score': 9,
        
        # Filtres spéciaux
        'gap_filter': True  # Skip si gap > 0.5× ATR
    },
    
    'GBPJPY': {
        'name': 'Pound/Yen',
        'characteristics': 'Très volatile, trending fort',
        'optimal_timeframe': 'M15',
        
        # VP Settings
        'vp_lookback': 80,
        'vp_buckets': 40,
        'near_val_threshold': 0.5,
        'near_vah_threshold': 0.5,
        'near_poc_threshold': 0.4,
        
        # Delta Settings
        'delta_threshold': 450,
        'delta_sustained_bars': 3,
        
        # Candle Patterns
        'good_body_ratio': 0.40,
        'strong_body_ratio': 0.60,
        'wick_ratio': 1.2,
        
        # Risk Management
        'sl_atr_mult': 1.2,  # SL moyen (volatilité élevée)
        'tp_atr_mult': 5.0,  # R:R élevé possible
        
        # Sessions
        'session_hours': [7, 8, 9, 13, 14, 15],
        
        # Setups
        'setups_enabled': ['vp_of_confluence', 'poc_rejection', 'delta_momentum'],
        'min_score': 7
    },
    
    'EURJPY': {
        'name': 'Euro/Yen',
        'characteristics': 'Faible liquidité, spreads élevés',
        'optimal_timeframe': 'M15',
        
        # VP Settings
        'vp_lookback': 80,
        'vp_buckets': 40,
        'near_val_threshold': 0.6,
        'near_vah_threshold': 0.6,
        'near_poc_threshold': 0.5,
        
        # Delta Settings
        'delta_threshold': 500,  # Élevé (compensate spreads)
        'delta_sustained_bars': 5,
        
        # Candle Patterns
        'good_body_ratio': 0.50,
        'strong_body_ratio': 0.70,  # Très strict
        'wick_ratio': 1.3,
        
        # Risk Management
        'sl_atr_mult': 1.3,
        'tp_atr_mult': 2.5,  # R:R modéré
        
        # Sessions
        'session_hours': [7, 8, 9],  # London SEULEMENT (liquidité max)
        
        # Setups
        'setups_enabled': ['vp_of_confluence'],  # Setup 1 uniquement
        'min_score': 9  # Très sélectif
    }
}


def get_profile(symbol: str) -> dict:
    """
    Récupère le profil d'un symbole avec fallback sur config par défaut
    """
    if symbol in SYMBOL_PROFILES:
        return SYMBOL_PROFILES[symbol]
    
    # Profil par défaut
    return {
        'name': symbol,
        'characteristics': 'Unknown',
        'optimal_timeframe': 'M15',
        'vp_lookback': 80,
        'vp_buckets': 40,
        'near_val_threshold': 0.6,
        'near_vah_threshold': 0.6,
        'near_poc_threshold': 0.5,
        'delta_threshold': 400,
        'delta_sustained_bars': 5,
        'good_body_ratio': 0.40,
        'strong_body_ratio': 0.55,
        'wick_ratio': 1.2,
        'sl_atr_mult': 1.0,
        'tp_atr_mult': 5.0,
        'session_hours': [7, 8, 9, 13, 14, 15, 16],
        'setups_enabled': ['vp_of_confluence'],
        'min_score': 8
    }
