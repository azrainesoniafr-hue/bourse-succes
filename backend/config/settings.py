"""
Centralized configuration management for the trading bot.
Loads environment variables and provides typed configuration objects.
"""
import os
from functools import lru_cache
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

from config.research_rules import INFO as RESEARCH_RULES
from config.risk_config import SETTINGS_DEFAULT_RISK_PCT

ROOT_DIR = Path(__file__).parent.parent

# Load secrets.env from parent directory (if it exists)
# This allows local development to work without Docker
SECRETS_ENV = ROOT_DIR.parent / "secrets.env"
if SECRETS_ENV.exists():
    load_dotenv(SECRETS_ENV)
    print(f"[OK] Loaded credentials from {SECRETS_ENV}")


class Settings(BaseSettings):
    """Application configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file='.env',
        env_file_encoding='utf-8',
        case_sensitive=False,
        extra='ignore'
    )

    # Database
    mongodb_url: str = "mongodb://localhost:27017"
    mongodb_database: str = "msi_meta5_db"

    # Legacy aliases for compatibility
    @property
    def mongo_url(self) -> str:
        return self.mongodb_url

    @property
    def db_name(self) -> str:
        return self.mongodb_database

    # MT5 Credentials (optional, can be set via API)
    mt5_login: Optional[str] = None
    mt5_password: Optional[str] = None
    mt5_server: Optional[str] = None

    # Trading Configuration
    use_real_mt5: bool = False
    # Safe by default: no order, close or SL/TP change reaches MT5 unless DRY_RUN=false.
    dry_run: bool = True
    live_trading_enabled: bool = False
    position_sync_interval: float = 15.0
    allow_readonly_bridge_healthcheck: bool = False
    allow_mock_mt5: bool = False
    allow_mock_backtesting_data: bool = False
    allow_unvalidated_strategies: bool = False

    # Risk Management (B11: default centralized in config/risk_config.py — value unchanged)
    default_risk_per_trade: float = SETTINGS_DEFAULT_RISK_PCT  # 0.5%
    max_positions: int = 3
    max_correlation: float = 0.7

    # FTMO account. Limits left at None use the official figures for the type, see config/ftmo_rules.py.
    ftmo_account_type: str = "2-Step"     # owner, 2026-11-05: 2-Step
    ftmo_phase: str = "challenge"         # challenge | verification | funded
    ftmo_account_style: str = "standard"  # standard | swing
    ftmo_initial_capital: float = 10_000.0
    ftmo_daily_loss_pct: Optional[float] = None
    ftmo_max_loss_pct: Optional[float] = None
    ftmo_profit_target_pct: Optional[float] = None
    ftmo_daily_kill_fraction: float = 0.8   # stop new trades at 80 % of the daily limit
    ftmo_total_kill_fraction: float = 0.9   # and at 90 % of the total limit
    ftmo_stop_at_target: bool = True        # target and minimum days reached: stop opening risk
    # Comma-separated. Created and tested, but the live engine refuses them until removed from this list.
    live_disabled_strategies: str = ",".join(["TREND_BREAKOUT_D1", "LONDON_BREAKOUT_XAU", "ICHIMOKU_XAU_H1",
                                              *RESEARCH_RULES])   # the 22 research rules: paper only

    # API Configuration
    api_prefix: str = "/api"
    # Bridge URL: loads from BRIDGE_URL env (set by docker-compose.yml in Docker).
    # Fallback: host.docker.internal in Docker, localhost locally.
    bridge_url: str = "http://localhost:5000"
    bridge_timeout: int = 5
    cors_allowed_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # Telegram
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    enable_telegram_bot: bool = True

    # Logging
    log_level: str = "INFO"
    log_file: Optional[str] = None

    # AnythingLLM (post-trade analysis). It runs on the host, not inside the backend container.
    anythingllm_base_url: str = "http://host.docker.internal:3001"
    anythingllm_api_key: str = ""

    # NanoGPT (chart review requested from Telegram)
    nano_gpt_api_key: str = ""

    # AI regime pilot (ai_pilot/): an OpenAI-compatible API, set only in backend/.env. AI_PILOT_MODEL may list
    # several models, comma-separated: the next one is asked when the one before fails.
    ai_pilot_base_url: str = ""
    ai_pilot_api_key: str = ""
    ai_pilot_model: str = ""
    fred_api_key: str = ""

    @property
    def cors_origins(self) -> list[str]:
        origins = [origin.strip() for origin in self.cors_allowed_origins.split(",") if origin.strip()]
        return origins or ["http://localhost:3000"]

    @property
    def telegram_api_base(self) -> str:
        token = self.telegram_bot_token.strip()
        return f"https://api.telegram.org/bot{token}" if token else ""

    @property
    def telegram_notifications_enabled(self) -> bool:
        return bool(self.telegram_bot_token.strip() and self.telegram_chat_id.strip())

    @property
    def telegram_bot_enabled(self) -> bool:
        return bool(self.enable_telegram_bot and self.telegram_bot_token.strip())


@lru_cache()
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
