"""Compact domain models for the 7-stage forex day-trading pipeline."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class Candle(BaseModel):
    time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


class SymbolInfo(BaseModel):
    name: str
    digits: int = 2
    point: float = 0.01
    trade_tick_size: float = 0.01
    trade_tick_value: float = 1.0
    trade_contract_size: float = 100.0
    volume_min: float = 0.01
    volume_max: float = 100.0
    volume_step: float = 0.01


class TickInfo(BaseModel):
    symbol: str
    bid: float
    ask: float
    time: datetime

    def spread_points(self, point: float) -> int:
        if point <= 0:
            return 0
        return int(round((self.ask - self.bid) / point))


class AccountInfo(BaseModel):
    balance: float
    equity: float
    margin_free: float
    currency: str = "USD"
    leverage: int = 100


class Position(BaseModel):
    ticket: int
    symbol: str
    side: Literal["BUY", "SELL"]
    volume: float
    open_price: float
    sl: float
    tp: float
    current_price: float
    profit: float
    magic: int = 0
    comment: str = ""
    opened_at: datetime | None = None


class OrderResult(BaseModel):
    success: bool
    ticket: int | None = None
    price: float = 0.0
    volume: float = 0.0
    dry_run: bool = False
    message: str = ""


class KeyZone(BaseModel):
    kind: Literal["support", "resistance", "demand", "supply"]
    low: float
    high: float
    mid: float
    touches: int = 1
    strength: float = 1.0

    def to_compact(self) -> dict[str, Any]:
        return {
            "k": self.kind,
            "lo": round(self.low, 3),
            "hi": round(self.high, 3),
            "t": self.touches,
        }


class ScanResult(BaseModel):
    symbol: str
    resolved_symbol: str
    bias: Literal["BULLISH", "BEARISH", "NEUTRAL"]
    price: float
    spread_points: int
    atr_m15: float
    atr_m5: float
    zones: list[KeyZone] = Field(default_factory=list)
    nearest_zone: KeyZone | None = None
    in_zone_proximity: bool = False
    reason: str = ""

    def to_compact(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "sym": self.resolved_symbol,
            "bias": self.bias,
            "px": round(self.price, 3),
            "spd": self.spread_points,
            "atr15": round(self.atr_m15, 3),
            "atr5": round(self.atr_m5, 3),
            "prox": self.in_zone_proximity,
            "zones": len(self.zones),
        }
        if self.nearest_zone:
            out["near"] = self.nearest_zone.to_compact()
        if self.reason:
            out["note"] = self.reason
        return out


class CalendarEvent(BaseModel):
    title: str
    country: str
    impact: Literal["High", "Medium", "Low", "Holiday"]
    event_time_utc: datetime
    forecast: str = ""
    previous: str = ""

    def to_compact(self) -> dict[str, Any]:
        return {
            "t": self.title,
            "ccy": self.country,
            "imp": self.impact,
            "utc": self.event_time_utc.strftime("%Y-%m-%d %H:%M"),
        }


class NewsHeadline(BaseModel):
    title: str
    source: str
    published_utc: datetime | None = None

    def to_compact_str(self) -> str:
        ts = self.published_utc.strftime("%H:%M") if self.published_utc else "recent"
        return f"[{self.source} {ts}] {self.title[:110]}"


class NewsCheckResult(BaseModel):
    blocked: bool
    reason: str = ""
    active_events: list[CalendarEvent] = Field(default_factory=list)
    upcoming_red_minutes: int | None = None
    headlines: list[NewsHeadline] = Field(default_factory=list)
    ai_risk_level: Literal["PENDING", "CLEAR", "CAUTION", "BLOCK"] = "PENDING"
    ai_risk_reason: str = ""

    def to_compact(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "blk": self.blocked,
            "ai": self.ai_risk_level,
        }
        if self.reason:
            out["rsn"] = self.reason
        if self.upcoming_red_minutes is not None:
            out["red_in_m"] = self.upcoming_red_minutes
        if self.active_events:
            out["ev"] = [e.to_compact() for e in self.active_events[:3]]
        if self.headlines:
            out["hl"] = [h.to_compact_str() for h in self.headlines[:5]]
        return out


class TimeCheckResult(BaseModel):
    allowed: bool
    session: str
    local_time: str
    reason: str = ""
    next_window: str = ""

    def to_compact(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": self.allowed,
            "sess": self.session,
            "t": self.local_time,
        }
        if self.reason:
            out["rsn"] = self.reason
        if self.next_window:
            out["next"] = self.next_window
        return out


class EntrySetup(BaseModel):
    setup_id: str
    symbol: str
    resolved_symbol: str
    side: Literal["BUY", "SELL"]
    pattern: str
    confirm_tf: str
    zone: KeyZone
    entry: float
    sl: float
    tp1: float
    tp2: float
    sl_points: int
    rr_tp1: float
    rr_tp2: float
    reason: str

    def to_compact(self) -> dict[str, Any]:
        return {
            "id": self.setup_id,
            "sym": self.resolved_symbol,
            "side": self.side,
            "pat": self.pattern,
            "tf": self.confirm_tf,
            "in": round(self.entry, 3),
            "sl": round(self.sl, 3),
            "tp1": round(self.tp1, 3),
            "tp2": round(self.tp2, 3),
            "sl_pt": self.sl_points,
            "rr": round(self.rr_tp2, 2),
            "z": self.zone.to_compact(),
        }


class RiskCheckResult(BaseModel):
    passed: bool
    lot_size: float = 0.0
    risk_amount: float = 0.0
    risk_pct: float = 0.0
    spread_points: int = 0
    daily_pnl_pct: float = 0.0
    consecutive_losses: int = 0
    open_positions: int = 0
    block_reason: str = ""

    def to_compact(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": self.passed,
            "lot": self.lot_size,
            "r_usd": round(self.risk_amount, 2),
            "r_pct": round(self.risk_pct, 2),
            "spd": self.spread_points,
            "d_pnl": round(self.daily_pnl_pct, 2),
            "streak": self.consecutive_losses,
        }
        if self.block_reason:
            out["blk"] = self.block_reason
        return out


class PipelineResult(BaseModel):
    status: Literal["SKIP", "NEEDS_AI_NEWS_REVIEW", "READY", "EXECUTED"]
    gate: str
    symbol: str
    reason: str = ""
    hint: str = ""
    approval_token: str | None = None
    chart_path: str | None = None
    alert_sent: bool = False
    scan: ScanResult | None = None
    time_check: TimeCheckResult | None = None
    news: NewsCheckResult | None = None
    setup: EntrySetup | None = None
    risk: RiskCheckResult | None = None
    order: OrderResult | None = None

    def to_compact_dict(self) -> dict[str, Any]:
        """Ultra-compact serialization to minimize LLM token consumption."""
        if self.status == "SKIP":
            out: dict[str, Any] = {
                "status": "SKIP",
                "gate": self.gate,
                "sym": self.symbol,
                "rsn": self.reason,
            }
            if self.hint:
                out["next"] = self.hint
            return out

        out = {
            "status": self.status,
            "gate": self.gate,
            "sym": self.symbol,
        }
        if self.reason:
            out["rsn"] = self.reason
        if self.approval_token:
            out["token"] = self.approval_token
        if self.chart_path:
            out["chart"] = self.chart_path
        if self.alert_sent:
            out["alert"] = True
        if self.time_check:
            out["time"] = self.time_check.to_compact()
        if self.scan:
            out["scan"] = self.scan.to_compact()
        if self.setup:
            out["entry"] = self.setup.to_compact()
        if self.risk:
            out["risk"] = self.risk.to_compact()
        if self.news:
            out["news"] = self.news.to_compact()
        if self.order:
            out["order"] = {
                "ok": self.order.success,
                "ticket": self.order.ticket,
                "px": round(self.order.price, 3),
                "vol": self.order.volume,
                "dry": self.order.dry_run,
            }
        return out
