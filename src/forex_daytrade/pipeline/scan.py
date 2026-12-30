"""Stage 1 (SCAN): M15 Bias, ATR, Support/Resistance & Supply/Demand Key Zones."""

from __future__ import annotations

from typing import Literal

from forex_daytrade.config import AppConfig
from forex_daytrade.models import Candle, KeyZone, ScanResult
from forex_daytrade.mt5_adapter.base import MT5Adapter


def compute_atr(candles: list[Candle], period: int = 14) -> float:
    if len(candles) < 2:
        return 0.0
    trs: list[float] = []
    for i in range(1, len(candles)):
        cur = candles[i]
        prev_close = candles[i - 1].close
        tr = max(
            cur.high - cur.low,
            abs(cur.high - prev_close),
            abs(cur.low - prev_close),
        )
        trs.append(tr)
    window = trs[-period:] if len(trs) >= period else trs
    return sum(window) / len(window) if window else 0.0


def compute_ema(values: list[float], period: int) -> float:
    if not values:
        return 0.0
    alpha = 2.0 / (period + 1)
    ema = values[0]
    for v in values[1:]:
        ema = alpha * v + (1.0 - alpha) * ema
    return ema


def detect_swings(
    candles: list[Candle], lookback: int = 4
) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    """Return (swing_highs, swing_lows) as lists of (index, price)."""
    highs: list[tuple[int, float]] = []
    lows: list[tuple[int, float]] = []
    n = len(candles)
    if n < lookback * 2 + 1:
        return highs, lows

    for i in range(lookback, n - lookback):
        h = candles[i].high
        l = candles[i].low
        if all(h >= candles[j].high for j in range(i - lookback, i + lookback + 1) if j != i):
            highs.append((i, h))
        if all(l <= candles[j].low for j in range(i - lookback, i + lookback + 1) if j != i):
            lows.append((i, l))
    return highs, lows


def determine_htf_bias(
    candles: list[Candle],
    swing_highs: list[tuple[int, float]],
    swing_lows: list[tuple[int, float]],
) -> Literal["BULLISH", "BEARISH", "NEUTRAL"]:
    """Combine market structure (HH/HL vs LH/LL) with EMA20/EMA50 alignment."""
    closes = [c.close for c in candles]
    if len(closes) < 20:
        return "NEUTRAL"

    ema_fast = compute_ema(closes[-60:], 20)
    ema_slow = compute_ema(closes[-100:], 50)
    last_close = closes[-1]

    bull_score = 0
    bear_score = 0

    if ema_fast > ema_slow and last_close >= ema_slow:
        bull_score += 1
    elif ema_fast < ema_slow and last_close <= ema_slow:
        bear_score += 1

    if len(swing_highs) >= 2 and len(swing_lows) >= 2:
        hh = swing_highs[-1][1] > swing_highs[-2][1]
        hl = swing_lows[-1][1] > swing_lows[-2][1]
        lh = swing_highs[-1][1] < swing_highs[-2][1]
        ll = swing_lows[-1][1] < swing_lows[-2][1]
        if hh or hl:
            bull_score += 1
        if hh and hl:
            bull_score += 1
        if lh or ll:
            bear_score += 1
        if lh and ll:
            bear_score += 1

    if bull_score >= 2 and bull_score > bear_score:
        return "BULLISH"
    if bear_score >= 2 and bear_score > bull_score:
        return "BEARISH"
    return "NEUTRAL"


