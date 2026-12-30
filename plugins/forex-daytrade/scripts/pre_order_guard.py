#!/usr/bin/env python3
"""Antigravity PreToolUse Safety Gate for execute_order (stdlib-only, <20ms).

Contract (Antigravity hooks.json PreToolUse):
- Reads camelCase JSON payload on stdin.
- Emits strict JSON on stdout:
    {"decision": "deny" | "force_ask" | "allow", "reason": "..."}
- Always exits 0 so Antigravity honors explicit deny/force_ask decisions.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any


def _parse_data_dir_arg(argv: list[str]) -> Path | None:
    for idx, token in enumerate(argv):
        if token == "--data-dir" and idx + 1 < len(argv):
            return Path(argv[idx + 1])
        if token.startswith("--data-dir="):
            return Path(token.split("=", 1)[1])
    return None


def _find_kill_switch_file(cli_data_dir: Path | None = None) -> Path | None:
    candidates: list[Path] = []
    if cli_data_dir is not None:
        candidates.append(cli_data_dir / "kill_switch.json")
    for env_key in ("FOREX_DAYTRADE_DATA_DIR", "PLUGIN_DATA"):
        val = os.getenv(env_key)
        if val:
            candidates.append(Path(val) / "kill_switch.json")

    # Repo/plugin local fallback
    plugin_root = Path(os.getenv("PLUGIN_ROOT", Path(__file__).resolve().parents[1]))
    candidates.extend(
        [
            plugin_root / "data" / "kill_switch.json",
            plugin_root.parents[1] / "data" / "kill_switch.json",
            Path.cwd() / "data" / "kill_switch.json",
        ]
    )
    for c in candidates:
        if c.exists():
            return c
    return None


def _read_execution_mode(ks_data: dict[str, Any]) -> str:
    env_mode = os.getenv("FOREX_EXECUTION_MODE", "").strip().lower()
    if env_mode in ("dry_run", "manual_confirm", "auto_execute"):
        return env_mode
    ks_mode = str(ks_data.get("execution_mode", "")).strip().lower()
    if ks_mode in ("dry_run", "manual_confirm", "auto_execute"):
        return ks_mode
    # Fail-safe default: require manual confirmation
    return "manual_confirm"


def evaluate_hook(
    payload: dict[str, Any], *, cli_data_dir: Path | None = None
) -> dict[str, str]:
    ks_data: dict[str, Any] = {}
    ks_file = _find_kill_switch_file(cli_data_dir)
    if ks_file is not None:
        try:
            ks_data = json.loads(ks_file.read_text(encoding="utf-8"))
        except Exception:
            return {
                "decision": "deny",
                "reason": "Safety gate: kill_switch.json is unreadable — blocking order.",
            }

    if bool(ks_data.get("active", False)):
        reason = str(ks_data.get("reason", "")).strip() or "Kill Switch is ACTIVE"
        return {
            "decision": "deny",
            "reason": f"BLOCKED by Kill Switch: {reason}",
        }

    tool_call = payload.get("toolCall") or {}
    args = tool_call.get("args") or {}
    if args.get("dry_run") is True:
        return {
            "decision": "allow",
            "reason": "Dry-run order allowed (no live MT5 execution).",
        }

    mode = _read_execution_mode(ks_data)
    if mode == "dry_run":
        return {
            "decision": "allow",
            "reason": "Config execution.mode=dry_run (simulated execution).",
        }

    if mode == "auto_execute":
        return {
            "decision": "allow",
            "reason": "Auto-execute enabled and Kill Switch is OFF.",
        }

    token = args.get("approval_token", "unknown")
    return {
        "decision": "force_ask",
        "reason": (
            f"Confirm LIVE MT5 order execution for approval_token={token} "
            "(execution.mode=manual_confirm)."
        ),
    }


def main() -> int:
    cli_data_dir = _parse_data_dir_arg(sys.argv[1:])
    raw = sys.stdin.read().strip()
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        payload = {}

    result = evaluate_hook(payload, cli_data_dir=cli_data_dir)
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
