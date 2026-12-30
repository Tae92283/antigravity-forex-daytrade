"""Direct Windows MetaTrader 5 Python SDK adapter."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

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


class DirectMT5Adapter(MT5Adapter):
    """Connects directly to a local Windows MetaTrader 5 terminal."""

    def __init__(self, config: AppConfig) -> None:
        super().__init__(config)
        self._mt5: Any = None
        self._connected = False

    def _import_mt5(self) -> Any:
        if self._mt5 is None:
            try:
                import MetaTrader5 as mt5  # type: ignore[import-not-found]
            except ImportError as exc:
                raise RuntimeError(
                    "MetaTrader5 package is only available on Windows. "
                    "Install with `pip install MetaTrader5` on Windows, or use "
                    "MT5_ADAPTER=http_bridge or MT5_ADAPTER=mock."
                ) from exc
            self._mt5 = mt5
        return self._mt5

    def connect(self) -> bool:
        mt5 = self._import_mt5()
        kwargs: dict[str, Any] = {}
        if self.config.mt5.terminal_path:
            kwargs["path"] = self.config.mt5.terminal_path
        if self.config.mt5.login and self.config.mt5.password and self.config.mt5.server:
            kwargs["login"] = self.config.mt5.login
            kwargs["password"] = self.config.mt5.password
            kwargs["server"] = self.config.mt5.server
        ok = bool(mt5.initialize(**kwargs))
        self._connected = ok
        if not ok:
            raise RuntimeError(f"MT5 initialize() failed: {mt5.last_error()}")
        return True

    def is_connected(self) -> bool:
        if not self._connected or self._mt5 is None:
            return False
        info = self._mt5.terminal_info()
        return info is not None and bool(getattr(info, "connected", True))

    def _ensure_connected(self) -> Any:
        if not self.is_connected():
            self.connect()
        return self._mt5

    def list_symbols(self) -> list[str]:
        mt5 = self._ensure_connected()
        raw = mt5.symbols_get() or []
        return [s.name for s in raw]

    def get_symbol_info(self, symbol: str) -> SymbolInfo:
        mt5 = self._ensure_connected()
        mt5.symbol_select(symbol, True)
        info = mt5.symbol_info(symbol)
        if info is None:
            raise RuntimeError(f"MT5 symbol_info({symbol}) returned None")
        return SymbolInfo(
            name=info.name,
            digits=int(info.digits),
            point=float(info.point),
            trade_tick_size=float(info.trade_tick_size or info.point),
            trade_tick_value=float(info.trade_tick_value or 1.0),
            trade_contract_size=float(info.trade_contract_size or 100.0),
            volume_min=float(info.volume_min or 0.01),
            volume_max=float(info.volume_max or 100.0),
            volume_step=float(info.volume_step or 0.01),
        )

    def get_tick(self, symbol: str) -> TickInfo:
        mt5 = self._ensure_connected()
        mt5.symbol_select(symbol, True)
        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            raise RuntimeError(f"MT5 symbol_info_tick({symbol}) returned None")
        return TickInfo(
            symbol=symbol,
            bid=float(tick.bid),
            ask=float(tick.ask),
            time=datetime.fromtimestamp(int(tick.time), tz=timezone.utc),
        )

    def _map_timeframe(self, mt5: Any, timeframe: str) -> int:
        tf_map = {
            "M1": mt5.TIMEFRAME_M1,
            "M5": mt5.TIMEFRAME_M5,
            "M15": mt5.TIMEFRAME_M15,
            "M30": mt5.TIMEFRAME_M30,
            "H1": mt5.TIMEFRAME_H1,
            "H4": mt5.TIMEFRAME_H4,
            "D1": mt5.TIMEFRAME_D1,
        }
        key = timeframe.upper()
        if key not in tf_map:
            raise ValueError(f"Unsupported timeframe: {timeframe}")
        return int(tf_map[key])

    def get_candles(self, symbol: str, timeframe: str, count: int) -> list[Candle]:
        mt5 = self._ensure_connected()
        mt5.symbol_select(symbol, True)
        tf = self._map_timeframe(mt5, timeframe)
        rates = mt5.copy_rates_from_pos(symbol, tf, 0, count)
        if rates is None or len(rates) == 0:
            raise RuntimeError(f"No candles returned for {symbol} {timeframe}")
        candles: list[Candle] = []
        for r in rates:
            candles.append(
                Candle(
                    time=datetime.fromtimestamp(int(r["time"]), tz=timezone.utc),
                    open=float(r["open"]),
                    high=float(r["high"]),
                    low=float(r["low"]),
                    close=float(r["close"]),
                    volume=float(r["tick_volume"]),
                )
            )
        return candles

    def get_account_info(self) -> AccountInfo:
        mt5 = self._ensure_connected()
        acc = mt5.account_info()
        if acc is None:
            raise RuntimeError("MT5 account_info() returned None")
        return AccountInfo(
            balance=float(acc.balance),
            equity=float(acc.equity),
            margin_free=float(acc.margin_free),
            currency=str(acc.currency),
            leverage=int(acc.leverage),
        )

    def get_open_positions(
        self, symbol: str | None = None, magic: int | None = None
    ) -> list[Position]:
        mt5 = self._ensure_connected()
        raw = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()
        if not raw:
            return []
        positions: list[Position] = []
        for p in raw:
            if magic is not None and int(p.magic) != magic:
                continue
            side: Literal["BUY", "SELL"] = "BUY" if int(p.type) == mt5.POSITION_TYPE_BUY else "SELL"
            positions.append(
                Position(
                    ticket=int(p.ticket),
                    symbol=str(p.symbol),
                    side=side,
                    volume=float(p.volume),
                    open_price=float(p.price_open),
                    sl=float(p.sl),
                    tp=float(p.tp),
                    current_price=float(p.price_current),
                    profit=float(p.profit),
                    magic=int(p.magic),
                    comment=str(p.comment),
                    opened_at=datetime.fromtimestamp(int(p.time), tz=timezone.utc),
                )
            )
        return positions

    def _send_with_filling_fallback(self, mt5: Any, request: dict[str, Any]) -> Any:
        for mode in (mt5.ORDER_FILLING_IOC, mt5.ORDER_FILLING_FOK, mt5.ORDER_FILLING_RETURN):
            req = {**request, "type_filling": mode}
            res = mt5.order_send(req)
            if res is not None and int(res.retcode) in (
                mt5.TRADE_RETCODE_DONE,
                mt5.TRADE_RETCODE_PLACED,
            ):
                return res
            # Retcode 10030 = invalid filling mode -> try next mode
            if res is not None and int(res.retcode) != 10030:
                return res
        return None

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
        mt5 = self._ensure_connected()
        tick = self.get_tick(symbol)
        price = tick.ask if side == "BUY" else tick.bid
        order_type = mt5.ORDER_TYPE_BUY if side == "BUY" else mt5.ORDER_TYPE_SELL
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": float(volume),
            "type": order_type,
            "price": price,
            "sl": float(sl),
            "tp": float(tp),
            "deviation": int(slippage_points),
            "magic": int(magic),
            "comment": comment[:31],
            "type_time": mt5.ORDER_TIME_GTC,
        }
        res = self._send_with_filling_fallback(mt5, request)
        if res is None:
            return OrderResult(success=False, message="MT5 order_send returned None")
        ok = int(res.retcode) in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_PLACED)
        return OrderResult(
            success=ok,
            ticket=int(res.order or res.deal) if ok else None,
            price=float(res.price or price),
            volume=float(res.volume or volume),
            message=str(res.comment or f"retcode={res.retcode}"),
        )

    def modify_position_sl_tp(
        self, *, ticket: int, sl: float, tp: float
    ) -> OrderResult:
        mt5 = self._ensure_connected()
        positions = mt5.positions_get(ticket=ticket)
        if not positions:
            return OrderResult(success=False, message=f"Position {ticket} not found")
        pos = positions[0]
        request = {
            "action": mt5.TRADE_ACTION_SLTP,
            "symbol": pos.symbol,
            "position": int(ticket),
            "sl": float(sl),
            "tp": float(tp),
        }
        res = mt5.order_send(request)
        if res is None:
            return OrderResult(success=False, message="MT5 modify returned None")
        ok = int(res.retcode) == mt5.TRADE_RETCODE_DONE
        return OrderResult(
            success=ok,
            ticket=ticket,
            price=float(pos.price_current),
            volume=float(pos.volume),
            message=str(res.comment or f"retcode={res.retcode}"),
        )

    def close_position(
        self, *, ticket: int, volume: float | None = None, comment: str = "AGY_CLOSE"
    ) -> OrderResult:
        mt5 = self._ensure_connected()
        positions = mt5.positions_get(ticket=ticket)
        if not positions:
            return OrderResult(success=False, message=f"Position {ticket} not found")
        pos = positions[0]
        close_vol = float(volume) if volume is not None else float(pos.volume)
        tick = self.get_tick(pos.symbol)
        is_buy = int(pos.type) == mt5.POSITION_TYPE_BUY
        price = tick.bid if is_buy else tick.ask
        order_type = mt5.ORDER_TYPE_SELL if is_buy else mt5.ORDER_TYPE_BUY
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": pos.symbol,
            "position": int(ticket),
            "volume": close_vol,
            "type": order_type,
            "price": price,
            "deviation": int(self.config.execution.slippage_points),
            "magic": int(pos.magic),
            "comment": comment[:31],
            "type_time": mt5.ORDER_TIME_GTC,
        }
        res = self._send_with_filling_fallback(mt5, request)
        if res is None:
            return OrderResult(success=False, message="MT5 close returned None")
        ok = int(res.retcode) == mt5.TRADE_RETCODE_DONE
        return OrderResult(
            success=ok,
            ticket=ticket,
            price=float(res.price or price),
            volume=close_vol,
            message=str(res.comment or f"retcode={res.retcode}"),
        )
