"""Stage 7 (ALERT): Telegram Bot Client with PNG Chart Snapshot, Inline Approve/Reject, and /kill."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from forex_daytrade.config import AppConfig


def format_setup_caption(payload: dict[str, Any], approval_token: str | None = None) -> str:
    """Format a concise, scannable Telegram Trade Card (HTML mode)."""
    setup = payload["setup"]
    risk = payload["risk"]
    news = payload.get("news", {})
    session = payload.get("session", "Killzone")
    emoji = "🟢" if setup["side"] == "BUY" else "🔴"
    ai_tag = news.get("ai", "PENDING")

    lines = [
        f"{emoji} <b>{setup['side']} {setup['resolved_symbol']}</b> ({setup['confirm_tf']})",
        f"📐 <b>Pattern:</b> {setup['pattern']}",
        f"🎯 <b>Entry:</b> <code>{setup['entry']:.2f}</code> | <b>SL:</b> <code>{setup['sl']:.2f}</code> ({setup['sl_points']} pts)",
        f"💰 <b>TP1 (1R):</b> <code>{setup['tp1']:.2f}</code> | <b>TP2 ({setup['rr_tp2']}R):</b> <code>{setup['tp2']:.2f}</code>",
        f"⚖️ <b>Lot:</b> <code>{risk['lot_size']}</code> (Risk ${risk['risk_amount']:.2f} / {risk['risk_pct']}% | Spd {risk['spread_points']}pt)",
        f"🕒 <b>Session:</b> {session} | 📰 <b>News AI:</b> {ai_tag}",
    ]
    if news.get("hl"):
        lines.append("🗞️ <i>Top headlines:</i> " + " • ".join(news["hl"][:2]))
    if approval_token:
        lines.append(f"🔑 <code>{approval_token}</code>")
    return "\n".join(lines)


class TelegramClient:
    """Lightweight sync HTTP client for Telegram Bot API (zero extra SDK bloat)."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.token = config.alerts.telegram_bot_token
        self.chat_id = config.alerts.telegram_chat_id
        self.base_url = f"https://api.telegram.org/bot{self.token}" if self.token else ""

    @property
    def configured(self) -> bool:
        return bool(self.config.alerts.telegram_enabled and self.token and self.chat_id)

    def send_message(
        self,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        chat_id: str | None = None,
    ) -> dict[str, Any]:
        if not self.configured:
            return {"ok": False, "skipped": True, "reason": "Telegram not configured"}
        target_chat = chat_id or self.chat_id
        data: dict[str, Any] = {
            "chat_id": target_chat,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            data["reply_markup"] = reply_markup
        resp = httpx.post(f"{self.base_url}/sendMessage", json=data, timeout=10.0)
        resp.raise_for_status()
        return resp.json()

    def send_photo(
        self,
        photo_path: Path,
        caption: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        chat_id: str | None = None,
    ) -> dict[str, Any]:
        if not self.configured:
            return {"ok": False, "skipped": True, "reason": "Telegram not configured"}
        target_chat = chat_id or self.chat_id
        data: dict[str, Any] = {
            "chat_id": target_chat,
            "caption": caption[:1024],
            "parse_mode": "HTML",
        }
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup)
        with photo_path.open("rb") as fh:
            resp = httpx.post(
                f"{self.base_url}/sendPhoto",
                data=data,
                files={"photo": (photo_path.name, fh, "image/png")},
                timeout=15.0,
            )
        resp.raise_for_status()
        return resp.json()

    def send_setup_alert(
        self,
        payload: dict[str, Any],
        approval_token: str,
        *,
        include_buttons: bool = True,
    ) -> dict[str, Any]:
        caption = format_setup_caption(payload, approval_token)
        reply_markup = None
        if include_buttons and self.config.alerts.include_approve_buttons:
            reply_markup = {
                "inline_keyboard": [
                    [
                        {
                            "text": "✅ Approve & Execute",
                            "callback_data": f"approve:{approval_token}",
                        },
                        {
                            "text": "❌ Reject",
                            "callback_data": f"reject:{approval_token}",
                        },
                    ],
                    [
                        {
                            "text": "🛑 KILL SWITCH",
                            "callback_data": "cmd:kill",
                        }
                    ],
                ]
            }

        chart_str = payload.get("chart_path")
        if chart_str and Path(chart_str).exists():
            return self.send_photo(Path(chart_str), caption, reply_markup=reply_markup)
        return self.send_message(caption, reply_markup=reply_markup)

    def get_updates(self, offset: int | None = None, timeout: int = 2) -> list[dict[str, Any]]:
        if not self.configured:
            return []
        params: dict[str, Any] = {"timeout": timeout, "allowed_updates": ["message", "callback_query"]}
        if offset is not None:
            params["offset"] = offset
        resp = httpx.get(
            f"{self.base_url}/getUpdates", params=params, timeout=timeout + 5.0
        )
        resp.raise_for_status()
        data = resp.json()
        return data.get("result", []) if data.get("ok") else []

    def answer_callback_query(self, callback_id: str, text: str) -> None:
        if not self.configured:
            return
        try:
            httpx.post(
                f"{self.base_url}/answerCallbackQuery",
                json={"callback_query_id": callback_id, "text": text[:200]},
                timeout=5.0,
            )
        except Exception:
            pass
