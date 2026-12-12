//! Lot of a simulated trade: backend/backtesting/sizing.py `live_lots`, with the pieces it calls from
//! trading/risk_manager.py (MIN_SL_PIPS, fallback specs) and volatility_regime_filter.get_regime_multiplier.

use crate::costs::commission_per_lot;
use crate::indicators::{pairwise_sum, rolling_mean, true_range};
use crate::pyfloat;

fn normalised(symbol: &str) -> String {
    symbol.to_uppercase().replace(".CASH", "").replace(".SPOT", "")
}

/// `RiskManager._get_min_sl_pips` (its table's ".cash" keys never match the normalised name: kept as is).
pub fn min_sl_pips(symbol: &str) -> f64 {
    match normalised(symbol).as_str() {
        "EURUSD" | "GBPUSD" | "USDJPY" | "AUDUSD" | "NZDUSD" | "USDCAD" | "USDCHF" => 15.0,
        "EURJPY" | "AUDJPY" => 20.0,
        "GBPJPY" => 25.0,
        "XAUUSD" | "US30" | "US100" => 50.0,
        "XAGUSD" => 30.0,
        "USOIL" | "UKOIL" => 60.0,
        "BTCUSD" => 200.0,
        _ => 15.0, // DEFAULT_MIN_SL_PIPS
    }
}

/// Pip size of `RiskManager._get_fallback_specs` (third element).
pub fn fallback_pip_size(symbol: &str) -> f64 {
    let sym = normalised(symbol);
    match sym.as_str() {
        "EURUSD" | "GBPUSD" | "AUDUSD" | "NZDUSD" | "USDCAD" | "USDCHF" => 0.0001,
        "USDJPY" | "GBPJPY" | "EURJPY" | "AUDJPY" => 0.01,
        "XAUUSD" => 0.10,
        "XAGUSD" => 0.01,
        "US30" | "US100" | "BTCUSD" => 1.0,
        _ if sym.contains("JPY") => 0.01,
        _ if sym.contains("OIL") => 0.10,
        _ if sym.contains("XAU") => 0.10,
        _ if sym.contains("XAG") => 0.01,
        _ if sym.contains("US30") || sym.contains("US100") || sym.contains("US500") => 1.0,
        _ => 0.0001,
    }
}

/// `get_regime_multiplier(df_4h)`: 0.5 when H4 ATR(14) is over 1.5 times its 100-bar mean, 1.25 under 0.7.
pub fn regime_multiplier(high: &[f64], low: &[f64], close: &[f64]) -> f64 {
    if high.len() < 20 {
        return 1.0;
    }
    let atr = rolling_mean(&true_range(high, low, close), 14);
    let atr_current = *atr.last().unwrap();
    if atr_current.is_nan() {
        return 1.0;
    }
    let valid: Vec<f64> = atr.iter().copied().filter(|v| !v.is_nan()).collect();
    let lookback = valid.len().min(100);
    let tail = &valid[valid.len() - lookback..];
    let atr_mean = pairwise_sum(tail) / lookback as f64;
    if atr_mean < 1e-10 {
        return 1.0;
    }
    let ratio = atr_current / atr_mean;
    if ratio > 1.5 {
        0.50
    } else if ratio < 0.70 {
        1.25
    } else {
        1.00
    }
}

/// `live_lots`: lots that lose risk_usd at the stop, commission included; 0.0 when the minimum lot loses more.
/// `h4`: the H4 bars the strategy was handed (high, low, close), the filter reads the last 150.
pub fn live_lots(
    symbol: &str,
    entry: f64,
    stop: f64,
    risk_usd: f64,
    usd_per_price: f64,
    h4: Option<(&[f64], &[f64], &[f64])>,
) -> f64 {
    let floor = min_sl_pips(symbol) * fallback_pip_size(symbol);
    let per_lot = (entry - stop).abs().max(floor) * usd_per_price + commission_per_lot(symbol, entry);
    let mut lots = risk_usd / per_lot;
    if let Some((h, l, c)) = h4 {
        let from = h.len().saturating_sub(150);
        lots *= regime_multiplier(&h[from..], &l[from..], &c[from..]).min(1.0);
    }
    lots = 0.01f64.max((pyfloat::round(lots * 100.0, 8)).floor() / 100.0);
    if lots * per_lot <= risk_usd * (1.0 + 1e-6) { lots } else { 0.0 }
}
