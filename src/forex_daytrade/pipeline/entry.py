"""Stage 4 (ENTRY): Price Action & Key Levels — Breakout & Retest + Candlestick Confirmation."""

from __future__ import annotations

import uuid
from typing import Literal

from forex_daytrade.config import AppConfig
from forex_daytrade.models import Candle, EntrySetup, KeyZone, ScanResult, SymbolInfo


def _is_bullish_engulfing(prev: Candle, curr: Candle) -> bool:
    prev_bear = prev.close < prev.open
    curr_bull = curr.close > curr.open
    if not (prev_bear and curr_bull):
        return False
    prev_body = abs(prev.close - prev.open)
    curr_body = abs(curr.close - curr.open)
    return curr.open <= prev.close + prev_body * 0.15 and curr.close >= prev.open and curr_body > prev_body * 1.05


def _is_bearish_engulfing(prev: Candle, curr: Candle) -> bool:
    prev_bull = prev.close > prev.open
    curr_bear = curr.close < curr.open
    if not (prev_bull and curr_bear):
        return False
    prev_body = abs(prev.close - prev.open)
    curr_body = abs(curr.close - curr.open)
    return curr.open >= prev.close - prev_body * 0.15 and curr.close <= prev.open and curr_body > prev_body * 1.05


def _is_bullish_pin_bar(c: Candle, min_ratio: float = 1.6) -> bool:
    rng = c.high - c.low
    if rng <= 0:
        return False
    body = max(abs(c.close - c.open), rng * 0.05)
    lower_wick = min(c.open, c.close) - c.low
    upper_wick = c.high - max(c.open, c.close)
    return (
        lower_wick >= body * min_ratio
        and lower_wick > upper_wick * 1.8
        and c.close >= c.low + rng * 0.60
    )


def _is_bearish_pin_bar(c: Candle, min_ratio: float = 1.6) -> bool:
    rng = c.high - c.low
    if rng <= 0:
        return False
    body = max(abs(c.close - c.open), rng * 0.05)
    upper_wick = c.high - max(c.open, c.close)
    lower_wick = min(c.open, c.close) - c.low
    return (
        upper_wick >= body * min_ratio
        and upper_wick > lower_wick * 1.8
        and c.close <= c.high - rng * 0.60
    )


def _detect_breakout_retest(
    candles: list[Candle],
    zone: KeyZone,
    side: Literal["BUY", "SELL"],
    tolerance: float,
) -> tuple[bool, str]:
    """Verify recent breakout beyond zone followed by pullback retest into zone."""
    if len(candles) < 8:
        return False, "Insufficient LTF candles"

    # Closed bars only (exclude currently forming bar candles[-1])
    closed = candles[:-1]
    lookback = closed[-18:]
    recent = closed[-4:]

    if side == "BUY":
        # Saw price push above zone.high, then retest back near/into [zone.low - tol, zone.high + tol]
        broke_above = any(c.close > zone.high for c in lookback[:-2])
        retested = any(
            (c.low <= zone.high + tolerance) and (c.low >= zone.low - tolerance * 1.5)
            for c in recent
        )
        held_above = recent[-1].close >= zone.low
        if broke_above and retested and held_above:
            return True, "Breakout & Retest Support/Demand"
        if retested and held_above:
            return True, "Key Support/Demand Bounce"
        return False, "No valid bullish retest at key zone"

    broke_below = any(c.close < zone.low for c in lookback[:-2])
    retested = any(
        (c.high >= zone.low - tolerance) and (c.high <= zone.high + tolerance * 1.5)
        for c in recent
    )
    held_below = recent[-1].close <= zone.high
    if broke_below and retested and held_below:
        return True, "Breakout & Retest Resistance/Supply"
    if retested and held_below:
        return True, "Key Resistance/Supply Rejection"
    return False, "No valid bearish retest at key zone"


