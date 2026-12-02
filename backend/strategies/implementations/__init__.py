"""
Import all strategy implementations to register them.
"""
from .moving_average_strategy import MovingAverageStrategy
from .rsi_strategy import RSIStrategy
from .smc_ict_strategy import (
    SMCICTLiquidityStrategy,
    SMCICTStrategy,
    SMCICTBoostStrategy,
    SMCICTBestStrategy
)
from .volume_profile_strategy import VolumeProfileStrategy
from .trend_breakout_d1_strategy import TrendBreakoutD1Strategy
from .london_breakout_xau_strategy import LondonBreakoutXauStrategy
from .ichimoku_xau_h1_strategy import IchimokuXauH1Strategy
from .research_rules_strategy import ResearchRuleStrategy
from .trading_sasha_strategy import TradingSashaStrategy
from .tjr_strategy import TJRStrategy
from .triple_rsi_strategy import TripleRSIMeanReversionStrategy
from .juan_swing_fib_strategy import JuanSwingFibStrategy
from .pepijn_pyramid_strategy import PepijnPyramidStrategy
from .paul_cot_strategy import PaulCOTStrategy
from .choon_scalp_strategy import ChoonScalpStrategy
from .macro_news_sniper_strategy import MacroNewsSniperStrategy
# New quantitative strategies
from .stat_arb_strategy import StatisticalArbitrageStrategy
from .momentum_cross_asset_strategy import MomentumCrossAssetStrategy
from .gamma_scalping_strategy import BBSqueezeScalpingStrategy
# New high-edge strategies
from .asian_range_strategy import AsianRangeBreakoutStrategy
from .ema_pullback_strategy import EMAPullbackTrendStrategy
from .killzone_ob_strategy import KillzoneOrderBlockStrategy
# Leaderboard-grade strategies
from .silver_bullet_strategy import ICTSilverBulletStrategy
from .orb_strategy import ORBLondonOpenStrategy
from .liquidity_sweep_strategy import LiquiditySweepReversalStrategy
from .vwap_reversal_strategy import VWAPInstitutionalReversalStrategy
# Quantum Wave + RF Regime strategy
from .qnn_regime_strategy import QNNRegimeStrategy
from .ict_killzone_judas_strategy import ICTKillzoneJudasStrategy
from .trend_rsi_pullback_strategy import TrendRSIPullbackStrategy

__all__ = [
    "MovingAverageStrategy",
    "RSIStrategy",
    "SMCICTLiquidityStrategy",
    "SMCICTStrategy",
    "SMCICTBoostStrategy",
    "SMCICTBestStrategy",
    "VolumeProfileStrategy",
    "TradingSashaStrategy",
    "TJRStrategy",
    "TripleRSIMeanReversionStrategy",
    "JuanSwingFibStrategy",
    "PepijnPyramidStrategy",
    "PaulCOTStrategy",
    "ChoonScalpStrategy",
    "MacroNewsSniperStrategy",
    "StatisticalArbitrageStrategy",
    "MomentumCrossAssetStrategy",
    "BBSqueezeScalpingStrategy",
    "AsianRangeBreakoutStrategy",
    "EMAPullbackTrendStrategy",
    "KillzoneOrderBlockStrategy",
    "ICTSilverBulletStrategy",
    "ORBLondonOpenStrategy",
    "LiquiditySweepReversalStrategy",
    "VWAPInstitutionalReversalStrategy",
    "QNNRegimeStrategy",
    "ICTKillzoneJudasStrategy",
    "TrendRSIPullbackStrategy",
    "TrendBreakoutD1Strategy",
    "LondonBreakoutXauStrategy",
    "IchimokuXauH1Strategy",
    "ResearchRuleStrategy",
]

# strategy_lab CHALOM copies: a strategy's file copied with the setting the lab validated on one symbol, registered as
# NAME_CHALOM_SYMBOL. A broken copy is logged and skipped: it must not take the bot's own strategies down with it.
import importlib as _importlib
import logging as _logging
import pkgutil as _pkgutil

for _info in _pkgutil.iter_modules(__path__):
    if "_chalom_" in _info.name:
        try:
            _importlib.import_module(f"{__name__}.{_info.name}")
        except Exception as _exc:
            _logging.getLogger("strategies").error(f"CHALOM copy {_info.name} not loaded: {_exc!r}")