def build_key_zones(
    candles: list[Candle],
    swing_highs: list[tuple[int, float]],
    swing_lows: list[tuple[int, float]],
    atr: float,
    zone_atr_mult: float = 0.35,
    current_price: float = 0.0,
) -> list[KeyZone]:
    """Cluster swing highs/lows and impulse origins into S/R & Supply-Demand zones."""
    half_width = max(atr * zone_atr_mult, 0.20)
    raw_levels: list[tuple[float, str]] = []

    for _, price in swing_highs:
        raw_levels.append((price, "resistance"))
    for _, price in swing_lows:
        raw_levels.append((price, "support"))

    # Add strong impulse Supply/Demand base candles (body > 1.3 * ATR)
    for i in range(1, len(candles) - 1):
        c = candles[i]
        body = abs(c.close - c.open)
        if atr > 0 and body >= 1.3 * atr:
            base = candles[i - 1]
            if c.close > c.open:
                raw_levels.append(((base.low + base.high) / 2.0, "demand"))
            else:
                raw_levels.append(((base.low + base.high) / 2.0, "supply"))

    if not raw_levels:
        return []

    raw_levels.sort(key=lambda item: item[0])
    clusters: list[list[tuple[float, str]]] = []
    for price, kind in raw_levels:
        if not clusters:
            clusters.append([(price, kind)])
            continue
        cluster_mid = sum(p for p, _ in clusters[-1]) / len(clusters[-1])
        if abs(price - cluster_mid) <= half_width * 1.4:
            clusters[-1].append((price, kind))
        else:
            clusters.append([(price, kind)])

    zones: list[KeyZone] = []
    for cluster in clusters:
        prices = [p for p, _ in cluster]
        mid = sum(prices) / len(prices)
        low = min(prices) - half_width * 0.6
        high = max(prices) + half_width * 0.6
        touches = len(cluster)

        # Role polarity: levels below price act as support/demand; above as resistance/supply
        kinds = {k for _, k in cluster}
        if current_price > 0:
            if mid <= current_price:
                kind_out: Literal["support", "resistance", "demand", "supply"] = (
                    "demand" if "demand" in kinds else "support"
                )
            else:
                kind_out = "supply" if "supply" in kinds else "resistance"
        else:
            kind_out = cluster[0][1]  # type: ignore[assignment]

        zones.append(
            KeyZone(
                kind=kind_out,
                low=round(low, 3),
                high=round(high, 3),
                mid=round(mid, 3),
                touches=touches,
                strength=round(min(5.0, touches * 1.0), 2),
            )
        )

    # Sort strongest / most relevant zones closest to price
    zones.sort(key=lambda z: (-z.touches, abs(z.mid - current_price)))
    return zones[:10]


def run_scan(
    adapter: MT5Adapter,
    config: AppConfig,
    canonical_symbol: str,
) -> tuple[ScanResult, list[Candle], list[Candle]]:
    """Execute Stage 1 (SCAN) and return (ScanResult, htf_candles, ltf_candles)."""
    resolved = adapter.resolve_symbol(canonical_symbol)
    sym_info = adapter.get_symbol_info(resolved)
    tick = adapter.get_tick(resolved)
    spread_pts = tick.spread_points(sym_info.point)

    htf_candles = adapter.get_candles(
        resolved, config.strategy.htf_timeframe, config.strategy.htf_bars
    )
    ltf_candles = adapter.get_candles(
        resolved, config.strategy.ltf_timeframe, config.strategy.ltf_bars
    )

    atr_m15 = compute_atr(htf_candles, period=14)
    atr_m5 = compute_atr(ltf_candles, period=14)
    swing_highs, swing_lows = detect_swings(htf_candles, config.strategy.swing_lookback)
    bias = determine_htf_bias(htf_candles, swing_highs, swing_lows)

    price = tick.bid
    zones = build_key_zones(
        htf_candles,
        swing_highs,
        swing_lows,
        atr_m15,
        zone_atr_mult=config.strategy.zone_atr_multiplier,
        current_price=price,
    )

    nearest: KeyZone | None = None
    in_proximity = False
    if zones:
        nearest = min(zones, key=lambda z: abs(z.mid - price))
        dist = 0.0 if (nearest.low <= price <= nearest.high) else min(
            abs(price - nearest.low), abs(price - nearest.high)
        )
        in_proximity = dist <= max(atr_m15 * config.strategy.zone_proximity_atr, 0.5)

    reason = ""
    if bias == "NEUTRAL":
        reason = "M15 structure neutral/choppy"
    elif not zones:
        reason = "No clear M15 key zones detected"
    elif not in_proximity:
        reason = f"Price away from nearest zone ({nearest.low:.2f}-{nearest.high:.2f})"

    result = ScanResult(
        symbol=canonical_symbol.upper(),
        resolved_symbol=resolved,
        bias=bias,
        price=price,
        spread_points=spread_pts,
        atr_m15=round(atr_m15, sym_info.digits + 1),
        atr_m5=round(atr_m5, sym_info.digits + 1),
        zones=zones,
        nearest_zone=nearest,
        in_zone_proximity=in_proximity,
        reason=reason,
    )
    return result, htf_candles, ltf_candles
