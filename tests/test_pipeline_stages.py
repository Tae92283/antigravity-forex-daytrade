"""Tests for Stages 1-5 (scan, news, time, entry, risk) + Token-Efficiency budgets."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from forex_daytrade.config import AppConfig
from forex_daytrade.models import CalendarEvent, NewsHeadline
from forex_daytrade.mt5_adapter.mock import MockMT5Adapter
from forex_daytrade.pipeline.entry import evaluate_entry_setup
from forex_daytrade.pipeline.news import NewsService
from forex_daytrade.pipeline.orchestrator import PipelineOrchestrator
from forex_daytrade.pipeline.risk import evaluate_risk
from forex_daytrade.pipeline.scan import run_scan
from forex_daytrade.pipeline.time_filter import check_session_time
from forex_daytrade.storage import TradingStorage


def _make_cfg(tmp_path: Path) -> AppConfig:
    cfg = AppConfig()
    cfg.plugin.data_dir = str(tmp_path / "data")
    cfg.mt5.adapter = "mock"
    cfg.execution.mode = "manual_confirm"
    return cfg


def _bangkok_utc(year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo("Asia/Bangkok")).astimezone(
        timezone.utc
    )


def test_time_filter_killzones_and_blackouts(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    # Wednesday 15:15 Bangkok -> London Killzone (allowed)
    london = check_session_time(cfg, now_utc=_bangkok_utc(2026, 12, 30, 15, 15))
    assert london.allowed is True
    assert london.session == "London_Killzone"

    # Wednesday 20:30 Bangkok -> NY Overlap Killzone (allowed)
    ny = check_session_time(cfg, now_utc=_bangkok_utc(2026, 12, 30, 20, 30))
    assert ny.allowed is True
    assert ny.session == "NY_Overlap_Killzone"

    # Wednesday 11:00 Bangkok -> Off-session (blocked with hint)
    off = check_session_time(cfg, now_utc=_bangkok_utc(2026, 12, 30, 11, 0))
    assert off.allowed is False
    assert off.session == "OFF_SESSION"
    assert "London_Killzone" in off.next_window

    # Wednesday 04:00 Bangkok -> Rollover blackout
    roll = check_session_time(cfg, now_utc=_bangkok_utc(2026, 12, 30, 4, 0))
    assert roll.allowed is False
    assert roll.session == "ROLLOVER"

    # Friday 23:00 Bangkok -> Friday cutoff
    fri = check_session_time(cfg, now_utc=_bangkok_utc(2027, 1, 1, 23, 0))
    assert fri.allowed is False
    assert fri.session == "FRIDAY_CUTOFF"

    # Saturday 15:00 Bangkok -> Weekend
    sat = check_session_time(cfg, now_utc=_bangkok_utc(2027, 1, 2, 15, 0))
    assert sat.allowed is False
    assert sat.session == "WEEKEND"


def test_news_calendar_blackout_and_headline_cap(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    news = NewsService(cfg)
    now = datetime(2026, 12, 30, 13, 15, tzinfo=timezone.utc)

    # High impact USD news in 20 min -> blocked
    events = [
        CalendarEvent(
            title="US Core CPI m/m",
            country="USD",
            impact="High",
            event_time_utc=now + timedelta(minutes=20),
        )
    ]
    res = news.check_calendar_blackout(now_utc=now, override_events=events)
    assert res.blocked is True
    assert res.upcoming_red_minutes == 20
    assert "CPI" in res.reason

    # High impact USD news in 60 min -> clear, but tracks upcoming_red_minutes
    far_events = [
        CalendarEvent(
            title="FOMC Statement",
            country="USD",
            impact="High",
            event_time_utc=now + timedelta(minutes=60),
        )
    ]
    res_ok = news.check_calendar_blackout(now_utc=now, override_events=far_events)
    assert res_ok.blocked is False
    assert res_ok.upcoming_red_minutes == 60

    # Headline capping strictly enforces <= max_headlines (5)
    many = [NewsHeadline(title=f"Gold news item {i}", source="kitco", published_utc=now) for i in range(12)]
    news.attach_headlines_for_ai_review(res_ok, now_utc=now, override_headlines=many)
    assert len(res_ok.headlines) == cfg.news.max_headlines == 5


def test_scan_and_entry_bullish_and_bearish(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)

    # Bullish Breakout & Retest + Engulfing
    bull_adapter = MockMT5Adapter(cfg, scenario="bullish_retest")
    scan_b, _, ltf_b = run_scan(bull_adapter, cfg, "XAUUSD")
    assert scan_b.resolved_symbol == "XAUUSDm"
    assert scan_b.bias == "BULLISH"
    assert len(scan_b.zones) > 0
    setup_b, err_b = evaluate_entry_setup(
        scan_b, ltf_b, bull_adapter.get_symbol_info(scan_b.resolved_symbol), cfg
    )
    assert err_b == ""
    assert setup_b is not None
    assert setup_b.side == "BUY"
    assert setup_b.sl < setup_b.entry < setup_b.tp1 < setup_b.tp2
    assert setup_b.rr_tp2 >= cfg.strategy.min_rr_ratio

    # Bearish Breakout & Retest + Engulfing
    bear_adapter = MockMT5Adapter(cfg, scenario="bearish_retest")
    scan_s, _, ltf_s = run_scan(bear_adapter, cfg, "XAUUSD")
    assert scan_s.bias == "BEARISH"
    setup_s, err_s = evaluate_entry_setup(
        scan_s, ltf_s, bear_adapter.get_symbol_info(scan_s.resolved_symbol), cfg
    )
    assert err_s == ""
    assert setup_s is not None
    assert setup_s.side == "SELL"
    assert setup_s.tp2 < setup_s.tp1 < setup_s.entry < setup_s.sl

    # Choppy market -> no setup
    flat_adapter = MockMT5Adapter(cfg, scenario="no_setup")
    scan_n, _, ltf_n = run_scan(flat_adapter, cfg, "XAUUSD")
    setup_n, _ = evaluate_entry_setup(
        scan_n, ltf_n, flat_adapter.get_symbol_info(scan_n.resolved_symbol), cfg
    )
    assert setup_n is None


def test_risk_circuit_breakers(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    storage = TradingStorage(cfg)

    # High spread blocked
    high_spd = MockMT5Adapter(cfg, scenario="high_spread")
    scan_h, _, ltf_h = run_scan(high_spd, cfg, "XAUUSD")
    setup_h, _ = evaluate_entry_setup(
        scan_h, ltf_h, high_spd.get_symbol_info(scan_h.resolved_symbol), cfg
    )
    assert setup_h is not None
    risk_h = evaluate_risk(high_spd, storage, cfg, setup_h)
    assert risk_h.passed is False
    assert "Spread" in risk_h.block_reason

    # Consecutive loss streak (3 losses) blocked
    normal = MockMT5Adapter(cfg, scenario="bullish_retest")
    for t in (101, 102, 103):
        storage.record_trade_open(
            ticket=t,
            setup_id=f"s{t}",
            symbol="XAUUSD",
            resolved_symbol="XAUUSDm",
            side="BUY",
            volume=0.1,
            entry_price=2650.0,
            sl=2648.0,
            tp1=2652.0,
            tp2=2654.0,
            risk_amount=50.0,
        )
        storage.record_trade_close(t, -50.0, "sl_hit")

    risk_streak = evaluate_risk(normal, storage, cfg, setup_h)
    assert risk_streak.passed is False
    assert "Consecutive loss" in risk_streak.block_reason


def test_token_efficiency_budgets(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    adapter = MockMT5Adapter(cfg, scenario="bullish_retest")
    storage = TradingStorage(cfg)
    news = NewsService(cfg)
    orch = PipelineOrchestrator(adapter, storage, news, cfg)

    # Fail-fast SKIP response during off-session must be tiny (< 250 chars)
    skip_res = orch.run_full(
        canonical_symbol="XAUUSD",
        now_utc=_bangkok_utc(2026, 12, 30, 11, 0),
        override_events=[],
    )
    compact_json = json.dumps(skip_res.to_compact_dict(), separators=(",", ":"))
    assert skip_res.status == "SKIP"
    assert len(compact_json) < 250

    # Verify plugin rules/AGENTS.md and SKILL.md stay strictly compact for low token overhead
    repo_root = Path(__file__).resolve().parents[1]
    agents_md = repo_root / "plugins" / "forex-daytrade" / "rules" / "AGENTS.md"
    skill_md = (
        repo_root
        / "plugins"
        / "forex-daytrade"
        / "skills"
        / "forex-scalp-pipeline"
        / "SKILL.md"
    )
    assert agents_md.stat().st_size < 1500
    assert skill_md.stat().st_size < 2000
