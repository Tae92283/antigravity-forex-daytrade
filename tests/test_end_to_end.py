"""End-to-end tests: Full 7-stage flow through 5 Consolidated MCP Tools + Stdio Handshake."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from forex_daytrade.config import AppConfig
from forex_daytrade.mcp_server import build_runtime, create_mcp_server
from forex_daytrade.models import NewsHeadline
from forex_daytrade.mt5_adapter.mock import MockMT5Adapter


def _bangkok_utc(hour: int, minute: int) -> datetime:
    return datetime(2026, 12, 30, hour, minute, tzinfo=ZoneInfo("Asia/Bangkok")).astimezone(
        timezone.utc
    )


def test_full_end_to_end_via_mcp_tools(tmp_path: Path) -> None:
    cfg = AppConfig()
    cfg.plugin.data_dir = str(tmp_path / "data")
    cfg.mt5.adapter = "mock"
    cfg.execution.mode = "manual_confirm"
    cfg.alerts.telegram_enabled = False

    adapter = MockMT5Adapter(cfg, scenario="bullish_retest", balance=10000.0, spread_points=15)
    runtime = build_runtime(config=cfg, adapter=adapter)
    _, tools = create_mcp_server(runtime=runtime)

    # Confirm strictly 5 consolidated tools for minimal prompt token overhead
    assert set(tools.keys()) == {
        "run_pipeline",
        "execute_order",
        "manage_positions",
        "send_alert",
        "control_bot",
    }

    # 1. Run orchestrator with active Killzone + clear calendar + 2 headlines -> NEEDS_AI_NEWS_REVIEW
    headlines = [
        NewsHeadline(title="Fed speakers stay neutral ahead of year-end", source="forexlive"),
        NewsHeadline(title="Gold holds above 2650 on steady demand", source="kitco"),
    ]
    res = runtime.orchestrator.run_full(
        canonical_symbol="XAUUSD",
        now_utc=_bangkok_utc(20, 15),
        override_events=[],
        override_headlines=headlines,
    )
    assert res.status == "NEEDS_AI_NEWS_REVIEW"
    assert res.approval_token is not None
    assert res.chart_path is not None and Path(res.chart_path).exists()
    assert res.news is not None and len(res.news.headlines) == 2

    # 2. AI News BLOCK test (with skip_dedup=True)
    blocked = runtime.orchestrator.run_full(
        canonical_symbol="XAUUSD",
        now_utc=_bangkok_utc(20, 16),
        ai_news_risk="BLOCK",
        ai_news_reason="Surprise Fed emergency speech",
        override_events=[],
        override_headlines=headlines,
        skip_dedup=True,
    )
    assert blocked.status == "SKIP"
    assert blocked.gate == "news_ai"

    # 3. Execute live mock order via MCP execute_order tool
    exec_out = json.loads(tools["execute_order"](approval_token=res.approval_token, dry_run=False))
    assert exec_out["ok"] is True
    assert exec_out["side"] == "BUY"
    assert exec_out["vol"] > 0
    ticket = exec_out["ticket"]
    assert ticket is not None

    # Reusing the same one-time approval token must fail
    replay = json.loads(tools["execute_order"](approval_token=res.approval_token, dry_run=False))
    assert replay["ok"] is False

    # 4. Move mock price to TP1 (1R) and run manage_positions tool -> Partial TP + BE move
    adapter.set_mock_price("XAUUSDm", float(exec_out["tp1"]) + 0.10)
    pos_out = json.loads(tools["manage_positions"](action="check"))
    assert pos_out["open"] == 1
    assert any("partial_tp" in a["act"] or "move_be" in a["act"] for a in pos_out["actions"])

    # 5. Emergency Kill Switch + Close All via control_bot
    kill_out = json.loads(
        tools["control_bot"](action="kill", reason="E2E test complete", close_all=True)
    )
    assert kill_out["kill_switch"]["active"] is True
    assert adapter.get_open_positions(magic=cfg.plugin.magic_number) == []

    # 6. Verify status & journal via control_bot
    status_out = json.loads(tools["control_bot"](action="status"))
    assert status_out["kill"] is True
    assert status_out["open"] == 0

    journal_out = json.loads(tools["control_bot"](action="journal", days=1))
    assert journal_out["closed"] >= 1


def test_mcp_stdio_protocol_handshake(tmp_path: Path) -> None:
    """Verify real MCP stdio server responds to JSON-RPC initialize & tools/list."""
    env = os.environ.copy()
    env["MT5_ADAPTER"] = "mock"
    env["FOREX_DAYTRADE_DATA_DIR"] = str(tmp_path / "stdio_data")
    env["PYTHONUTF8"] = "1"

    proc = subprocess.Popen(
        [sys.executable, "-m", "forex_daytrade.mcp_server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None
    try:
        init_req = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "1.0"},
            },
        }
        proc.stdin.write(json.dumps(init_req) + "\n")
        proc.stdin.flush()
        init_line = proc.stdout.readline()
        init_resp = json.loads(init_line)
        assert init_resp["id"] == 1
        assert "result" in init_resp

        # Send initialized notification
        proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
        )
        # Request tools/list
        proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            + "\n"
        )
        proc.stdin.flush()
        tools_line = proc.stdout.readline()
        tools_resp = json.loads(tools_line)
        tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
        assert tool_names == {
            "run_pipeline",
            "execute_order",
            "manage_positions",
            "send_alert",
            "control_bot",
        }
    finally:
        proc.terminate()
        proc.wait(timeout=5)
