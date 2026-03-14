"""
Centralized configuration management for the trading bot.
Loads environment variables and provides typed configuration objects.
"""
from pathlib import Path
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict
from functools import lru_cache
import os
from dotenv import load_dotenv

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
    live_trading_enabled: bool = False
    position_sync_interval: float = 15.0
    
    # Risk Management
    default_risk_per_trade: float = 0.5  # 0.5%
    max_positions: int = 3
    max_correlation: float = 0.7
    
    # API Configuration
    api_prefix: str = "/api"
    bridge_url: str = "http://localhost:5000"
    bridge_timeout: int = 5
    
    # Logging
    log_level: str = "INFO"
    log_file: Optional[str] = None


@lru_cache()
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