def evaluate_entry_setup(
    scan: ScanResult,
    ltf_candles: list[Candle],
    sym_info: SymbolInfo,
    config: AppConfig,
    micro_candles: list[Candle] | None = None,
) -> tuple[EntrySetup | None, str]:
    """Execute Stage 4 (ENTRY): Breakout & Retest + Candlestick confirmation on M5 (or M1)."""
    if scan.bias == "NEUTRAL":
        return None, "M15 bias is NEUTRAL"
    if not scan.zones:
        return None, "No M15 key zones available"
    if len(ltf_candles) < 10:
        return None, "Not enough LTF candles"

    side: Literal["BUY", "SELL"] = "BUY" if scan.bias == "BULLISH" else "SELL"
    tolerance = max(scan.atr_m5 * config.strategy.retest_tolerance_atr, sym_info.point * 25)

    # Evaluate candidate zones aligned with bias
    candidate_zones = sorted(scan.zones, key=lambda z: abs(z.mid - scan.price))[:4]
    matched_zone: KeyZone | None = None
    retest_label = ""
    confirm_pattern = ""
    confirm_tf = config.strategy.ltf_timeframe
    confirm_candle: Candle | None = None

    for zone in candidate_zones:
        ok_retest, label = _detect_breakout_retest(ltf_candles, zone, side, tolerance)
        if not ok_retest:
            continue

        # Check M5 closed confirmation candle first (candles[-2] vs candles[-3])
        prev_m5, last_m5 = ltf_candles[-3], ltf_candles[-2]
        if side == "BUY":
            if _is_bullish_engulfing(prev_m5, last_m5):
                confirm_pattern = "Bullish Engulfing"
                confirm_candle = last_m5
            elif _is_bullish_pin_bar(last_m5, config.strategy.min_wick_body_ratio):
                confirm_pattern = "Bullish Pin Bar"
                confirm_candle = last_m5
        else:
            if _is_bearish_engulfing(prev_m5, last_m5):
                confirm_pattern = "Bearish Engulfing"
                confirm_candle = last_m5
            elif _is_bearish_pin_bar(last_m5, config.strategy.min_wick_body_ratio):
                confirm_pattern = "Bearish Pin Bar"
                confirm_candle = last_m5

        # Optional M1 confirmation fallback if M5 retested zone cleanly
        if not confirm_pattern and micro_candles and len(micro_candles) >= 5:
            prev_m1, last_m1 = micro_candles[-3], micro_candles[-2]
            if side == "BUY":
                if _is_bullish_engulfing(prev_m1, last_m1):
                    confirm_pattern = "Bullish Engulfing"
                    confirm_tf = config.strategy.micro_timeframe
                    confirm_candle = last_m1
                elif _is_bullish_pin_bar(last_m1, config.strategy.min_wick_body_ratio):
                    confirm_pattern = "Bullish Pin Bar"
                    confirm_tf = config.strategy.micro_timeframe
                    confirm_candle = last_m1
            else:
                if _is_bearish_engulfing(prev_m1, last_m1):
                    confirm_pattern = "Bearish Engulfing"
                    confirm_tf = config.strategy.micro_timeframe
                    confirm_candle = last_m1
                elif _is_bearish_pin_bar(last_m1, config.strategy.min_wick_body_ratio):
                    confirm_pattern = "Bearish Pin Bar"
                    confirm_tf = config.strategy.micro_timeframe
                    confirm_candle = last_m1

        if confirm_pattern and confirm_candle is not None:
            matched_zone = zone
            retest_label = label
            break

    if matched_zone is None or confirm_candle is None:
        return None, "No Breakout/Retest + Candlestick confirmation on M5/M1"

    spread_price = scan.spread_points * sym_info.point
    entry = round(
        scan.price + spread_price if side == "BUY" else scan.price,
        sym_info.digits,
    )
    sl_buf = max(scan.atr_m5 * config.strategy.sl_atr_buffer, sym_info.point * 15)

    if side == "BUY":
        swing_low = min(c.low for c in ltf_candles[-5:-1])
        sl = round(min(matched_zone.low, swing_low) - sl_buf, sym_info.digits)
        risk_dist = entry - sl
    else:
        swing_high = max(c.high for c in ltf_candles[-5:-1])
        sl = round(max(matched_zone.high, swing_high) + sl_buf, sym_info.digits)
        risk_dist = sl - entry

    if risk_dist <= 0:
        return None, "Invalid SL geometry (risk distance <= 0)"

    sl_points = int(round(risk_dist / sym_info.point))
    if sl_points < config.strategy.min_sl_points:
        return None, f"SL too tight ({sl_points} pts < min {config.strategy.min_sl_points})"
    if sl_points > config.strategy.max_sl_points:
        return None, f"SL too wide ({sl_points} pts > max {config.strategy.max_sl_points})"

    tp1_r = config.strategy.tp1_r_multiple
    tp2_r = config.strategy.tp2_r_multiple
    if side == "BUY":
        tp1 = round(entry + risk_dist * tp1_r, sym_info.digits)
        tp2 = round(entry + risk_dist * tp2_r, sym_info.digits)
        # Snap TP2 to opposing key resistance if between min_rr and tp2_r
        opposing = [z.low for z in scan.zones if z.low > entry + risk_dist * config.strategy.min_rr_ratio]
        if opposing:
            nearest_opp = min(opposing)
            if nearest_opp < tp2:
                tp2 = round(nearest_opp, sym_info.digits)
        rr_tp2 = (tp2 - entry) / risk_dist
    else:
        tp1 = round(entry - risk_dist * tp1_r, sym_info.digits)
        tp2 = round(entry - risk_dist * tp2_r, sym_info.digits)
        opposing = [z.high for z in scan.zones if z.high < entry - risk_dist * config.strategy.min_rr_ratio]
        if opposing:
            nearest_opp = max(opposing)
            if nearest_opp > tp2:
                tp2 = round(nearest_opp, sym_info.digits)
        rr_tp2 = (entry - tp2) / risk_dist

    if rr_tp2 < config.strategy.min_rr_ratio:
        return None, f"R:R too low ({rr_tp2:.2f} < min {config.strategy.min_rr_ratio})"

    setup_id = f"stp_{uuid.uuid4().hex[:8]}"
    setup = EntrySetup(
        setup_id=setup_id,
        symbol=scan.symbol,
        resolved_symbol=scan.resolved_symbol,
        side=side,
        pattern=f"{retest_label} + {confirm_pattern}",
        confirm_tf=confirm_tf,
        zone=matched_zone,
        entry=entry,
        sl=sl,
        tp1=tp1,
        tp2=tp2,
        sl_points=sl_points,
        rr_tp1=round(tp1_r, 2),
        rr_tp2=round(rr_tp2, 2),
        reason=f"{scan.bias} M15 | {retest_label} | {confirm_pattern} ({confirm_tf})",
    )
    return setup, ""
