"""Stage 3 (TIME): Scalping Killzones (UTC+7), Rollover Blackout, and Friday Cutoff."""

from __future__ import annotations

from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from forex_daytrade.config import AppConfig
from forex_daytrade.models import TimeCheckResult


def _parse_hhmm(hhmm: str) -> time:
    parts = hhmm.strip().split(":")
    return time(int(parts[0]), int(parts[1]))


def _in_range(cur: time, start: time, end: time) -> bool:
    if start <= end:
        return start <= cur <= end
    # Overnight wrap (e.g., 22:00 to 02:00)
    return cur >= start or cur <= end


def check_session_time(
    config: AppConfig, now_utc: datetime | None = None
) -> TimeCheckResult:
    """Evaluate current local time against configured Killzones and blackouts."""
    tz = ZoneInfo(config.time_filter.timezone)
    utc_now = now_utc or datetime.now(timezone.utc)
    local_dt = utc_now.astimezone(tz)
    local_t = local_dt.time()
    local_str = local_dt.strftime("%Y-%m-%d %H:%M %Z")

    # 1. Weekend guard (Saturday=5, Sunday=6)
    if not config.time_filter.allow_weekends and local_dt.weekday() >= 5:
        return TimeCheckResult(
            allowed=False,
            session="WEEKEND",
            local_time=local_str,
            reason="Forex market closed (weekend)",
            next_window="Monday London_Killzone",
        )

    # 2. Daily rollover / wide-spread blackout (e.g., 03:00-06:00 UTC+7)
    ro_start = _parse_hhmm(config.time_filter.rollover_blackout.start)
    ro_end = _parse_hhmm(config.time_filter.rollover_blackout.end)
    if _in_range(local_t, ro_start, ro_end):
        return TimeCheckResult(
            allowed=False,
            session="ROLLOVER",
            local_time=local_str,
            reason=f"Rollover blackout ({config.time_filter.rollover_blackout.start}-{config.time_filter.rollover_blackout.end})",
            next_window=(
                f"{config.time_filter.killzones[0].name} {config.time_filter.killzones[0].start}"
                if config.time_filter.killzones
                else ""
            ),
        )

    # 3. Friday late cutoff (prevents weekend gap exposure)
    friday_cut = _parse_hhmm(config.time_filter.friday_cutoff)
    if local_dt.weekday() == 4 and local_t >= friday_cut:
        return TimeCheckResult(
            allowed=False,
            session="FRIDAY_CUTOFF",
            local_time=local_str,
            reason=f"Past Friday cutoff ({config.time_filter.friday_cutoff})",
            next_window="Monday London_Killzone",
        )

    # 4. High-liquidity Killzones
    for kz in config.time_filter.killzones:
        if _in_range(local_t, _parse_hhmm(kz.start), _parse_hhmm(kz.end)):
            return TimeCheckResult(
                allowed=True,
                session=kz.name,
                local_time=local_str,
                reason=f"Active {kz.name} ({kz.start}-{kz.end})",
            )

    # Compute next upcoming Killzone hint
    next_kz = ""
    sorted_kzs = sorted(config.time_filter.killzones, key=lambda k: _parse_hhmm(k.start))
    for kz in sorted_kzs:
        if _parse_hhmm(kz.start) > local_t:
            next_kz = f"{kz.name} {kz.start}"
            break
    if not next_kz and sorted_kzs:
        next_kz = f"Tomorrow {sorted_kzs[0].name} {sorted_kzs[0].start}"

    return TimeCheckResult(
        allowed=False,
        session="OFF_SESSION",
        local_time=local_str,
        reason="Outside Killzone",
        next_window=next_kz,
    )
