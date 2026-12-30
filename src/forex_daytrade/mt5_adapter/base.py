"""Abstract MT5 adapter interface and canonical symbol auto-detection."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Literal

from forex_daytrade.config import AppConfig
from forex_daytrade.models import (
    AccountInfo,
    Candle,
    OrderResult,
    Position,
    SymbolInfo,
    TickInfo,
)


class MT5Adapter(ABC):
    """Unified interface across Direct MT5, HTTP Bridge, and Mock Simulator."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._symbol_cache: dict[str, str] = {}

    @abstractmethod
    def connect(self) -> bool:
        """Initialize connection to MT5 terminal or bridge."""

    @abstractmethod
    def is_connected(self) -> bool:
        """Return True if connection is healthy."""

    @abstractmethod
    def list_symbols(self) -> list[str]:
        """Return available broker symbol names."""

    @abstractmethod
    def get_symbol_info(self, symbol: str) -> SymbolInfo:
        """Return broker contract/tick/volume metadata for a resolved symbol."""

    @abstractmethod
    def get_tick(self, symbol: str) -> TickInfo:
        """Return latest bid/ask tick for a resolved symbol."""

    @abstractmethod
    def get_candles(self, symbol: str, timeframe: str, count: int) -> list[Candle]:
        """Return ordered OHLCV candles (oldest -> newest)."""

    @abstractmethod
    def get_account_info(self) -> AccountInfo:
        """Return live balance, equity, and free margin."""

    @abstractmethod
    def get_open_positions(
        self, symbol: str | None = None, magic: int | None = None
    ) -> list[Position]:
        """Return currently open MT5 positions."""

    @abstractmethod
    def place_market_order(
        self,
        *,
        symbol: str,
        side: Literal["BUY", "SELL"],
        volume: float,
        sl: float,
        tp: float,
        magic: int,
        comment: str,
        slippage_points: int = 20,
    ) -> OrderResult:
        """Send a market order to MT5."""

    @abstractmethod
    def modify_position_sl_tp(
        self, *, ticket: int, sl: float, tp: float
    ) -> OrderResult:
        """Modify SL/TP on an open position."""

    @abstractmethod
    def close_position(
        self, *, ticket: int, volume: float | None = None, comment: str = "AGY_CLOSE"
    ) -> OrderResult:
        """Close full or partial volume of an open position."""

    def resolve_symbol(self, canonical_symbol: str) -> str:
        """Auto-detect broker-specific symbol suffix (e.g. XAUUSD -> XAUUSDm / XAUUSD.c / GOLD)."""
        key = canonical_symbol.upper().strip()
        if key in self._symbol_cache:
            return self._symbol_cache[key]

        # 1. Explicit user override in config.yaml
        overrides = {
            k.upper(): v for k, v in self.config.mt5.symbol_overrides.items()
        }
        if key in overrides and overrides[key]:
            self._symbol_cache[key] = overrides[key]
            return overrides[key]

        available = self.list_symbols()
        avail_map = {s.upper(): s for s in available}

        # 2. Exact match
        if key in avail_map:
            self._symbol_cache[key] = avail_map[key]
            return avail_map[key]

        # 3. Configured alias candidates (exact case-insensitive match)
        aliases = self.config.mt5.symbol_aliases.get(key, [])
        for alias in aliases:
            if alias.upper() in avail_map:
                resolved = avail_map[alias.upper()]
                self._symbol_cache[key] = resolved
                return resolved

        # 4. Prefix match (e.g. XAUUSD_raw, XAUUSD.pro, EURUSDm)
        prefix_matches = sorted(
            [s for s in available if s.upper().startswith(key)],
            key=len,
        )
        if prefix_matches:
            self._symbol_cache[key] = prefix_matches[0]
            return prefix_matches[0]

        # 5. Substring fallback for Gold
        if key == "XAUUSD":
            gold_matches = sorted(
                [
                    s
                    for s in available
                    if "XAU" in s.upper() or s.upper().startswith("GOLD")
                ],
                key=len,
            )
            if gold_matches:
                self._symbol_cache[key] = gold_matches[0]
                return gold_matches[0]

        raise ValueError(
            f"Could not resolve symbol '{canonical_symbol}' in MT5. "
            f"Set mt5.symbol_overrides in config.yaml."
        )
