"""Tests for Antigravity plugin JSON manifests and PreToolUse safety hook script."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from forex_daytrade.config import AppConfig
from forex_daytrade.storage import TradingStorage

REPO_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_DIR = REPO_ROOT / "plugins" / "forex-daytrade"
HOOK_SCRIPT = PLUGIN_DIR / "scripts" / "pre_order_guard.py"


def _run_hook(payload: dict, data_dir: Path, extra_env: dict[str, str] | None = None) -> dict:
    env = os.environ.copy()
    env["FOREX_DAYTRADE_DATA_DIR"] = str(data_dir)
    env["PLUGIN_ROOT"] = str(PLUGIN_DIR)
    env.pop("FOREX_EXECUTION_MODE", None)
    if extra_env:
        env.update(extra_env)

    proc = subprocess.run(
        [sys.executable, str(HOOK_SCRIPT)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        env=env,
        cwd=str(PLUGIN_DIR),
        check=False,
    )
    assert proc.returncode == 0, f"Hook failed: {proc.stderr}"
    return json.loads(proc.stdout.strip())


def test_plugin_manifests_valid() -> None:
    plugin_json = json.loads((PLUGIN_DIR / "plugin.json").read_text(encoding="utf-8"))
    assert plugin_json["name"] == "forex-daytrade"

    mcp_json = json.loads((PLUGIN_DIR / "mcp_config.json").read_text(encoding="utf-8"))
    assert "forex-daytrade" in mcp_json["mcpServers"]
    assert mcp_json["mcpServers"]["forex-daytrade"]["args"] == [
        "-m",
        "forex_daytrade.mcp_server",
    ]

    hooks_json = json.loads((PLUGIN_DIR / "hooks.json").read_text(encoding="utf-8"))
    gate = hooks_json["live-order-safety-gate"]
    assert gate["enabled"] is True
    assert gate["PreToolUse"][0]["matcher"] == ".*execute_order.*"


def test_pre_order_hook_decisions(tmp_path: Path) -> None:
    cfg = AppConfig()
    cfg.plugin.data_dir = str(tmp_path / "data")
    cfg.execution.mode = "manual_confirm"
    storage = TradingStorage(cfg)

    sample_payload = {
        "hookEventName": "PreToolUse",
        "toolCall": {
            "id": "toolu_01",
            "name": "forex_daytrade__execute_order",
            "args": {"approval_token": "apv_123456"},
        },
    }

    # 1. Kill Switch OFF + manual_confirm -> force_ask
    out1 = _run_hook(sample_payload, cfg.resolved_data_dir)
    assert out1["decision"] == "force_ask"
    assert "apv_123456" in out1["reason"]

    # 2. Kill Switch ACTIVE -> hard deny
    storage.set_kill_switch(True, "Emergency volatility stop")
    out2 = _run_hook(sample_payload, cfg.resolved_data_dir)
    assert out2["decision"] == "deny"
    assert "Emergency volatility stop" in out2["reason"]

    # 3. Kill Switch OFF + dry_run=True arg -> allow
    storage.set_kill_switch(False, "Resumed")
    dry_payload = {
        "hookEventName": "PreToolUse",
        "toolCall": {
            "id": "toolu_02",
            "name": "execute_order",
            "args": {"approval_token": "apv_123456", "dry_run": True},
        },
    }
    out3 = _run_hook(dry_payload, cfg.resolved_data_dir)
    assert out3["decision"] == "allow"

    # 4. Kill Switch OFF + auto_execute mode -> allow
    out4 = _run_hook(
        sample_payload,
        cfg.resolved_data_dir,
        extra_env={"FOREX_EXECUTION_MODE": "auto_execute"},
    )
    assert out4["decision"] == "allow"


def test_pre_order_hook_cli_data_dir_flag(tmp_path: Path) -> None:
    """Verify --data-dir works cleanly even when FOREX_DAYTRADE_DATA_DIR is unset."""
    cfg = AppConfig()
    cfg.plugin.data_dir = str(tmp_path / "shared_data")
    cfg.execution.mode = "manual_confirm"
    storage = TradingStorage(cfg)
    storage.set_kill_switch(True, "CLI flag test")

    env = os.environ.copy()
    env.pop("FOREX_DAYTRADE_DATA_DIR", None)
    env.pop("PLUGIN_DATA", None)
    env.pop("FOREX_EXECUTION_MODE", None)

    proc = subprocess.run(
        [sys.executable, str(HOOK_SCRIPT), "--data-dir", str(cfg.resolved_data_dir)],
        input=json.dumps({"toolCall": {"name": "execute_order", "args": {"approval_token": "apv_1"}}}),
        text=True,
        capture_output=True,
        env=env,
        cwd=str(PLUGIN_DIR),
        check=False,
    )
    assert proc.returncode == 0
    out = json.loads(proc.stdout.strip())
    assert out["decision"] == "deny"
    assert "CLI flag test" in out["reason"]
