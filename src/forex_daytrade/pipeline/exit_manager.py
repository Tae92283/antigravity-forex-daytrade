"""Stage 6 (EXIT): Active Position Manager — Partial TP 50% @ 1R, Move SL to BE, Pre-News Guard."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from forex_daytrade.config import AppConfig
from forex_daytrade.models import Position
from forex_daytrade.mt5_adapter.base import MT5Adapter
from forex_daytrade.pipeline.news import NewsService
from forex_daytrade.storage import TradingStorage


def _round_volume_step(vol: float, step: float, vol_min: float) -> float:
    if step <= 0:
        step = 0.01
    floored = math.floor(vol / step) * step
    precision = max(0, len(f"{step:.8f}".rstrip("0").split(".")[-1]))
    rounded = round(floored, precision)
    return rounded if rounded >= vol_min else 0.0


def _compute_be_price(
    pos: Position, buffer_points: int, point: float, digits: int
) -> float:
    offset = buffer_points * point
    if pos.side == "BUY":
        return round(pos.open_price + offset, digits)
    return round(pos.open_price - offset, digits)


def _is_already_at_or_better_than_be(pos: Position, be_price: float) -> bool:
    if pos.sl <= 0:
        return False
    if pos.side == "BUY":
        return pos.sl >= be_price - 1e-6
    return pos.sl <= be_price + 1e-6


class ExitManager:
    """Manages open MT5 positions (0 LLM tokens when called from Guardian)."""

    def __init__(
        self,
        adapter: MT5Adapter,
        storage: TradingStorage,
        news_service: NewsService,
        config: AppConfig,
    ) -> None:
        self.adapter = adapter
        self.storage = storage
        self.news_service = news_service
        self.config = config

    def _current_r_multiple(
        self, pos: Position, stored_trade: dict[str, Any] | None
    ) -> float:
        initial_sl = (
            float(stored_trade["sl"])
            if stored_trade and not stored_trade.get("be_moved")
            else pos.sl
        )
        # If SL was already moved to BE, infer 1R from stored tp1 - entry
        if stored_trade and stored_trade.get("be_moved"):
            r_dist = abs(float(stored_trade["tp1"]) - float(stored_trade["entry_price"]))
        else:
            r_dist = abs(pos.open_price - initial_sl)
        if r_dist <= 0:
            return 0.0
        move = (
            pos.current_price - pos.open_price
            if pos.side == "BUY"
            else pos.open_price - pos.current_price
        )
        return move / r_dist

    def check_and_manage_all(
        self,
        *,
        action: str = "check",
        ticket: int | None = None,
        now_utc: datetime | None = None,
        override_upcoming_red_min: int | None = None,
    ) -> dict[str, Any]:
        """Run exit management actions across open plugin positions."""
        positions = self.adapter.get_open_positions(magic=self.config.plugin.magic_number)
        if ticket is not None:
            positions = [p for p in positions if p.ticket == ticket]

        if not positions:
            return {"open": 0, "actions": [], "positions": []}

        if action == "close_all":
            closed = []
            for p in positions:
                res = self.adapter.close_position(ticket=p.ticket, comment="AGY_CLOSE_ALL")
                if res.success:
                    self.storage.record_trade_close(p.ticket, p.profit, "close_all")
                closed.append(
                    {"ticket": p.ticket, "ok": res.success, "pnl": round(p.profit, 2)}
                )
            return {"open": 0, "actions": closed, "positions": []}

        # Determine upcoming USD red news window
        if override_upcoming_red_min is not None:
            red_in_min: int | None = override_upcoming_red_min
        else:
            news_res = self.news_service.check_calendar_blackout(now_utc=now_utc)
            red_in_min = news_res.upcoming_red_minutes

        pre_news_due = (
            red_in_min is not None
            and 0 <= red_in_min <= self.config.exit_management.pre_news_protect_minutes
        )

        actions_taken: list[dict[str, Any]] = []
        pos_summaries: list[dict[str, Any]] = []

        for p in positions:
            stored = self.storage.get_open_trade_by_ticket(p.ticket)
            sym_info = self.adapter.get_symbol_info(p.symbol)
            r_now = self._current_r_multiple(p, stored)
            be_price = _compute_be_price(
                p,
                self.config.exit_management.be_buffer_points,
                sym_info.point,
                sym_info.digits,
            )
            partial_done = bool(stored["partial_tp_done"]) if stored else False

            # 1. Pre-News Protection (priority before red news)
            if action == "pre_news" or (action == "check" and pre_news_due):
                mode = self.config.exit_management.pre_news_action
                if mode == "close_all":
                    res = self.adapter.close_position(ticket=p.ticket, comment="AGY_PRENEWS")
                    if res.success:
                        self.storage.record_trade_close(p.ticket, p.profit, "pre_news_close")
                    actions_taken.append(
                        {"ticket": p.ticket, "act": "pre_news_close", "ok": res.success}
                    )
                    continue
                elif p.profit > 0 and not _is_already_at_or_better_than_be(p, be_price):
                    res = self.adapter.modify_position_sl_tp(
                        ticket=p.ticket, sl=be_price, tp=p.tp
                    )
                    if res.success:
                        self.storage.mark_be_moved(p.ticket, be_price, "pre_news_BE")
                    actions_taken.append(
                        {
                            "ticket": p.ticket,
                            "act": "pre_news_move_be",
                            "sl": be_price,
                            "ok": res.success,
                        }
                    )
                elif mode == "move_be_or_close" and p.profit <= 0:
                    res = self.adapter.close_position(ticket=p.ticket, comment="AGY_PRENEWS")
                    if res.success:
                        self.storage.record_trade_close(p.ticket, p.profit, "pre_news_close")
                    actions_taken.append(
                        {"ticket": p.ticket, "act": "pre_news_close", "ok": res.success}
                    )
                    continue

            # 2. Explicit Move to Breakeven
            if action == "move_be" and not _is_already_at_or_better_than_be(p, be_price):
                res = self.adapter.modify_position_sl_tp(
                    ticket=p.ticket, sl=be_price, tp=p.tp
                )
                if res.success:
                    self.storage.mark_be_moved(p.ticket, be_price, "manual_BE")
                actions_taken.append(
                    {"ticket": p.ticket, "act": "move_be", "sl": be_price, "ok": res.success}
                )

            # 3. Partial TP 50% @ 1R + Move SL to BE
            should_partial = (
                action == "partial_tp"
                or (
                    action == "check"
                    and self.config.exit_management.partial_tp_enabled
                    and not partial_done
                    and r_now >= self.config.exit_management.partial_tp_at_r
                )
            )
            if should_partial and not partial_done:
                close_vol = _round_volume_step(
                    p.volume * self.config.exit_management.partial_close_fraction,
                    sym_info.volume_step,
                    sym_info.volume_min,
                )
                rem_vol = round(p.volume - close_vol, 4)
                if close_vol >= sym_info.volume_min and rem_vol >= sym_info.volume_min:
                    close_res = self.adapter.close_position(
                        ticket=p.ticket, volume=close_vol, comment="AGY_PARTIAL_1R"
                    )
                    if close_res.success:
                        partial_pnl = round(p.profit * (close_vol / p.volume), 2)
                        new_sl = p.sl
                        if self.config.exit_management.move_sl_to_be_after_partial:
                            mod_res = self.adapter.modify_position_sl_tp(
                                ticket=p.ticket, sl=be_price, tp=p.tp
                            )
                            if mod_res.success:
                                new_sl = be_price
                        self.storage.mark_partial_tp(
                            p.ticket, rem_vol, new_sl, partial_pnl
                        )
                        actions_taken.append(
                            {
                                "ticket": p.ticket,
                                "act": "partial_tp_1R_and_BE",
                                "closed_vol": close_vol,
                                "rem_vol": rem_vol,
                                "new_sl": new_sl,
                                "ok": True,
                            }
                        )
                else:
                    # Volume too small to split (e.g. 0.01 lot): still move SL to BE at 1R!
                    if (
                        self.config.exit_management.move_sl_to_be_after_partial
                        and not _is_already_at_or_better_than_be(p, be_price)
                    ):
                        mod_res = self.adapter.modify_position_sl_tp(
                            ticket=p.ticket, sl=be_price, tp=p.tp
                        )
                        if mod_res.success:
                            self.storage.mark_partial_tp(p.ticket, p.volume, be_price, 0.0)
                            actions_taken.append(
                                {
                                    "ticket": p.ticket,
                                    "act": "move_be_at_1R_min_lot",
                                    "new_sl": be_price,
                                    "ok": True,
                                }
                            )

            pos_summaries.append(
                {
                    "ticket": p.ticket,
                    "sym": p.symbol,
                    "side": p.side,
                    "vol": p.volume,
                    "in": round(p.open_price, 2),
                    "px": round(p.current_price, 2),
                    "sl": round(p.sl, 2),
                    "tp": round(p.tp, 2),
                    "pnl": round(p.profit, 2),
                    "r": round(r_now, 2),
                }
            )

        return {
            "open": len(pos_summaries),
            "red_news_in_min": red_in_min,
            "actions": actions_taken,
            "positions": pos_summaries,
        }
