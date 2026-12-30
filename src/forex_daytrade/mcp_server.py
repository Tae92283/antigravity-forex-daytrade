"""Token-Optimized MCP Server exposing 5 consolidated tools for Antigravity."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal

try:
    from mcp.server import MCPServer as _MCPServerClass
except ImportError:  # pragma: no cover - mcp 1.x compatibility
    from mcp.server.fastmcp import FastMCP as _MCPServerClass  # type: ignore[no-redef]

from forex_daytrade.config import AppConfig, load_config
from forex_daytrade.mt5_adapter import MT5Adapter, build_mt5_adapter
from forex_daytrade.pipeline.entry import evaluate_entry_setup
from forex_daytrade.pipeline.exit_manager import ExitManager
from forex_daytrade.pipeline.news import NewsService
from forex_daytrade.pipeline.orchestrator import PipelineOrchestrator
from forex_daytrade.pipeline.risk import evaluate_risk
from forex_daytrade.pipeline.scan import run_scan
from forex_daytrade.pipeline.time_filter import check_session_time
from forex_daytrade.storage import TradingStorage
from forex_daytrade.telegram_client import TelegramClient


def _dumps_compact(data: Any) -> str:
    """Serialize to minified JSON to save LLM context tokens."""
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


@dataclass
class TradingRuntime:
    config: AppConfig
    adapter: MT5Adapter
    storage: TradingStorage
    news: NewsService
    orchestrator: PipelineOrchestrator
    exit_manager: ExitManager
    telegram: TelegramClient


def build_runtime(
    config: AppConfig | None = None,
    adapter: MT5Adapter | None = None,
) -> TradingRuntime:
    cfg = config or load_config()
    mt5_adapter = adapter or build_mt5_adapter(cfg)
    storage = TradingStorage(cfg)
    news = NewsService(cfg)
    orchestrator = PipelineOrchestrator(mt5_adapter, storage, news, cfg)
    exit_manager = ExitManager(mt5_adapter, storage, news, cfg)
    telegram = TelegramClient(cfg)
    return TradingRuntime(
        config=cfg,
        adapter=mt5_adapter,
        storage=storage,
        news=news,
        orchestrator=orchestrator,
        exit_manager=exit_manager,
        telegram=telegram,
    )


def create_mcp_server(runtime: TradingRuntime | None = None) -> tuple[Any, dict[str, Any]]:
    """Create MCP server and return (server, tool_callables_map) for easy testing."""
    rt = runtime or build_runtime()
    mcp = _MCPServerClass(name="forex-daytrade")

    @mcp.tool()
    def run_pipeline(
        symbol: str = "",
        stage: Literal["full", "scan", "news", "time", "entry", "risk"] = "full",
        ai_news_risk: Literal["", "CLEAR", "CAUTION", "BLOCK"] = "",
        ai_news_reason: str = "",
        auto_alert: bool = False,
    ) -> str:
        """Run Fail-Fast 7-stage XAUUSD/Forex pipeline (1 call). Returns compact JSON."""
        sym = (symbol or rt.config.mt5.symbols[0]).upper()

        if stage == "time":
            return _dumps_compact(check_session_time(rt.config).to_compact())

        if stage == "news":
            res = rt.news.check_calendar_blackout()
            if not res.blocked:
                rt.news.attach_headlines_for_ai_review(res)
            return _dumps_compact(res.to_compact())

        if stage == "scan":
            scan_res, _, _ = run_scan(rt.adapter, rt.config, sym)
            return _dumps_compact(scan_res.to_compact())

        if stage in ("entry", "risk"):
            scan_res, _, ltf = run_scan(rt.adapter, rt.config, sym)
            sym_info = rt.adapter.get_symbol_info(scan_res.resolved_symbol)
            micro = rt.adapter.get_candles(
                scan_res.resolved_symbol,
                rt.config.strategy.micro_timeframe,
                rt.config.strategy.micro_bars,
            )
            setup, fail = evaluate_entry_setup(
                scan_res, ltf, sym_info, rt.config, micro_candles=micro
            )
            if setup is None:
                return _dumps_compact({"status": "SKIP", "gate": "entry", "sym": sym, "rsn": fail})
            if stage == "entry":
                return _dumps_compact(setup.to_compact())
            risk_res = evaluate_risk(rt.adapter, rt.storage, rt.config, setup)
            return _dumps_compact(
                {"entry": setup.to_compact(), "risk": risk_res.to_compact()}
            )

        # Default: full Fail-Fast pipeline
        ai_arg = ai_news_risk if ai_news_risk in ("CLEAR", "CAUTION", "BLOCK") else None
        result = rt.orchestrator.run_full(
            canonical_symbol=sym,
            ai_news_risk=ai_arg,  # type: ignore[arg-type]
            ai_news_reason=ai_news_reason,
        )

        if auto_alert and result.status in ("READY", "NEEDS_AI_NEWS_REVIEW") and result.approval_token:
            approval = rt.storage.get_approval(result.approval_token)
            if approval and rt.telegram.configured:
                tg_res = rt.telegram.send_setup_alert(
                    approval["payload"], result.approval_token, include_buttons=True
                )
                result.alert_sent = bool(tg_res.get("ok"))

        return _dumps_compact(result.to_compact_dict())

    @mcp.tool()
    def execute_order(
        approval_token: str,
        dry_run: bool | None = None,
    ) -> str:
        """Execute an approved MT5 market order (guarded by Kill Switch & PreToolUse hook)."""
        res = rt.orchestrator.execute_approved_order(approval_token, dry_run=dry_run)
        return _dumps_compact(res)

    @mcp.tool()
    def manage_positions(
        action: Literal["check", "partial_tp", "move_be", "pre_news", "close_all"] = "check",
        ticket: int | None = None,
    ) -> str:
        """Manage open MT5 positions: check, partial_tp @ 1R, move_be, pre_news, or close_all."""
        res = rt.exit_manager.check_and_manage_all(action=action, ticket=ticket)
        return _dumps_compact(res)

    @mcp.tool()
    def send_alert(
        setup_id: str,
        include_buttons: bool = True,
    ) -> str:
        """Send Telegram Trade Card + PNG chart snapshot for a ready setup_id."""
        approval = rt.storage.get_approval_by_setup_id(setup_id)
        if not approval:
            return _dumps_compact({"ok": False, "error": f"setup_id not found: {setup_id}"})
        if not rt.telegram.configured:
            return _dumps_compact(
                {
                    "ok": False,
                    "skipped": True,
                    "rsn": "Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env",
                    "chart": approval["payload"].get("chart_path"),
                }
            )
        res = rt.telegram.send_setup_alert(
            approval["payload"], approval["token"], include_buttons=include_buttons
        )
        return _dumps_compact({"ok": bool(res.get("ok")), "setup_id": setup_id})

    @mcp.tool()
    def control_bot(
        action: Literal["status", "kill", "resume", "journal", "guardian_status"] = "status",
        reason: str = "",
        days: int = 7,
        close_all: bool = False,
    ) -> str:
        """Bot controls: status, kill switch on/off, trade journal stats, or guardian_status."""
        if action == "kill":
            ks = rt.storage.set_kill_switch(True, reason or "MCP kill switch")
            closed = (
                rt.exit_manager.check_and_manage_all(action="close_all")
                if close_all
                else None
            )
            out: dict[str, Any] = {"kill_switch": ks}
            if closed is not None:
                out["closed"] = closed["actions"]
            return _dumps_compact(out)

        if action == "resume":
            ks = rt.storage.set_kill_switch(False, reason or "MCP resume")
            return _dumps_compact({"kill_switch": ks})

        if action == "journal":
            return _dumps_compact(rt.storage.get_journal_summary(days=days))

        if action == "guardian_status":
            return _dumps_compact(
                {
                    "guardian": rt.storage.get_guardian_heartbeat(),
                    "mt5_ok": rt.adapter.is_connected(),
                    "adapter": rt.config.mt5.adapter,
                }
            )

        # Default: status
        acct = rt.adapter.get_account_info()
        ks = rt.storage.get_kill_switch()
        pos = rt.adapter.get_open_positions(magic=rt.config.plugin.magic_number)
        return _dumps_compact(
            {
                "mode": rt.config.execution.mode,
                "adapter": rt.config.mt5.adapter,
                "mt5_ok": rt.adapter.is_connected(),
                "kill": ks["active"],
                "bal": acct.balance,
                "eq": acct.equity,
                "open": len(pos),
                "guardian": rt.storage.get_guardian_heartbeat().get("running", False),
                "tg_ok": rt.telegram.configured,
            }
        )

    tools_map = {
        "run_pipeline": run_pipeline,
        "execute_order": execute_order,
        "manage_positions": manage_positions,
        "send_alert": send_alert,
        "control_bot": control_bot,
    }
    return mcp, tools_map


def main() -> None:
    server, _ = create_mcp_server()
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
