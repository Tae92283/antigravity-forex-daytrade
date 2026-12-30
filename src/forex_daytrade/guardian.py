"""Zero-Token Local Trade Guardian: Real-time Partial TP 1R, BE Move, Pre-News Guard, and Telegram /kill."""

from __future__ import annotations

import logging
import signal
import time
from typing import Any

from forex_daytrade.config import AppConfig, load_config
from forex_daytrade.mt5_adapter import MT5Adapter, build_mt5_adapter
from forex_daytrade.pipeline.exit_manager import ExitManager
from forex_daytrade.pipeline.news import NewsService
from forex_daytrade.pipeline.orchestrator import PipelineOrchestrator
from forex_daytrade.storage import TradingStorage
from forex_daytrade.telegram_client import TelegramClient

logger = logging.getLogger("forex_daytrade.guardian")


class TradeGuardian:
    """Runs purely in local Python (0 LLM tokens) alongside Windows MT5."""

    def __init__(
        self,
        config: AppConfig,
        adapter: MT5Adapter | None = None,
        storage: TradingStorage | None = None,
        telegram: TelegramClient | None = None,
    ) -> None:
        self.config = config
        self.adapter = adapter or build_mt5_adapter(config)
        self.storage = storage or TradingStorage(config)
        self.news_service = NewsService(config)
        self.exit_manager = ExitManager(
            self.adapter, self.storage, self.news_service, config
        )
        self.orchestrator = PipelineOrchestrator(
            self.adapter, self.storage, self.news_service, config
        )
        self.telegram = telegram or TelegramClient(config)
        self._running = False
        self._tg_offset: int | None = None
        self._last_local_scan = 0.0

    def handle_telegram_update(self, update: dict[str, Any]) -> str | None:
        """Process a single Telegram message or inline callback button."""
        # Security: only accept commands from configured chat_id
        allowed_chat = str(self.config.alerts.telegram_chat_id or "").strip()

        if "callback_query" in update:
            cb = update["callback_query"]
            cb_id = cb["id"]
            chat_id = str(cb.get("message", {}).get("chat", {}).get("id", ""))
            if allowed_chat and chat_id != allowed_chat:
                return None
            data = str(cb.get("data", ""))

            if data == "cmd:kill":
                self.storage.set_kill_switch(True, "Triggered via Telegram inline button")
                self.telegram.answer_callback_query(cb_id, "🛑 Kill Switch ACTIVATED")
                self.telegram.send_message("🛑 <b>KILL SWITCH ACTIVATED</b> — All new entries blocked.")
                return "kill"

            if data.startswith("reject:"):
                token = data.split(":", 1)[1]
                self.storage.update_approval_status(token, "REJECTED")
                self.telegram.answer_callback_query(cb_id, "❌ Setup rejected")
                self.telegram.send_message(f"❌ Setup <code>{token}</code> rejected.")
                return "reject"

            if data.startswith("approve:"):
                token = data.split(":", 1)[1]
                res = self.orchestrator.execute_approved_order(token)
                if res.get("ok"):
                    self.telegram.answer_callback_query(cb_id, "✅ Order executed!")
                    tag = "[DRY RUN] " if res.get("dry") else ""
                    self.telegram.send_message(
                        f"✅ <b>{tag}EXECUTED {res['side']} {res['sym']}</b>\n"
                        f"Vol: <code>{res['vol']}</code> @ <code>{res['px']}</code> | "
                        f"SL <code>{res['sl']}</code> | TP2 <code>{res['tp2']}</code>"
                    )
                    return "approve_ok"
                err = res.get("error", "Unknown error")
                self.telegram.answer_callback_query(cb_id, f"⚠️ {err}")
                self.telegram.send_message(f"⚠️ Execution blocked: {err}")
                return "approve_err"

        if "message" in update:
            msg = update["message"]
            chat_id = str(msg.get("chat", {}).get("id", ""))
            if allowed_chat and chat_id != allowed_chat:
                return None
            text = str(msg.get("text", "")).strip()
            cmd = text.split()[0].lower() if text else ""

            if cmd == "/kill":
                reason = text[5:].strip() or "Telegram /kill command"
                self.storage.set_kill_switch(True, reason)
                self.telegram.send_message(f"🛑 <b>KILL SWITCH ACTIVATED</b> ({reason})")
                return "kill"

            if cmd == "/resume":
                self.storage.set_kill_switch(False, "Telegram /resume command")
                self.telegram.send_message("🟢 <b>KILL SWITCH DEACTIVATED</b> — Trading resumed.")
                return "resume"

            if cmd == "/closeall":
                res = self.exit_manager.check_and_manage_all(action="close_all")
                self.telegram.send_message(
                    f"🧹 <b>CLOSE ALL</b>: {len(res['actions'])} positions closed."
                )
                return "closeall"

            if cmd in ("/status", "/positions"):
                ks = self.storage.get_kill_switch()
                pos = self.exit_manager.check_and_manage_all(action="check")
                acct = self.adapter.get_account_info()
                self.telegram.send_message(
                    f"📊 <b>Guardian Status</b>\n"
                    f"Mode: <code>{self.config.execution.mode}</code> | "
                    f"KillSwitch: <b>{'ON' if ks['active'] else 'OFF'}</b>\n"
                    f"Balance: <code>${acct.balance:.2f}</code> | Equity: <code>${acct.equity:.2f}</code>\n"
                    f"Open Positions: <code>{pos['open']}</code>"
                )
                return "status"

        return None

    def run_once(self) -> dict[str, Any]:
        """Run one Guardian tick: manage exits, poll Telegram, optional 0-token local scan."""
        exit_res = self.exit_manager.check_and_manage_all(action="check")
        for act in exit_res.get("actions", []):
            if act.get("ok"):
                self.telegram.send_message(
                    f"🛡️ <b>Guardian Exit Action</b>: #{act['ticket']} → <code>{act['act']}</code>"
                )

        tg_events: list[str] = []
        if self.telegram.configured:
            try:
                updates = self.telegram.get_updates(
                    offset=self._tg_offset,
                    timeout=self.config.guardian.telegram_poll_seconds,
                )
                for upd in updates:
                    self._tg_offset = int(upd["update_id"]) + 1
                    handled = self.handle_telegram_update(upd)
                    if handled:
                        tg_events.append(handled)
            except Exception as exc:
                logger.warning("Telegram poll error: %s", exc)

        # Optional 0-token local scanner (alerts Telegram with Approve buttons when setup appears)
        local_scans: list[dict[str, Any]] = []
        now_ts = time.time()
        if (
            self.config.guardian.local_auto_scan_enabled
            and (now_ts - self._last_local_scan)
            >= self.config.guardian.local_scan_interval_seconds
        ):
            self._last_local_scan = now_ts
            for sym in self.config.mt5.symbols:
                res = self.orchestrator.run_full(canonical_symbol=sym)
                local_scans.append(res.to_compact_dict())
                if res.status in ("READY", "NEEDS_AI_NEWS_REVIEW") and res.approval_token:
                    approval = self.storage.get_approval(res.approval_token)
                    if approval and self.telegram.configured:
                        self.telegram.send_setup_alert(
                            approval["payload"], res.approval_token, include_buttons=True
                        )

        self.storage.update_guardian_heartbeat(
            {
                "open_positions": exit_res["open"],
                "adapter": self.config.mt5.adapter,
                "mode": self.config.execution.mode,
            }
        )
        return {"exit": exit_res, "tg_events": tg_events, "local_scans": local_scans}

    def run_forever(self) -> None:
        self._running = True

        def _stop(_sig: int, _frame: Any) -> None:
            self._running = False

        signal.signal(signal.SIGINT, _stop)
        signal.signal(signal.SIGTERM, _stop)

        logger.info(
            "TradeGuardian started (adapter=%s, mode=%s, poll=%ss)",
            self.config.mt5.adapter,
            self.config.execution.mode,
            self.config.guardian.poll_interval_seconds,
        )
        while self._running:
            try:
                self.run_once()
            except Exception as exc:
                logger.exception("Guardian tick error: %s", exc)
            time.sleep(self.config.guardian.poll_interval_seconds)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )
    cfg = load_config()
    TradeGuardian(cfg).run_forever()


if __name__ == "__main__":
    main()
