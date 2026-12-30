"""Tests for PNG Chart generation, SQLite dedup, Markdown journal, Telegram caption & Guardian."""

from __future__ import annotations

from pathlib import Path

from forex_daytrade.charting import render_setup_chart
from forex_daytrade.config import AppConfig
from forex_daytrade.guardian import TradeGuardian
from forex_daytrade.mt5_adapter.mock import MockMT5Adapter
from forex_daytrade.pipeline.entry import evaluate_entry_setup
from forex_daytrade.pipeline.scan import run_scan
from forex_daytrade.storage import TradingStorage
from forex_daytrade.telegram_client import format_setup_caption


def _make_cfg(tmp_path: Path) -> AppConfig:
    cfg = AppConfig()
    cfg.plugin.data_dir = str(tmp_path / "data")
    cfg.mt5.adapter = "mock"
    cfg.alerts.telegram_enabled = False
    return cfg


def test_chart_png_snapshot_and_caption(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    adapter = MockMT5Adapter(cfg, scenario="bullish_retest")
    scan_res, _, ltf = run_scan(adapter, cfg, "XAUUSD")
    setup, _ = evaluate_entry_setup(
        scan_res, ltf, adapter.get_symbol_info(scan_res.resolved_symbol), cfg
    )
    assert setup is not None

    png_path = cfg.charts_dir / f"{setup.setup_id}.png"
    render_setup_chart(candles=ltf, setup=setup, zones=scan_res.zones, output_path=png_path)
    assert png_path.exists()
    raw = png_path.read_bytes()
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(raw) > 5000

    payload = {
        "setup": setup.model_dump(mode="json"),
        "risk": {"lot_size": 0.2, "risk_amount": 50.0, "risk_pct": 0.5, "spread_points": 18},
        "news": {"ai": "CLEAR", "hl": ["[kitco 12:00] Gold holds firm"]},
        "session": "London_Killzone",
    }
    caption = format_setup_caption(payload, "apv_deadbeef")
    assert "BUY XAUUSDm" in caption
    assert "TP1 (1R)" in caption
    assert "apv_deadbeef" in caption


def test_dedup_and_markdown_journal(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    storage = TradingStorage(cfg)

    h = storage.compute_dedup_hash("XAUUSD", "BUY", 2650.0, "Breakout & Retest + Bullish Engulfing")
    assert storage.is_duplicate_signal(h, 15) is False
    storage.record_signal(h, "XAUUSD", "BUY", "stp_1")
    assert storage.is_duplicate_signal(h, 15) is True

    storage.record_trade_open(
        ticket=5001,
        setup_id="stp_1",
        symbol="XAUUSD",
        resolved_symbol="XAUUSDm",
        side="BUY",
        volume=0.2,
        entry_price=2650.0,
        sl=2648.0,
        tp1=2652.0,
        tp2=2654.0,
        risk_amount=40.0,
    )
    storage.record_trade_close(5001, 80.0, "tp2_hit")
    summary = storage.get_journal_summary(days=7)
    assert summary["wins"] == 1
    assert summary["winrate_pct"] == 100.0
    assert summary["pnl_usd"] == 80.0
    assert summary["avg_r"] == 2.0

    journal_files = list(cfg.journal_dir.glob("*.md"))
    assert len(journal_files) == 1
    content = journal_files[0].read_text(encoding="utf-8")
    assert "#5001" in content


def test_guardian_telegram_commands(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    cfg.alerts.telegram_chat_id = "12345"
    adapter = MockMT5Adapter(cfg)
    storage = TradingStorage(cfg)
    guardian = TradeGuardian(cfg, adapter=adapter, storage=storage)

    # /kill command from authorized chat activates Kill Switch
    act = guardian.handle_telegram_update(
        {"message": {"chat": {"id": 12345}, "text": "/kill high volatility"}}
    )
    assert act == "kill"
    assert storage.get_kill_switch()["active"] is True

    # Unauthorized chat is ignored
    act_bad = guardian.handle_telegram_update(
        {"message": {"chat": {"id": 99999}, "text": "/resume"}}
    )
    assert act_bad is None
    assert storage.get_kill_switch()["active"] is True

    # /resume from authorized chat deactivates Kill Switch
    act2 = guardian.handle_telegram_update(
        {"message": {"chat": {"id": 12345}, "text": "/resume"}}
    )
    assert act2 == "resume"
    assert storage.get_kill_switch()["active"] is False
