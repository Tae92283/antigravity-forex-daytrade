"""Tests for MT5 symbol auto-detection, exact lot sizing, ExitManager, and FastAPI Bridge."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from forex_daytrade.config import AppConfig
from forex_daytrade.models import SymbolInfo
from forex_daytrade.mt5_adapter.bridge_server import create_bridge_app
from forex_daytrade.mt5_adapter.mock import MockMT5Adapter
from forex_daytrade.pipeline.exit_manager import ExitManager
from forex_daytrade.pipeline.news import NewsService
from forex_daytrade.pipeline.risk import calculate_lot_size
from forex_daytrade.storage import TradingStorage


def _make_cfg(tmp_path: Path) -> AppConfig:
    cfg = AppConfig()
    cfg.plugin.data_dir = str(tmp_path / "data")
    cfg.mt5.adapter = "mock"
    return cfg


def test_symbol_auto_detection(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)

    a1 = MockMT5Adapter(cfg, broker_symbols=["EURUSD.c", "XAUUSD.c"])
    assert a1.resolve_symbol("XAUUSD") == "XAUUSD.c"

    a2 = MockMT5Adapter(cfg, broker_symbols=["EURUSD", "GOLDm"])
    assert a2.resolve_symbol("XAUUSD") == "GOLDm"

    cfg.mt5.symbol_overrides = {"XAUUSD": "MY_GOLD_PRO"}
    a3 = MockMT5Adapter(cfg, broker_symbols=["XAUUSD", "MY_GOLD_PRO"])
    assert a3.resolve_symbol("XAUUSD") == "MY_GOLD_PRO"


def test_exact_gold_lot_sizing() -> None:
    xau = SymbolInfo(
        name="XAUUSDm",
        digits=2,
        point=0.01,
        trade_tick_size=0.01,
        trade_tick_value=1.0,
        volume_min=0.01,
        volume_max=100.0,
        volume_step=0.01,
    )
    # $10,000 * 0.5% = $50 risk. SL = $2.50 (250 ticks -> $250 per 1.00 lot) -> 0.20 lot
    lots, actual_risk = calculate_lot_size(
        account_equity=10000.0,
        risk_pct=0.5,
        sl_distance_price=2.50,
        sym_info=xau,
    )
    assert lots == 0.20
    assert actual_risk == 50.0

    # Rounding DOWN to volume_step (never exceed intended risk)
    lots2, actual_risk2 = calculate_lot_size(
        account_equity=10000.0,
        risk_pct=0.5,
        sl_distance_price=3.00,  # raw = 0.1666 -> floored to 0.16
        sym_info=xau,
    )
    assert lots2 == 0.16
    assert actual_risk2 == 48.0


def test_exit_manager_partial_tp_1r_and_be_move(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    adapter = MockMT5Adapter(cfg, balance=10000.0, spread_points=10)
    storage = TradingStorage(cfg)
    news = NewsService(cfg)
    exit_mgr = ExitManager(adapter, storage, news, cfg)

    # Open 0.20 lot BUY at 2650.00, SL 2648.00 (1R = $2.00), TP1 2652.00, TP2 2654.00
    adapter.set_mock_price("XAUUSDm", 2649.90)  # ask = 2650.00
    order = adapter.place_market_order(
        symbol="XAUUSDm",
        side="BUY",
        volume=0.20,
        sl=2648.00,
        tp=2654.00,
        magic=cfg.plugin.magic_number,
        comment="test",
    )
    assert order.success and order.ticket is not None
    storage.record_trade_open(
        ticket=order.ticket,
        setup_id="stp_test1",
        symbol="XAUUSD",
        resolved_symbol="XAUUSDm",
        side="BUY",
        volume=0.20,
        entry_price=2650.00,
        sl=2648.00,
        tp1=2652.00,
        tp2=2654.00,
        risk_amount=40.0,
    )

    # Price reaches 1R (2652.10) -> should close 50% (0.10 lot) & move SL to BE + 5 pts (2650.05)
    adapter.set_mock_price("XAUUSDm", 2652.10)
    res = exit_mgr.check_and_manage_all(action="check", override_upcoming_red_min=90)
    assert len(res["actions"]) == 1
    assert res["actions"][0]["act"] == "partial_tp_1R_and_BE"
    assert res["actions"][0]["closed_vol"] == 0.10
    assert res["actions"][0]["rem_vol"] == 0.10
    assert res["actions"][0]["new_sl"] == 2650.05

    open_pos = adapter.get_open_positions(magic=cfg.plugin.magic_number)
    assert len(open_pos) == 1
    assert open_pos[0].volume == 0.10
    assert open_pos[0].sl == 2650.05


def test_exit_manager_pre_news_protection(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    adapter = MockMT5Adapter(cfg, balance=10000.0, spread_points=10)
    storage = TradingStorage(cfg)
    news = NewsService(cfg)
    exit_mgr = ExitManager(adapter, storage, news, cfg)

    # Losing trade right before USD Red News (10 min away) -> closed by move_be_or_close
    adapter.set_mock_price("XAUUSDm", 2650.00)
    order = adapter.place_market_order(
        symbol="XAUUSDm",
        side="BUY",
        volume=0.10,
        sl=2648.00,
        tp=2654.00,
        magic=cfg.plugin.magic_number,
        comment="test_news",
    )
    assert order.ticket is not None
    storage.record_trade_open(
        ticket=order.ticket,
        setup_id="stp_news1",
        symbol="XAUUSD",
        resolved_symbol="XAUUSDm",
        side="BUY",
        volume=0.10,
        entry_price=2650.10,
        sl=2648.00,
        tp1=2652.20,
        tp2=2654.30,
        risk_amount=21.0,
    )
    adapter.set_mock_price("XAUUSDm", 2649.50)  # floating loss
    res = exit_mgr.check_and_manage_all(action="check", override_upcoming_red_min=10)
    assert res["actions"][0]["act"] == "pre_news_close"
    assert adapter.get_open_positions(magic=cfg.plugin.magic_number) == []


def test_http_bridge_server_auth_and_endpoints(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    adapter = MockMT5Adapter(cfg)
    app = create_bridge_app(adapter=adapter, auth_token="secret-xyz")
    client = TestClient(app)

    assert client.get("/health").json() == {"connected": True}
    assert client.get("/symbols").status_code == 401
    r = client.get("/symbols", headers={"Authorization": "Bearer secret-xyz"})
    assert r.status_code == 200
    assert "XAUUSDm" in r.json()
