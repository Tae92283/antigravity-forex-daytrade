"""HTTP client adapter talking to a remote Windows MT5 FastAPI Bridge."""

from __future__ import annotations

from typing import Any, Literal

import httpx

from forex_daytrade.config import AppConfig
from forex_daytrade.models import (
    AccountInfo,
    Candle,
    OrderResult,
    Position,
    SymbolInfo,
    TickInfo,
)
from forex_daytrade.mt5_adapter.base import MT5Adapter


class HttpBridgeMT5Adapter(MT5Adapter):
    """Connects to bridge_server.py running on a Windows PC/VPS hosting MT5."""

    def __init__(self, config: AppConfig) -> None:
        super().__init__(config)
        self.base_url = config.mt5.bridge_url.rstrip("/")
        self.headers = {}
        if config.mt5.bridge_token:
            self.headers["Authorization"] = f"Bearer {config.mt5.bridge_token}"
        self._client = httpx.Client(base_url=self.base_url, headers=self.headers, timeout=10.0)

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        resp = self._client.get(path, params=params)
        resp.raise_for_status()
        return resp.json()

    def _post(self, path: str, payload: dict[str, Any]) -> Any:
        resp = self._client.post(path, json=payload)
        resp.raise_for_status()
        return resp.json()

    def connect(self) -> bool:
        data = self._get("/health")
        return bool(data.get("connected", False))

    def is_connected(self) -> bool:
        try:
            return self.connect()
        except Exception:
            return False

    def list_symbols(self) -> list[str]:
        return list(self._get("/symbols"))

    def get_symbol_info(self, symbol: str) -> SymbolInfo:
        return SymbolInfo.model_validate(self._get(f"/symbol_info/{symbol}"))

    def get_tick(self, symbol: str) -> TickInfo:
        return TickInfo.model_validate(self._get(f"/tick/{symbol}"))

    def get_candles(self, symbol: str, timeframe: str, count: int) -> list[Candle]:
        data = self._get(
            f"/candles/{symbol}", params={"timeframe": timeframe, "count": count}
        )
        return [Candle.model_validate(c) for c in data]

    def get_account_info(self) -> AccountInfo:
        return AccountInfo.model_validate(self._get("/account"))

    def get_open_positions(
        self, symbol: str | None = None, magic: int | None = None
    ) -> list[Position]:
        params: dict[str, Any] = {}
        if symbol:
            params["symbol"] = symbol
        if magic is not None:
            params["magic"] = magic
        data = self._get("/positions", params=params)
        return [Position.model_validate(p) for p in data]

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
        data = self._post(
            "/order",
            {
                "symbol": symbol,
                "side": side,
                "volume": volume,
                "sl": sl,
                "tp": tp,
                "magic": magic,
                "comment": comment,
                "slippage_points": slippage_points,
            },
        )
        return OrderResult.model_validate(data)

    def modify_position_sl_tp(
        self, *, ticket: int, sl: float, tp: float
    ) -> OrderResult:
        data = self._post(f"/positions/{ticket}/modify", {"sl": sl, "tp": tp})
        return OrderResult.model_validate(data)

    def close_position(
        self, *, ticket: int, volume: float | None = None, comment: str = "AGY_CLOSE"
    ) -> OrderResult:
        data = self._post(
            f"/positions/{ticket}/close", {"volume": volume, "comment": comment}
        )
        return OrderResult.model_validate(data)
