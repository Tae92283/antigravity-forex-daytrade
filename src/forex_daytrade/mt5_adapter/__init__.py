"""MT5 Adapter factory."""

from __future__ import annotations

from forex_daytrade.config import AppConfig
from forex_daytrade.mt5_adapter.base import MT5Adapter
from forex_daytrade.mt5_adapter.direct import DirectMT5Adapter
from forex_daytrade.mt5_adapter.http_bridge import HttpBridgeMT5Adapter
from forex_daytrade.mt5_adapter.mock import MockMT5Adapter


def build_mt5_adapter(config: AppConfig) -> MT5Adapter:
    if config.mt5.adapter == "direct":
        adapter: MT5Adapter = DirectMT5Adapter(config)
    elif config.mt5.adapter == "http_bridge":
        adapter = HttpBridgeMT5Adapter(config)
    else:
        adapter = MockMT5Adapter(config)
    adapter.connect()
    return adapter


__all__ = [
    "MT5Adapter",
    "DirectMT5Adapter",
    "HttpBridgeMT5Adapter",
    "MockMT5Adapter",
    "build_mt5_adapter",
]
