"""Deterministic Mock MT5 Simulator for safe testing and dry-run verification."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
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
from forex_daytrade.mt5_adapter.base import MT5Adapter


class MockMT5Adapter(MT5Adapter):
    """Simulates a Gold/Forex MT5 broker with configurable Price Action setups."""

    def __init__(
        self,
        config: AppConfig,
        *,
        broker_symbols: list[str] | None = None,
        balance: float = 10000.0,
        spread_points: int = 18,
        scenario: Literal[
            "bullish_retest", "bearish_retest", "no_setup", "high_spread"
        ] = "bullish_retest",
    ) -> None:
        super().__init__(config)
        self._connected = True
        self._broker_symbols = broker_symbols or ["XAUUSDm", "EURUSDm", "GBPUSDm", "USDJPYm"]
        self._balance = balance
        self._equity = balance
        self._spread_points = 55 if scenario == "high_spread" else spread_points
        self.scenario = scenario
        self._next_ticket = 900001
        self._positions: dict[int, Position] = {}
        self._price_override: dict[str, float] = {}

    def connect(self) -> bool:
        self._connected = True
        return True

    def is_connected(self) -> bool:
        return self._connected

    def list_symbols(self) -> list[str]:
        return list(self._broker_symbols)

    def set_mock_price(self, symbol: str, bid: float) -> None:
        self._price_override[symbol] = bid
        # Refresh open position PnL & current_price
        for pos in self._positions.values():
            if pos.symbol == symbol:
                info = self.get_symbol_info(symbol)
                spread = self._spread_points * info.point
                pos.current_price = bid if pos.side == "BUY" else bid + spread
                diff = (
                    pos.current_price - pos.open_price
                    if pos.side == "BUY"
                    else pos.open_price - pos.current_price
                )
                ticks = diff / info.trade_tick_size
                pos.profit = round(ticks * info.trade_tick_value * pos.volume, 2)

    def get_symbol_info(self, symbol: str) -> SymbolInfo:
        upper = symbol.upper()
        if "XAU" in upper or "GOLD" in upper:
            # Standard 100 oz Gold lot: 1 point ($0.01) = $1.00 per 1.00 lot
            return SymbolInfo(
                name=symbol,
                digits=2,
                point=0.01,
                trade_tick_size=0.01,
                trade_tick_value=1.0,
                trade_contract_size=100.0,
                volume_min=0.01,
                volume_max=100.0,
                volume_step=0.01,
            )
        if "JPY" in upper:
            return SymbolInfo(
                name=symbol,
                digits=3,
                point=0.001,
                trade_tick_size=0.001,
                trade_tick_value=0.65,
                trade_contract_size=100000.0,
                volume_min=0.01,
                volume_max=100.0,
                volume_step=0.01,
            )
        return SymbolInfo(
            name=symbol,
            digits=5,
            point=0.00001,
            trade_tick_size=0.00001,
            trade_tick_value=1.0,
            trade_contract_size=100000.0,
            volume_min=0.01,
            volume_max=100.0,
            volume_step=0.01,
        )

    def _generate_series(
        self, symbol: str, timeframe: str, count: int
    ) -> list[Candle]:
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        tf_minutes = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}.get(
            timeframe.upper(), 5
        )
        candles: list[Candle] = []

        if self.scenario in ("bullish_retest", "high_spread"):
            # Uptrend with clear M15 key resistance flipped to support around 2650.00
            if timeframe.upper() == "M15":
                # Build higher highs & higher lows with repeated reactions near 2650.00
                base = 2634.0
                for i in range(count):
                    t = now - timedelta(minutes=tf_minutes * (count - 1 - i))
                    if i < count - 30:
                        # Gradual uptrend toward 2650
                        wave = [0.0, 1.4, 2.6, 1.2, 2.0, 3.2, 1.8, 0.9][i % 8]
                        o = base + (i / max(1, count - 30)) * 13.0 + wave * 0.4
                        c = o + (0.6 if i % 3 != 0 else -0.4)
                        h = max(o, c) + 0.9
                        l = min(o, c) - 0.8
                    elif i < count - 10:
                        # Double swing resistance at ~2650.00 then pullback to ~2646.50
                        idx = i - (count - 30)
                        profile = [
                            2647.5, 2648.6, 2649.8, 2650.1, 2649.0,
                            2647.8, 2646.8, 2647.5, 2648.9, 2650.2,
                            2649.2, 2648.0, 2647.2, 2648.2, 2649.1,
                            2649.8, 2650.4, 2651.5, 2652.6, 2653.4,
                        ]
                        c = profile[idx % len(profile)]
                        o = profile[max(0, (idx - 1) % len(profile))]
                        h = max(o, c) + 0.7
                        l = min(o, c) - 0.7
                    else:
                        # Breakout above 2650 -> retest 2650.20 -> bounce to 2651.60
                        idx = i - (count - 10)
                        tail = [
                            (2651.2, 2653.0, 2651.0, 2652.8),
                            (2652.8, 2654.2, 2652.5, 2654.0),
                            (2654.0, 2654.8, 2653.2, 2653.6),
                            (2653.6, 2654.0, 2652.4, 2652.7),
                            (2652.7, 2653.0, 2651.5, 2651.9),
                            (2651.9, 2652.2, 2650.8, 2651.1),
                            (2651.1, 2651.4, 2650.2, 2650.5),
                            (2650.5, 2651.0, 2649.9, 2650.4),
                            (2650.4, 2651.5, 2649.8, 2651.3),
                            (2651.3, 2652.0, 2650.6, 2651.8),
                        ]
                        o, h, l, c = tail[idx]
                    candles.append(Candle(time=t, open=o, high=h, low=l, close=c, volume=150.0))
            else:
                # M5 / M1: Breakout above 2650 -> pullback retest -> Bullish Engulfing / Pin Bar
                for i in range(count):
                    t = now - timedelta(minutes=tf_minutes * (count - 1 - i))
                    if i < count - 12:
                        o = 2647.5 + (i / max(1, count - 12)) * 2.2
                        c = o + (0.25 if i % 2 == 0 else -0.15)
                        h = max(o, c) + 0.45
                        l = min(o, c) - 0.45
                    else:
                        idx = i - (count - 12)
                        seq = [
                            (2649.6, 2650.8, 2649.5, 2650.6),  # breakout above 2650
                            (2650.6, 2652.2, 2650.5, 2652.0),
                            (2652.0, 2653.4, 2651.9, 2653.1),
                            (2653.1, 2653.5, 2652.4, 2652.6),
                            (2652.6, 2652.8, 2651.8, 2652.0),
                            (2652.0, 2652.2, 2651.2, 2651.4),
                            (2651.4, 2651.6, 2650.7, 2650.9),
                            (2650.9, 2651.1, 2650.2, 2650.4),
                            (2650.4, 2650.6, 2649.9, 2650.1),  # retest into zone
                            (2650.1, 2650.3, 2649.7, 2649.9),  # bearish bar at zone
                            (2649.8, 2651.5, 2649.5, 2651.3),  # strong bullish engulfing confirmation!
                            (2651.3, 2651.8, 2651.1, 2651.6),  # live candle
                        ]
                        o, h, l, c = seq[idx]
                    candles.append(Candle(time=t, open=o, high=h, low=l, close=c, volume=120.0))

        elif self.scenario == "bearish_retest":
            if timeframe.upper() == "M15":
                base = 2666.0
                for i in range(count):
                    t = now - timedelta(minutes=tf_minutes * (count - 1 - i))
                    if i < count - 30:
                        wave = [0.0, -1.4, -2.5, -1.1, -1.9, -3.1, -1.6, -0.8][i % 8]
                        o = base - (i / max(1, count - 30)) * 13.0 + wave * 0.4
                        c = o + (-0.6 if i % 3 != 0 else 0.4)
                        h = max(o, c) + 0.8
                        l = min(o, c) - 0.9
                    elif i < count - 10:
                        idx = i - (count - 30)
                        profile = [
                            2652.5, 2651.4, 2650.2, 2649.9, 2651.0,
                            2652.2, 2653.2, 2652.5, 2651.1, 2649.8,
                            2650.8, 2652.0, 2652.8, 2651.8, 2650.9,
                            2650.2, 2649.6, 2648.5, 2647.4, 2646.6,
                        ]
                        c = profile[idx % len(profile)]
                        o = profile[max(0, (idx - 1) % len(profile))]
                        h = max(o, c) + 0.7
                        l = min(o, c) - 0.7
                    else:
                        idx = i - (count - 10)
                        tail = [
                            (2648.8, 2649.0, 2647.0, 2647.2),
                            (2647.2, 2647.5, 2645.8, 2646.0),
                            (2646.0, 2646.8, 2645.2, 2646.4),
                            (2646.4, 2647.6, 2646.0, 2647.3),
                            (2647.3, 2648.5, 2647.0, 2648.1),
                            (2648.1, 2649.2, 2647.8, 2648.9),
                            (2648.9, 2649.8, 2648.6, 2649.5),
                            (2649.5, 2650.1, 2649.0, 2649.6),
                            (2649.6, 2650.2, 2648.5, 2648.7),
                            (2648.7, 2649.4, 2648.0, 2648.2),
                        ]
                        o, h, l, c = tail[idx]
                    candles.append(Candle(time=t, open=o, high=h, low=l, close=c, volume=150.0))
            else:
                for i in range(count):
                    t = now - timedelta(minutes=tf_minutes * (count - 1 - i))
                    if i < count - 12:
                        o = 2652.5 - (i / max(1, count - 12)) * 2.2
                        c = o + (-0.25 if i % 2 == 0 else 0.15)
                        h = max(o, c) + 0.45
                        l = min(o, c) - 0.45
                    else:
                        idx = i - (count - 12)
                        seq = [
                            (2650.4, 2650.5, 2649.2, 2649.4),
                            (2649.4, 2649.5, 2647.8, 2648.0),
                            (2648.0, 2648.1, 2646.6, 2646.9),
                            (2646.9, 2647.6, 2646.5, 2647.4),
                            (2647.4, 2648.2, 2647.2, 2648.0),
                            (2648.0, 2648.8, 2647.8, 2648.6),
                            (2648.6, 2649.3, 2648.4, 2649.1),
                            (2649.1, 2649.8, 2648.9, 2649.6),
                            (2649.6, 2650.1, 2649.4, 2649.9),
                            (2649.9, 2650.3, 2649.7, 2650.1),  # bullish bar at zone
                            (2650.2, 2650.5, 2648.5, 2648.7),  # bearish engulfing confirmation!
                            (2648.7, 2648.9, 2648.2, 2648.4),  # live candle
                        ]
                        o, h, l, c = seq[idx]
                    candles.append(Candle(time=t, open=o, high=h, low=l, close=c, volume=120.0))

        else:
            # Flat choppy range -> no setup
            for i in range(count):
                t = now - timedelta(minutes=tf_minutes * (count - 1 - i))
                o = 2650.0 + (0.15 if i % 2 == 0 else -0.15)
                c = 2650.0 + (-0.12 if i % 2 == 0 else 0.12)
                candles.append(
                    Candle(time=t, open=o, high=max(o, c) + 0.25, low=min(o, c) - 0.25, close=c, volume=50.0)
                )

        return candles

    def get_candles(self, symbol: str, timeframe: str, count: int) -> list[Candle]:
        return self._generate_series(symbol, timeframe, count)

    def get_tick(self, symbol: str) -> TickInfo:
        info = self.get_symbol_info(symbol)
        if symbol in self._price_override:
            bid = self._price_override[symbol]
        else:
            candles = self.get_candles(symbol, "M5", 20)
            bid = candles[-1].close
        ask = round(bid + self._spread_points * info.point, info.digits)
        return TickInfo(symbol=symbol, bid=round(bid, info.digits), ask=ask, time=datetime.now(timezone.utc))

    def get_account_info(self) -> AccountInfo:
        floating = sum(p.profit for p in self._positions.values())
        equity = round(self._balance + floating, 2)
        return AccountInfo(
            balance=round(self._balance, 2),
            equity=equity,
            margin_free=max(0.0, round(equity * 0.85, 2)),
            currency="USD",
            leverage=100,
        )

    def get_open_positions(
        self, symbol: str | None = None, magic: int | None = None
    ) -> list[Position]:
        out = []
        for p in self._positions.values():
            if symbol and p.symbol != symbol:
                continue
            if magic is not None and p.magic != magic:
                continue
            out.append(p.model_copy())
        return out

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
        tick = self.get_tick(symbol)
        price = tick.ask if side == "BUY" else tick.bid
        ticket = self._next_ticket
        self._next_ticket += 1
        self._positions[ticket] = Position(
            ticket=ticket,
            symbol=symbol,
            side=side,
            volume=round(volume, 2),
            open_price=price,
            sl=sl,
            tp=tp,
            current_price=price,
            profit=0.0,
            magic=magic,
            comment=comment,
            opened_at=datetime.now(timezone.utc),
        )
        return OrderResult(
            success=True,
            ticket=ticket,
            price=price,
            volume=round(volume, 2),
            message="Mock order filled",
        )

    def modify_position_sl_tp(
        self, *, ticket: int, sl: float, tp: float
    ) -> OrderResult:
        pos = self._positions.get(ticket)
        if not pos:
            return OrderResult(success=False, message=f"Position {ticket} not found")
        pos.sl = sl
        pos.tp = tp
        return OrderResult(
            success=True,
            ticket=ticket,
            price=pos.current_price,
            volume=pos.volume,
            message="Mock SL/TP updated",
        )

    def close_position(
        self, *, ticket: int, volume: float | None = None, comment: str = "AGY_CLOSE"
    ) -> OrderResult:
        pos = self._positions.get(ticket)
        if not pos:
            return OrderResult(success=False, message=f"Position {ticket} not found")
        close_vol = round(volume if volume is not None else pos.volume, 2)
        if close_vol >= pos.volume - 1e-6:
            realized = pos.profit
            self._balance = round(self._balance + realized, 2)
            del self._positions[ticket]
            return OrderResult(
                success=True,
                ticket=ticket,
                price=pos.current_price,
                volume=pos.volume,
                message=f"Mock closed full (pnl={realized:+.2f})",
            )
        ratio = close_vol / pos.volume
        realized = round(pos.profit * ratio, 2)
        self._balance = round(self._balance + realized, 2)
        pos.volume = round(pos.volume - close_vol, 2)
        pos.profit = round(pos.profit - realized, 2)
        return OrderResult(
            success=True,
            ticket=ticket,
            price=pos.current_price,
            volume=close_vol,
            message=f"Mock closed partial {close_vol} (pnl={realized:+.2f})",
        )
