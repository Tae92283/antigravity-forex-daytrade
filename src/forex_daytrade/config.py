"""Configuration loader for antigravity-forex-daytrade."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field


class PluginSettings(BaseModel):
    data_dir: str = "data"
    magic_number: int = 260841
    comment_prefix: str = "AGY_SCALP"


class ExecutionSettings(BaseModel):
    mode: Literal["dry_run", "manual_confirm", "auto_execute"] = "dry_run"
    approval_ttl_seconds: int = 300
    slippage_points: int = 20


class MT5Settings(BaseModel):
    adapter: Literal["direct", "http_bridge", "mock"] = "mock"
    bridge_url: str = "http://127.0.0.1:8765"
    bridge_token: str = ""
    login: int | None = None
    password: str = ""
    server: str = ""
    terminal_path: str = ""
    symbols: list[str] = Field(default_factory=lambda: ["XAUUSD"])
    symbol_overrides: dict[str, str] = Field(default_factory=dict)
    symbol_aliases: dict[str, list[str]] = Field(
        default_factory=lambda: {
            "XAUUSD": [
                "XAUUSD",
                "XAUUSDm",
                "XAUUSD.c",
                "XAUUSD.raw",
                "XAUUSD.pro",
                "XAUUSDmicro",
                "GOLD",
                "GOLDm",
            ]
        }
    )


class StrategySettings(BaseModel):
    htf_timeframe: str = "M15"
    ltf_timeframe: str = "M5"
    micro_timeframe: str = "M1"
    htf_bars: int = 160
    ltf_bars: int = 120
    micro_bars: int = 60
    swing_lookback: int = 4
    zone_atr_multiplier: float = 0.35
    zone_proximity_atr: float = 0.90
    retest_tolerance_atr: float = 0.45
    min_wick_body_ratio: float = 1.6
    sl_atr_buffer: float = 0.25
    min_sl_points: int = 80
    max_sl_points: int = 600
    tp1_r_multiple: float = 1.0
    tp2_r_multiple: float = 2.0
    min_rr_ratio: float = 1.5


class KillzoneWindow(BaseModel):
    name: str
    start: str  # HH:MM
    end: str  # HH:MM


class TimeRange(BaseModel):
    start: str
    end: str


class TimeFilterSettings(BaseModel):
    timezone: str = "Asia/Bangkok"
    killzones: list[KillzoneWindow] = Field(
        default_factory=lambda: [
            KillzoneWindow(name="London_Killzone", start="14:00", end="17:30"),
            KillzoneWindow(name="NY_Overlap_Killzone", start="19:00", end="23:30"),
        ]
    )
    rollover_blackout: TimeRange = Field(
        default_factory=lambda: TimeRange(start="03:00", end="06:00")
    )
    friday_cutoff: str = "22:30"
    allow_weekends: bool = False


class NewsSettings(BaseModel):
    calendar_url: str = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
    currencies: list[str] = Field(default_factory=lambda: ["USD"])
    high_impact_blackout_before_min: int = 30
    high_impact_blackout_after_min: int = 30
    medium_impact_blackout_before_min: int = 15
    medium_impact_blackout_after_min: int = 15
    calendar_cache_seconds: int = 900
    rss_feeds: list[str] = Field(
        default_factory=lambda: [
            "https://www.forexlive.com/feed/news",
            "https://www.fxstreet.com/rss/news",
            "https://www.kitco.com/rss/KitcoNews.xml",
        ]
    )
    headline_keywords: list[str] = Field(
        default_factory=lambda: [
            "gold",
            "xau",
            "fed",
            "powell",
            "fomc",
            "cpi",
            "nfp",
            "payroll",
            "inflation",
            "treasury",
            "yield",
            "dollar",
            "usd",
            "tariff",
            "war",
            "missile",
            "israel",
            "iran",
            "ukraine",
            "geopolit",
            "central bank",
            "rate cut",
            "rate hike",
        ]
    )
    headline_lookback_hours: int = 6
    max_headlines: int = 5


class RiskSettings(BaseModel):
    risk_per_trade_pct: float = 0.5
    max_daily_loss_pct: float = 2.5
    max_consecutive_losses: int = 3
    max_open_positions_per_symbol: int = 1
    max_total_open_positions: int = 2
    max_spread_points: dict[str, int] = Field(
        default_factory=lambda: {"XAUUSD": 30, "DEFAULT": 25}
    )

    def max_spread_for(self, canonical_symbol: str) -> int:
        return self.max_spread_points.get(
            canonical_symbol.upper(),
            self.max_spread_points.get("DEFAULT", 25),
        )


class ExitManagementSettings(BaseModel):
    partial_tp_enabled: bool = True
    partial_tp_at_r: float = 1.0
    partial_close_fraction: float = 0.5
    move_sl_to_be_after_partial: bool = True
    be_buffer_points: int = 5
    pre_news_protect_minutes: int = 15
    pre_news_action: Literal["move_be_or_close", "move_be_only", "close_all"] = (
        "move_be_or_close"
    )


class AlertSettings(BaseModel):
    telegram_enabled: bool = True
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    attach_chart_png: bool = True
    include_approve_buttons: bool = True
    dedup_window_minutes: int = 15


class GuardianSettings(BaseModel):
    poll_interval_seconds: int = 3
    telegram_poll_seconds: int = 2
    local_auto_scan_enabled: bool = False
    local_scan_interval_seconds: int = 60


class AppConfig(BaseModel):
    plugin: PluginSettings = Field(default_factory=PluginSettings)
    execution: ExecutionSettings = Field(default_factory=ExecutionSettings)
    mt5: MT5Settings = Field(default_factory=MT5Settings)
    strategy: StrategySettings = Field(default_factory=StrategySettings)
    time_filter: TimeFilterSettings = Field(default_factory=TimeFilterSettings)
    news: NewsSettings = Field(default_factory=NewsSettings)
    risk: RiskSettings = Field(default_factory=RiskSettings)
    exit_management: ExitManagementSettings = Field(
        default_factory=ExitManagementSettings
    )
    alerts: AlertSettings = Field(default_factory=AlertSettings)
    guardian: GuardianSettings = Field(default_factory=GuardianSettings)

    @property
    def resolved_data_dir(self) -> Path:
        """Resolve persistent data directory, preferring Antigravity PLUGIN_DATA."""
        env_data = os.getenv("FOREX_DAYTRADE_DATA_DIR") or os.getenv("PLUGIN_DATA")
        if env_data:
            path = Path(env_data)
        else:
            path = Path(self.plugin.data_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def kill_switch_file(self) -> Path:
        return self.resolved_data_dir / "kill_switch.json"

    @property
    def db_path(self) -> Path:
        return self.resolved_data_dir / "trading.db"

    @property
    def charts_dir(self) -> Path:
        p = self.resolved_data_dir / "charts"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def journal_dir(self) -> Path:
        p = self.resolved_data_dir / "journal"
        p.mkdir(parents=True, exist_ok=True)
        return p


def _find_default_config_path() -> Path | None:
    env_path = os.getenv("FOREX_DAYTRADE_CONFIG")
    if env_path:
        p = Path(env_path)
        if p.exists():
            return p

    candidates = [
        Path.cwd() / "config.yaml",
        Path(__file__).resolve().parents[2] / "config.yaml",
        Path(__file__).resolve().parents[2] / "config.example.yaml",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def load_config(config_path: str | Path | None = None) -> AppConfig:
    """Load configuration from YAML and apply environment variable overrides."""
    load_dotenv(override=False)

    raw: dict = {}
    target = Path(config_path) if config_path else _find_default_config_path()
    if target and target.exists():
        with target.open("r", encoding="utf-8") as fh:
            loaded = yaml.safe_load(fh)
            if isinstance(loaded, dict):
                raw = loaded

    cfg = AppConfig.model_validate(raw)

    # Apply environment overrides for credentials & deployment flags
    if env_adapter := os.getenv("MT5_ADAPTER"):
        if env_adapter in ("direct", "http_bridge", "mock"):
            cfg.mt5.adapter = env_adapter  # type: ignore[assignment]
    if env_mode := os.getenv("FOREX_EXECUTION_MODE"):
        if env_mode in ("dry_run", "manual_confirm", "auto_execute"):
            cfg.execution.mode = env_mode  # type: ignore[assignment]
    if env_login := os.getenv("MT5_LOGIN"):
        if env_login.strip().isdigit():
            cfg.mt5.login = int(env_login.strip())
    if env_pass := os.getenv("MT5_PASSWORD"):
        cfg.mt5.password = env_pass
    if env_server := os.getenv("MT5_SERVER"):
        cfg.mt5.server = env_server
    if env_path := os.getenv("MT5_PATH"):
        cfg.mt5.terminal_path = env_path
    if env_bridge_url := os.getenv("MT5_BRIDGE_URL"):
        cfg.mt5.bridge_url = env_bridge_url
    if env_bridge_token := os.getenv("MT5_BRIDGE_TOKEN"):
        cfg.mt5.bridge_token = env_bridge_token
    if env_tg_token := os.getenv("TELEGRAM_BOT_TOKEN"):
        cfg.alerts.telegram_bot_token = env_tg_token
    if env_tg_chat := os.getenv("TELEGRAM_CHAT_ID"):
        cfg.alerts.telegram_chat_id = env_tg_chat

    return cfg
