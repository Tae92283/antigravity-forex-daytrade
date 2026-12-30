"""SQLite persistence, Kill Switch file sync, approval tokens, and Markdown Journal."""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from forex_daytrade.config import AppConfig


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


class TradingStorage:
    """Thread/process-safe SQLite storage + Markdown daily trade journal."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.db_path: Path = config.db_path
        self.kill_switch_file: Path = config.kill_switch_file
        self.journal_dir: Path = config.journal_dir
        self._init_db()
        self._ensure_kill_switch_file()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kv_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS signal_dedup (
                    dedup_hash TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    setup_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS pending_approvals (
                    token TEXT PRIMARY KEY,
                    setup_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticket INTEGER,
                    setup_id TEXT,
                    symbol TEXT NOT NULL,
                    resolved_symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    initial_volume REAL NOT NULL,
                    remaining_volume REAL NOT NULL,
                    entry_price REAL NOT NULL,
                    sl REAL NOT NULL,
                    tp1 REAL NOT NULL,
                    tp2 REAL NOT NULL,
                    risk_amount REAL NOT NULL,
                    partial_tp_done INTEGER NOT NULL DEFAULT 0,
                    be_moved INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    opened_at TEXT NOT NULL,
                    closed_at TEXT,
                    realized_pnl REAL NOT NULL DEFAULT 0.0,
                    r_multiple REAL NOT NULL DEFAULT 0.0,
                    notes TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS journal_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_date TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def _ensure_kill_switch_file(self) -> None:
        active = False
        reason = ""
        if self.kill_switch_file.exists():
            try:
                existing = json.loads(self.kill_switch_file.read_text(encoding="utf-8"))
                active = bool(existing.get("active", False))
                reason = str(existing.get("reason", ""))
            except Exception:
                pass
        self._write_kill_switch_file(active, reason)

    def _write_kill_switch_file(self, active: bool, reason: str) -> None:
        payload = {
            "active": active,
            "reason": reason,
            "updated_at": _iso(_utc_now()),
            "execution_mode": self.config.execution.mode,
        }
        tmp = self.kill_switch_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.kill_switch_file)

    # ------------------------------------------------------------------
    # Kill Switch & Heartbeat
    # ------------------------------------------------------------------
    def set_kill_switch(self, active: bool, reason: str = "") -> dict[str, Any]:
        now = _iso(_utc_now())
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO kv_state (key, value, updated_at)
                VALUES ('kill_switch', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (json.dumps({"active": active, "reason": reason}), now),
            )
        self._write_kill_switch_file(active, reason)
        state_word = "ACTIVATED" if active else "DEACTIVATED"
        self.append_journal("KILL_SWITCH", f"{state_word}: {reason or 'manual toggle'}")
        return {"active": active, "reason": reason, "updated_at": now}

    def get_kill_switch(self) -> dict[str, Any]:
        # File state takes precedence if externally toggled (e.g. emergency file edit)
        if self.kill_switch_file.exists():
            try:
                data = json.loads(self.kill_switch_file.read_text(encoding="utf-8"))
                if isinstance(data, dict) and "active" in data:
                    return {
                        "active": bool(data.get("active", False)),
                        "reason": str(data.get("reason", "")),
                        "updated_at": str(data.get("updated_at", "")),
                    }
            except Exception:
                pass
        with self._conn() as conn:
            row = conn.execute(
                "SELECT value, updated_at FROM kv_state WHERE key='kill_switch'"
            ).fetchone()
            if row:
                data = json.loads(row["value"])
                return {
                    "active": bool(data.get("active", False)),
                    "reason": str(data.get("reason", "")),
                    "updated_at": row["updated_at"],
                }
        return {"active": False, "reason": "", "updated_at": ""}

    def update_guardian_heartbeat(self, meta: dict[str, Any] | None = None) -> None:
        now = _iso(_utc_now())
        payload = {"last_seen": now, **(meta or {})}
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO kv_state (key, value, updated_at)
                VALUES ('guardian_heartbeat', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (json.dumps(payload), now),
            )

    def get_guardian_heartbeat(self) -> dict[str, Any]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT value, updated_at FROM kv_state WHERE key='guardian_heartbeat'"
            ).fetchone()
            if not row:
                return {"running": False, "last_seen": None}
            data = json.loads(row["value"])
            last_seen = datetime.fromisoformat(row["updated_at"])
            age_sec = (_utc_now() - last_seen).total_seconds()
            max_stale = max(15, self.config.guardian.poll_interval_seconds * 4)
            return {
                "running": age_sec <= max_stale,
                "age_seconds": round(age_sec, 1),
                **data,
            }

    # ------------------------------------------------------------------
    # Signal Deduplication
    # ------------------------------------------------------------------
    @staticmethod
    def compute_dedup_hash(symbol: str, side: str, zone_mid: float, pattern: str) -> str:
        bucket = round(zone_mid, 1)
        raw = f"{symbol.upper()}|{side.upper()}|{bucket}|{pattern}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def is_duplicate_signal(self, dedup_hash: str, window_minutes: int) -> bool:
        cutoff = _utc_now() - timedelta(minutes=window_minutes)
        with self._conn() as conn:
            row = conn.execute(
                "SELECT created_at FROM signal_dedup WHERE dedup_hash=?",
                (dedup_hash,),
            ).fetchone()
            if not row:
                return False
            created = datetime.fromisoformat(row["created_at"])
            return created >= cutoff

    def record_signal(
        self, dedup_hash: str, symbol: str, side: str, setup_id: str
    ) -> None:
        now = _iso(_utc_now())
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO signal_dedup (dedup_hash, symbol, side, setup_id, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(dedup_hash) DO UPDATE SET setup_id=excluded.setup_id, created_at=excluded.created_at
                """,
                (dedup_hash, symbol, side, setup_id, now),
            )

    # ------------------------------------------------------------------
    # Pending Approvals (one-time token for manual_confirm / Telegram)
    # ------------------------------------------------------------------
    def create_approval(
        self, setup_id: str, symbol: str, payload: dict[str, Any], ttl_seconds: int
    ) -> str:
        token = f"apv_{secrets.token_hex(6)}"
        now = _utc_now()
        expires = now + timedelta(seconds=ttl_seconds)
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO pending_approvals
                (token, setup_id, symbol, payload_json, status, expires_at, created_at)
                VALUES (?, ?, ?, ?, 'PENDING', ?, ?)
                """,
                (token, setup_id, symbol, json.dumps(payload), _iso(expires), _iso(now)),
            )
        return token

    def get_approval(self, token: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM pending_approvals WHERE token=?",
                (token,),
            ).fetchone()
            if not row:
                return None
            return {
                "token": row["token"],
                "setup_id": row["setup_id"],
                "symbol": row["symbol"],
                "payload": json.loads(row["payload_json"]),
                "status": row["status"],
                "expires_at": row["expires_at"],
                "created_at": row["created_at"],
            }

    def get_approval_by_setup_id(self, setup_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM pending_approvals WHERE setup_id=? ORDER BY created_at DESC LIMIT 1",
                (setup_id,),
            ).fetchone()
            if not row:
                return None
            return {
                "token": row["token"],
                "setup_id": row["setup_id"],
                "symbol": row["symbol"],
                "payload": json.loads(row["payload_json"]),
                "status": row["status"],
                "expires_at": row["expires_at"],
                "created_at": row["created_at"],
            }

    def update_approval_status(self, token: str, status: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE pending_approvals SET status=? WHERE token=?",
                (status, token),
            )

    def is_approval_valid(self, approval: dict[str, Any]) -> tuple[bool, str]:
        if approval["status"] not in ("PENDING", "APPROVED"):
            return False, f"Approval token already {approval['status']}"
        expires = datetime.fromisoformat(approval["expires_at"])
        if _utc_now() > expires:
            self.update_approval_status(approval["token"], "EXPIRED")
            return False, "Approval token expired"
        return True, ""

    # ------------------------------------------------------------------
    # Trades & Risk Stats
    # ------------------------------------------------------------------
    def record_trade_open(
        self,
        *,
        ticket: int | None,
        setup_id: str,
        symbol: str,
        resolved_symbol: str,
        side: str,
        volume: float,
        entry_price: float,
        sl: float,
        tp1: float,
        tp2: float,
        risk_amount: float,
        dry_run: bool = False,
        notes: str = "",
    ) -> int:
        status = "DRY_RUN" if dry_run else "OPEN"
        now = _iso(_utc_now())
        with self._conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO trades (
                    ticket, setup_id, symbol, resolved_symbol, side,
                    initial_volume, remaining_volume, entry_price, sl, tp1, tp2,
                    risk_amount, status, opened_at, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ticket,
                    setup_id,
                    symbol,
                    resolved_symbol,
                    side,
                    volume,
                    volume,
                    entry_price,
                    sl,
                    tp1,
                    tp2,
                    risk_amount,
                    status,
                    now,
                    notes,
                ),
            )
            trade_id = int(cur.lastrowid)
        tag = "[DRY_RUN]" if dry_run else f"#{ticket}"
        self.append_journal(
            "OPEN",
            f"{tag} {side} {resolved_symbol} {volume} lot @ {entry_price:.2f} "
            f"| SL {sl:.2f} | TP1 {tp1:.2f} | TP2 {tp2:.2f} | {notes}",
        )
        return trade_id

    def get_open_trade_by_ticket(self, ticket: int) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM trades WHERE ticket=? AND status='OPEN' ORDER BY id DESC LIMIT 1",
                (ticket,),
            ).fetchone()
            return dict(row) if row else None

    def mark_partial_tp(
        self, ticket: int, remaining_volume: float, new_sl: float, partial_pnl: float = 0.0
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE trades
                SET partial_tp_done=1, be_moved=1, remaining_volume=?, sl=?,
                    realized_pnl=realized_pnl + ?
                WHERE ticket=? AND status='OPEN'
                """,
                (remaining_volume, new_sl, partial_pnl, ticket),
            )
        self.append_journal(
            "PARTIAL_TP",
            f"#{ticket} Closed partial -> rem {remaining_volume} lot, SL moved to BE {new_sl:.2f}",
        )

    def mark_be_moved(self, ticket: int, new_sl: float, reason: str = "BE") -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE trades SET be_moved=1, sl=? WHERE ticket=? AND status='OPEN'",
                (new_sl, ticket),
            )
        self.append_journal("MOVE_BE", f"#{ticket} SL moved to {new_sl:.2f} ({reason})")

    def record_trade_close(
        self, ticket: int, realized_pnl: float, reason: str = ""
    ) -> None:
        now = _iso(_utc_now())
        with self._conn() as conn:
            row = conn.execute(
                "SELECT risk_amount, realized_pnl FROM trades WHERE ticket=? ORDER BY id DESC LIMIT 1",
                (ticket,),
            ).fetchone()
            total_pnl = realized_pnl
            r_mult = 0.0
            if row:
                total_pnl = float(row["realized_pnl"]) + realized_pnl
                risk_amt = float(row["risk_amount"])
                if risk_amt > 0:
                    r_mult = round(total_pnl / risk_amt, 2)
            conn.execute(
                """
                UPDATE trades
                SET status='CLOSED', remaining_volume=0, closed_at=?,
                    realized_pnl=?, r_multiple=?, notes=TRIM(notes || ' ' || ?)
                WHERE ticket=? AND status='OPEN'
                """,
                (now, total_pnl, r_mult, reason, ticket),
            )
        self.append_journal(
            "CLOSE", f"#{ticket} PnL={realized_pnl:+.2f} USD ({r_mult:+.2f}R) {reason}"
        )

    def get_today_realized_pnl(self, now_utc: datetime | None = None) -> float:
        day_prefix = (now_utc or _utc_now()).strftime("%Y-%m-%d")
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT COALESCE(SUM(realized_pnl), 0.0) AS total
                FROM trades
                WHERE status='CLOSED' AND closed_at LIKE ?
                """,
                (f"{day_prefix}%",),
            ).fetchone()
            return float(row["total"]) if row else 0.0

    def get_consecutive_losses(self, limit: int = 10) -> int:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT realized_pnl FROM trades
                WHERE status='CLOSED'
                ORDER BY closed_at DESC, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        streak = 0
        for row in rows:
            if float(row["realized_pnl"]) < 0:
                streak += 1
            else:
                break
        return streak

    def get_journal_summary(self, days: int = 7) -> dict[str, Any]:
        cutoff = _iso(_utc_now() - timedelta(days=days))
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM trades
                WHERE opened_at >= ?
                ORDER BY opened_at DESC
                """,
                (cutoff,),
            ).fetchall()
        closed = [r for r in rows if r["status"] == "CLOSED"]
        wins = [r for r in closed if float(r["realized_pnl"]) > 0]
        losses = [r for r in closed if float(r["realized_pnl"]) < 0]
        total_pnl = sum(float(r["realized_pnl"]) for r in closed)
        avg_r = (
            sum(float(r["r_multiple"]) for r in closed) / len(closed) if closed else 0.0
        )
        winrate = (len(wins) / len(closed) * 100.0) if closed else 0.0
        return {
            "days": days,
            "total": len(rows),
            "closed": len(closed),
            "open": sum(1 for r in rows if r["status"] == "OPEN"),
            "dry_run": sum(1 for r in rows if r["status"] == "DRY_RUN"),
            "wins": len(wins),
            "losses": len(losses),
            "winrate_pct": round(winrate, 1),
            "pnl_usd": round(total_pnl, 2),
            "avg_r": round(avg_r, 2),
            "loss_streak": self.get_consecutive_losses(),
            "recent": [
                {
                    "ticket": r["ticket"],
                    "sym": r["resolved_symbol"],
                    "side": r["side"],
                    "st": r["status"],
                    "pnl": round(float(r["realized_pnl"]), 2),
                    "r": round(float(r["r_multiple"]), 2),
                }
                for r in rows[:5]
            ],
        }

    # ------------------------------------------------------------------
    # Markdown Daily Journal
    # ------------------------------------------------------------------
    def append_journal(self, event_type: str, summary: str) -> Path:
        now = _utc_now()
        date_str = now.strftime("%Y-%m-%d")
        ts = now.strftime("%H:%M:%S UTC")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO journal_events (event_date, event_type, summary, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (date_str, event_type, summary, _iso(now)),
            )

        md_path = self.journal_dir / f"{date_str}.md"
        if not md_path.exists():
            md_path.write_text(f"# Forex Daytrade Journal — {date_str}\n\n", encoding="utf-8")
        with md_path.open("a", encoding="utf-8") as fh:
            fh.write(f"- `{ts}` **{event_type}**: {summary}\n")
        return md_path
