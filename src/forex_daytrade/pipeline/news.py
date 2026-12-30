"""Stage 2 (NEWS): Free Forex Factory Economic Calendar Blackout + Filtered RSS Headlines."""

from __future__ import annotations

import email.utils
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from forex_daytrade.config import AppConfig
from forex_daytrade.models import CalendarEvent, NewsCheckResult, NewsHeadline


def _parse_event_time(raw_date: str) -> datetime | None:
    if not raw_date:
        return None
    try:
        dt = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _parse_rss_date(raw: str) -> datetime | None:
    if not raw:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(raw.strip())
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return _parse_event_time(raw.strip())


class NewsService:
    """Fetches & caches Forex Factory JSON calendar and filters free RSS headlines."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.cache_file: Path = config.resolved_data_dir / "calendar_cache.json"

    def _load_cached_calendar(self, now_utc: datetime) -> list[dict[str, Any]] | None:
        if not self.cache_file.exists():
            return None
        try:
            payload = json.loads(self.cache_file.read_text(encoding="utf-8"))
            fetched_at = datetime.fromisoformat(payload["fetched_at"])
            age = (now_utc - fetched_at).total_seconds()
            if age <= self.config.news.calendar_cache_seconds:
                return payload.get("events", [])
        except Exception:
            return None
        return None

    def fetch_calendar_events(
        self,
        now_utc: datetime | None = None,
        override_events: list[CalendarEvent] | None = None,
    ) -> list[CalendarEvent]:
        if override_events is not None:
            return override_events

        now = now_utc or datetime.now(timezone.utc)
        raw_list = self._load_cached_calendar(now)
        if raw_list is None:
            try:
                resp = httpx.get(
                    self.config.news.calendar_url,
                    timeout=8.0,
                    headers={"User-Agent": "antigravity-forex-daytrade/0.1"},
                )
                resp.raise_for_status()
                raw_list = resp.json()
                if isinstance(raw_list, list):
                    self.cache_file.write_text(
                        json.dumps({"fetched_at": now.isoformat(), "events": raw_list}),
                        encoding="utf-8",
                    )
                else:
                    raw_list = []
            except Exception:
                # Fallback to stale cache if offline
                if self.cache_file.exists():
                    try:
                        raw_list = json.loads(self.cache_file.read_text(encoding="utf-8")).get(
                            "events", []
                        )
                    except Exception:
                        raw_list = []
                else:
                    raw_list = []

        target_currencies = {c.upper() for c in self.config.news.currencies}
        events: list[CalendarEvent] = []
        for item in raw_list or []:
            country = str(item.get("country", "")).upper()
            if target_currencies and country not in target_currencies:
                continue
            impact_raw = str(item.get("impact", "Low")).strip().capitalize()
            if impact_raw not in ("High", "Medium", "Low", "Holiday"):
                impact_raw = "Low"
            ev_time = _parse_event_time(str(item.get("date", "")))
            if ev_time is None:
                continue
            events.append(
                CalendarEvent(
                    title=str(item.get("title", "Economic Event")).strip(),
                    country=country,
                    impact=impact_raw,  # type: ignore[arg-type]
                    event_time_utc=ev_time,
                    forecast=str(item.get("forecast", "")),
                    previous=str(item.get("previous", "")),
                )
            )
        return events

    def fetch_filtered_headlines(
        self,
        now_utc: datetime | None = None,
        override_headlines: list[NewsHeadline] | None = None,
    ) -> list[NewsHeadline]:
        """Fetch RSS feeds and keep ONLY <= max_headlines recent Gold/USD/Macro items."""
        if override_headlines is not None:
            return override_headlines[: self.config.news.max_headlines]

        now = now_utc or datetime.now(timezone.utc)
        cutoff = now - timedelta(hours=self.config.news.headline_lookback_hours)
        keywords = [k.lower() for k in self.config.news.headline_keywords]

        seen_titles: set[str] = set()
        matched: list[NewsHeadline] = []

        for url in self.config.news.rss_feeds:
            source = urlparse(url).netloc.replace("www.", "").split(".")[0] or "rss"
            try:
                resp = httpx.get(
                    url,
                    timeout=6.0,
                    headers={"User-Agent": "antigravity-forex-daytrade/0.1"},
                    follow_redirects=True,
                )
                resp.raise_for_status()
                root = ET.fromstring(resp.text)
            except Exception:
                continue

            # Support both RSS <item> and Atom <entry>
            items = root.findall(".//item") or root.findall(
                ".//{http://www.w3.org/2005/Atom}entry"
            )
            for item in items:
                title_el = item.find("title") or item.find(
                    "{http://www.w3.org/2005/Atom}title"
                )
                if title_el is None or not title_el.text:
                    continue
                title = " ".join(title_el.text.split())
                norm_title = title.lower()
                if norm_title in seen_titles:
                    continue
                if keywords and not any(kw in norm_title for kw in keywords):
                    continue

                pub_el = (
                    item.find("pubDate")
                    or item.find("published")
                    or item.find("{http://www.w3.org/2005/Atom}updated")
                )
                pub_dt = _parse_rss_date(pub_el.text) if (pub_el is not None and pub_el.text) else None
                if pub_dt is not None and pub_dt < cutoff:
                    continue

                seen_titles.add(norm_title)
                matched.append(NewsHeadline(title=title, source=source, published_utc=pub_dt))

        # Sort newest first and strictly cap at max_headlines (default 5) for token savings
        matched.sort(
            key=lambda h: h.published_utc or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        return matched[: self.config.news.max_headlines]

    def check_calendar_blackout(
        self,
        now_utc: datetime | None = None,
        override_events: list[CalendarEvent] | None = None,
    ) -> NewsCheckResult:
        """Deterministic fast check: blocks High (±30m) and Medium (±15m) USD events."""
        now = now_utc or datetime.now(timezone.utc)
        events = self.fetch_calendar_events(now_utc=now, override_events=override_events)

        high_before = self.config.news.high_impact_blackout_before_min
        high_after = self.config.news.high_impact_blackout_after_min
        med_before = self.config.news.medium_impact_blackout_before_min
        med_after = self.config.news.medium_impact_blackout_after_min

        active_blocking: list[CalendarEvent] = []
        upcoming_red_min: int | None = None

        for ev in events:
            delta_min = (ev.event_time_utc - now).total_seconds() / 60.0
            if ev.impact == "High" and 0 <= delta_min <= 240:
                mins = int(round(delta_min))
                if upcoming_red_min is None or mins < upcoming_red_min:
                    upcoming_red_min = mins

            if ev.impact == "High" and -high_after <= delta_min <= high_before:
                active_blocking.append(ev)
            elif ev.impact == "Medium" and -med_after <= delta_min <= med_before:
                active_blocking.append(ev)

        if active_blocking:
            first = active_blocking[0]
            delta = int(round((first.event_time_utc - now).total_seconds() / 60.0))
            when = f"in {delta}m" if delta >= 0 else f"{abs(delta)}m ago"
            return NewsCheckResult(
                blocked=True,
                reason=f"{first.impact} {first.country} news: {first.title} ({when})",
                active_events=active_blocking,
                upcoming_red_minutes=upcoming_red_min,
                ai_risk_level="BLOCK",
                ai_risk_reason="Calendar blackout window",
            )

        return NewsCheckResult(
            blocked=False,
            reason="Calendar clear",
            active_events=[],
            upcoming_red_minutes=upcoming_red_min,
            ai_risk_level="PENDING",
        )

    def attach_headlines_for_ai_review(
        self,
        result: NewsCheckResult,
        *,
        now_utc: datetime | None = None,
        override_headlines: list[NewsHeadline] | None = None,
    ) -> NewsCheckResult:
        """Token-saving helper: fetch filtered RSS headlines ONLY when a valid setup exists."""
        result.headlines = self.fetch_filtered_headlines(
            now_utc=now_utc, override_headlines=override_headlines
        )
        return result
