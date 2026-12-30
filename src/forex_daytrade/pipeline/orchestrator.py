"""Token-Optimized Fail-Fast Orchestrator for Stages 1-6 + Charting + Approval Tokens."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from forex_daytrade.charting import render_setup_chart
from forex_daytrade.config import AppConfig
from forex_daytrade.models import (
    CalendarEvent,
    NewsHeadline,
    OrderResult,
    PipelineResult,
)
from forex_daytrade.mt5_adapter.base import MT5Adapter
from forex_daytrade.pipeline.entry import evaluate_entry_setup
from forex_daytrade.pipeline.news import NewsService
from forex_daytrade.pipeline.risk import evaluate_risk, precheck_account_gates
from forex_daytrade.pipeline.scan import run_scan
from forex_daytrade.pipeline.time_filter import check_session_time
from forex_daytrade.storage import TradingStorage


class PipelineOrchestrator:
    """Runs the 7-stage pipeline with Fail-Fast ordering to save LLM tokens."""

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

    def run_full(
        self,
        *,
        canonical_symbol: str | None = None,
        now_utc: datetime | None = None,
        ai_news_risk: Literal["CLEAR", "CAUTION", "BLOCK"] | None = None,
        ai_news_reason: str = "",
        override_events: list[CalendarEvent] | None = None,
        override_headlines: list[NewsHeadline] | None = None,
        skip_dedup: bool = False,
    ) -> PipelineResult:
        """
        Fail-Fast execution order (minimizes API calls & LLM tokens):
          0. Kill Switch & Time/Killzone Gate
          1. Calendar News Blackout (Forex Factory USD Red/Orange)
          2. Account/Spread/Circuit-Breaker Precheck
          3. Market Scan (M15 Bias + Key Zones + ATR)
          4. Entry Setup (M5/M1 Breakout & Retest + Candlestick Confirmation)
          5. Exact Risk & Lot Sizing
          6. Signal Dedup + Chart PNG + Fetch <=5 Filtered RSS Headlines for AI News Sentiment
          7. Create Approval Token (if READY)
        """
        sym = (canonical_symbol or self.config.mt5.symbols[0]).upper()

        # Gate 0A: Kill Switch
        ks = self.storage.get_kill_switch()
        if ks["active"]:
            return PipelineResult(
                status="SKIP",
                gate="kill_switch",
                symbol=sym,
                reason=f"Kill Switch ACTIVE: {ks['reason'] or 'locked'}",
            )

        # Gate 0B: Time / Killzone Filter
        time_res = check_session_time(self.config, now_utc=now_utc)
        if not time_res.allowed:
            return PipelineResult(
                status="SKIP",
                gate="time",
                symbol=sym,
                reason=time_res.reason,
                hint=time_res.next_window,
                time_check=time_res,
            )

        # Gate 1: Calendar Blackout (Deterministic, zero RSS fetch yet)
        news_res = self.news_service.check_calendar_blackout(
            now_utc=now_utc, override_events=override_events
        )
        if news_res.blocked:
            return PipelineResult(
                status="SKIP",
                gate="news_calendar",
                symbol=sym,
                reason=news_res.reason,
                time_check=time_res,
                news=news_res,
            )

        # Gate 2: Resolve MT5 symbol + fast account/spread/circuit-breaker precheck
        resolved = self.adapter.resolve_symbol(sym)
        ok_acct, blk_reason, _ = precheck_account_gates(
            self.adapter, self.storage, self.config, sym, resolved
        )
        if not ok_acct:
            return PipelineResult(
                status="SKIP",
                gate="risk_precheck",
                symbol=sym,
                reason=blk_reason,
                time_check=time_res,
                news=news_res,
            )

        # Gate 3: Stage 1 SCAN (M15 Bias + Key Zones)
        scan_res, _htf_candles, ltf_candles = run_scan(self.adapter, self.config, sym)
        if scan_res.bias == "NEUTRAL" or not scan_res.zones:
            return PipelineResult(
                status="SKIP",
                gate="scan",
                symbol=sym,
                reason=scan_res.reason or "No actionable M15 structure/zones",
                time_check=time_res,
                news=news_res,
                scan=scan_res,
            )

        # Gate 4: Stage 4 ENTRY (Breakout & Retest + Candlestick confirmation on M5/M1)
        sym_info = self.adapter.get_symbol_info(resolved)
        micro_candles = self.adapter.get_candles(
            resolved, self.config.strategy.micro_timeframe, self.config.strategy.micro_bars
        )
        setup, entry_fail = evaluate_entry_setup(
            scan_res, ltf_candles, sym_info, self.config, micro_candles=micro_candles
        )
        if setup is None:
            return PipelineResult(
                status="SKIP",
                gate="entry",
                symbol=sym,
                reason=entry_fail,
                time_check=time_res,
                news=news_res,
                scan=scan_res,
            )

        # Gate 5: Stage 5 RISK (Exact Lot Size & Hard Gates)
        risk_res = evaluate_risk(self.adapter, self.storage, self.config, setup)
        if not risk_res.passed:
            return PipelineResult(
                status="SKIP",
                gate="risk",
                symbol=sym,
                reason=risk_res.block_reason,
                time_check=time_res,
                news=news_res,
                scan=scan_res,
                setup=setup,
                risk=risk_res,
            )

        # Dedup check (prevent spamming same setup within window)
        dedup_hash = self.storage.compute_dedup_hash(
            setup.symbol, setup.side, setup.zone.mid, setup.pattern
        )
        if not skip_dedup and self.storage.is_duplicate_signal(
            dedup_hash, self.config.alerts.dedup_window_minutes
        ):
            return PipelineResult(
                status="SKIP",
                gate="dedup",
                symbol=sym,
                reason=f"Duplicate {setup.side} setup already alerted within {self.config.alerts.dedup_window_minutes}m",
                time_check=time_res,
                scan=scan_res,
                setup=setup,
                risk=risk_res,
            )

        # Gate 6: Attach filtered <=5 RSS headlines ONLY now that setup + risk passed!
        self.news_service.attach_headlines_for_ai_review(
            news_res, now_utc=now_utc, override_headlines=override_headlines
        )

        # Render PNG chart snapshot
        chart_path: str | None = None
        if self.config.alerts.attach_chart_png:
            out_png = self.config.charts_dir / f"{setup.setup_id}.png"
            render_setup_chart(
                candles=ltf_candles,
                setup=setup,
                zones=scan_res.zones,
                output_path=out_png,
            )
            chart_path = str(out_png)

        # Evaluate AI News Sentiment verdict if supplied by Antigravity Agent
        if ai_news_risk == "BLOCK":
            news_res.ai_risk_level = "BLOCK"
            news_res.ai_risk_reason = ai_news_reason or "Blocked by AI news sentiment"
            self.storage.append_journal(
                "AI_NEWS_BLOCK", f"{setup.resolved_symbol} {setup.side}: {news_res.ai_risk_reason}"
            )
            return PipelineResult(
                status="SKIP",
                gate="news_ai",
                symbol=sym,
                reason=news_res.ai_risk_reason,
                chart_path=chart_path,
                time_check=time_res,
                news=news_res,
                scan=scan_res,
                setup=setup,
                risk=risk_res,
            )

        if ai_news_risk in ("CLEAR", "CAUTION"):
            news_res.ai_risk_level = ai_news_risk
            news_res.ai_risk_reason = ai_news_reason
        elif not news_res.headlines:
            # No breaking macro headlines found -> automatically CLEAR (saves extra LLM round!)
            news_res.ai_risk_level = "CLEAR"
            news_res.ai_risk_reason = "No relevant breaking headlines in lookback window"

        # Record signal & issue one-time approval token
        self.storage.record_signal(dedup_hash, setup.symbol, setup.side, setup.setup_id)
        payload = {
            "setup": setup.model_dump(mode="json"),
            "risk": risk_res.model_dump(mode="json"),
            "news": news_res.to_compact(),
            "session": time_res.session,
            "chart_path": chart_path,
        }
        approval_token = self.storage.create_approval(
            setup.setup_id,
            setup.symbol,
            payload,
            self.config.execution.approval_ttl_seconds,
        )

        self.storage.append_journal(
            "SETUP_READY",
            f"{setup.setup_id} {setup.side} {setup.resolved_symbol} {risk_res.lot_size} lot "
            f"@ {setup.entry:.2f} SL {setup.sl:.2f} TP1 {setup.tp1:.2f} TP2 {setup.tp2:.2f} "
            f"| AI News: {news_res.ai_risk_level}",
        )

        status: Literal["READY", "NEEDS_AI_NEWS_REVIEW"] = (
            "NEEDS_AI_NEWS_REVIEW" if news_res.ai_risk_level == "PENDING" else "READY"
        )
        return PipelineResult(
            status=status,
            gate="ready",
            symbol=sym,
            reason=setup.reason,
            approval_token=approval_token,
            chart_path=chart_path,
            time_check=time_res,
            news=news_res,
            scan=scan_res,
            setup=setup,
            risk=risk_res,
        )

    def execute_approved_order(
        self,
        approval_token: str,
        *,
        dry_run: bool | None = None,
    ) -> dict[str, Any]:
        """Validate Kill Switch + Approval Token + Live Spread, then send Market Order."""
        ks = self.storage.get_kill_switch()
        if ks["active"]:
            return {
                "ok": False,
                "error": f"Kill Switch ACTIVE: {ks['reason'] or 'locked'}",
            }

        approval = self.storage.get_approval(approval_token)
        if not approval:
            return {"ok": False, "error": f"Unknown approval_token: {approval_token}"}

        valid, err = self.storage.is_approval_valid(approval)
        if not valid:
            return {"ok": False, "error": err}

        payload = approval["payload"]
        setup = payload["setup"]
        risk = payload["risk"]

        # Re-check spread & open positions right before execution
        ok_acct, blk_reason, _ = precheck_account_gates(
            self.adapter,
            self.storage,
            self.config,
            setup["symbol"],
            setup["resolved_symbol"],
        )
        if not ok_acct:
            return {"ok": False, "error": f"Pre-execution check failed: {blk_reason}"}

        effective_dry_run = (
            dry_run if dry_run is not None else (self.config.execution.mode == "dry_run")
        )
        comment = f"{self.config.plugin.comment_prefix}_{setup['setup_id'][-6:]}"

        if effective_dry_run:
            order_res = OrderResult(
                success=True,
                ticket=None,
                price=float(setup["entry"]),
                volume=float(risk["lot_size"]),
                dry_run=True,
                message="Simulated dry-run execution (no live MT5 order sent)",
            )
        else:
            order_res = self.adapter.place_market_order(
                symbol=setup["resolved_symbol"],
                side=setup["side"],
                volume=float(risk["lot_size"]),
                sl=float(setup["sl"]),
                tp=float(setup["tp2"]),
                magic=self.config.plugin.magic_number,
                comment=comment,
                slippage_points=self.config.execution.slippage_points,
            )

        if not order_res.success:
            return {"ok": False, "error": order_res.message}

        self.storage.update_approval_status(approval_token, "EXECUTED")
        self.storage.record_trade_open(
            ticket=order_res.ticket,
            setup_id=setup["setup_id"],
            symbol=setup["symbol"],
            resolved_symbol=setup["resolved_symbol"],
            side=setup["side"],
            volume=order_res.volume,
            entry_price=order_res.price,
            sl=float(setup["sl"]),
            tp1=float(setup["tp1"]),
            tp2=float(setup["tp2"]),
            risk_amount=float(risk["risk_amount"]),
            dry_run=order_res.dry_run,
            notes=setup["pattern"],
        )

        return {
            "ok": True,
            "ticket": order_res.ticket,
            "sym": setup["resolved_symbol"],
            "side": setup["side"],
            "vol": order_res.volume,
            "px": round(order_res.price, 3),
            "sl": setup["sl"],
            "tp1": setup["tp1"],
            "tp2": setup["tp2"],
            "dry": order_res.dry_run,
            "msg": order_res.message,
        }
