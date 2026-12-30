"""Stage 5 (RISK): Position Sizing, Spread Guard, Daily Loss & Consecutive Loss Circuit Breakers."""

from __future__ import annotations

import math

from forex_daytrade.config import AppConfig
from forex_daytrade.models import EntrySetup, RiskCheckResult, SymbolInfo
from forex_daytrade.mt5_adapter.base import MT5Adapter
from forex_daytrade.storage import TradingStorage


def calculate_lot_size(
    *,
    account_equity: float,
    risk_pct: float,
    sl_distance_price: float,
    sym_info: SymbolInfo,
) -> tuple[float, float]:
    """Compute broker-compliant lot size rounded DOWN to volume_step."""
    if account_equity <= 0 or risk_pct <= 0 or sl_distance_price <= 0:
        return 0.0, 0.0

    risk_amount = account_equity * (risk_pct / 100.0)
    ticks_in_sl = sl_distance_price / max(sym_info.trade_tick_size, 1e-9)
    loss_per_1_lot = ticks_in_sl * max(sym_info.trade_tick_value, 1e-9)
    if loss_per_1_lot <= 0:
        return 0.0, 0.0

    raw_lots = risk_amount / loss_per_1_lot
    step = max(sym_info.volume_step, 0.01)
    floored = math.floor(raw_lots / step) * step
    precision = max(0, len(f"{step:.8f}".rstrip("0").split(".")[-1]))
    lots = round(floored, precision)

    if lots < sym_info.volume_min:
        return 0.0, risk_amount
    lots = min(lots, sym_info.volume_max)
    actual_risk = lots * loss_per_1_lot
    return lots, round(actual_risk, 2)


def precheck_account_gates(
    adapter: MT5Adapter,
    storage: TradingStorage,
    config: AppConfig,
    canonical_symbol: str,
    resolved_symbol: str,
) -> tuple[bool, str, dict]:
    """Fast fail-early account/circuit-breaker check BEFORE scanning candles."""
    ks = storage.get_kill_switch()
    if ks["active"]:
        return False, f"Kill Switch ACTIVE: {ks['reason'] or 'locked'}", {}

    sym_info = adapter.get_symbol_info(resolved_symbol)
    tick = adapter.get_tick(resolved_symbol)
    spread_pts = tick.spread_points(sym_info.point)
    max_spread = config.risk.max_spread_for(canonical_symbol)
    if spread_pts > max_spread:
        return False, f"Spread {spread_pts} pts > max {max_spread} pts", {
            "spread_points": spread_pts
        }

    account = adapter.get_account_info()
    open_all = adapter.get_open_positions(magic=config.plugin.magic_number)
    open_sym = [p for p in open_all if p.symbol == resolved_symbol]

    if len(open_sym) >= config.risk.max_open_positions_per_symbol:
        return (
            False,
            f"Max open positions for {resolved_symbol} reached ({len(open_sym)})",
            {"open_positions": len(open_all), "spread_points": spread_pts},
        )
    if len(open_all) >= config.risk.max_total_open_positions:
        return (
            False,
            f"Max total open positions reached ({len(open_all)})",
            {"open_positions": len(open_all), "spread_points": spread_pts},
        )

    realized_today = storage.get_today_realized_pnl()
    floating_pnl = sum(p.profit for p in open_all)
    total_daily_pnl = realized_today + floating_pnl
    base_balance = max(account.balance - realized_today, 1.0)
    daily_pnl_pct = (total_daily_pnl / base_balance) * 100.0

    if daily_pnl_pct <= -abs(config.risk.max_daily_loss_pct):
        return (
            False,
            f"Daily loss limit hit ({daily_pnl_pct:.2f}% <= -{config.risk.max_daily_loss_pct}%)",
            {"daily_pnl_pct": daily_pnl_pct, "spread_points": spread_pts},
        )

    loss_streak = storage.get_consecutive_losses()
    if loss_streak >= config.risk.max_consecutive_losses:
        return (
            False,
            f"Consecutive loss breaker hit ({loss_streak} >= {config.risk.max_consecutive_losses})",
            {"consecutive_losses": loss_streak, "spread_points": spread_pts},
        )

    return True, "", {
        "account": account,
        "sym_info": sym_info,
        "spread_points": spread_pts,
        "daily_pnl_pct": daily_pnl_pct,
        "consecutive_losses": loss_streak,
        "open_positions": len(open_all),
    }


def evaluate_risk(
    adapter: MT5Adapter,
    storage: TradingStorage,
    config: AppConfig,
    setup: EntrySetup,
) -> RiskCheckResult:
    """Execute Stage 5 (RISK): full circuit breakers + exact lot sizing."""
    ok, block_reason, meta = precheck_account_gates(
        adapter, storage, config, setup.symbol, setup.resolved_symbol
    )
    if not ok:
        return RiskCheckResult(
            passed=False,
            spread_points=meta.get("spread_points", 0),
            daily_pnl_pct=meta.get("daily_pnl_pct", 0.0),
            consecutive_losses=meta.get("consecutive_losses", 0),
            open_positions=meta.get("open_positions", 0),
            block_reason=block_reason,
        )

    account = meta["account"]
    sym_info: SymbolInfo = meta["sym_info"]
    sl_dist = abs(setup.entry - setup.sl)

    lots, risk_usd = calculate_lot_size(
        account_equity=min(account.balance, account.equity),
        risk_pct=config.risk.risk_per_trade_pct,
        sl_distance_price=sl_dist,
        sym_info=sym_info,
    )
    if lots <= 0:
        return RiskCheckResult(
            passed=False,
            lot_size=0.0,
            risk_amount=risk_usd,
            risk_pct=config.risk.risk_per_trade_pct,
            spread_points=meta["spread_points"],
            daily_pnl_pct=meta["daily_pnl_pct"],
            consecutive_losses=meta["consecutive_losses"],
            open_positions=meta["open_positions"],
            block_reason=(
                f"Calculated lot < broker minimum ({sym_info.volume_min}) for "
                f"{config.risk.risk_per_trade_pct}% risk & {setup.sl_points}pt SL"
            ),
        )

    actual_risk_pct = (risk_usd / max(min(account.balance, account.equity), 1.0)) * 100.0
    return RiskCheckResult(
        passed=True,
        lot_size=lots,
        risk_amount=risk_usd,
        risk_pct=round(actual_risk_pct, 2),
        spread_points=meta["spread_points"],
        daily_pnl_pct=round(meta["daily_pnl_pct"], 2),
        consecutive_losses=meta["consecutive_losses"],
        open_positions=meta["open_positions"],
    )
