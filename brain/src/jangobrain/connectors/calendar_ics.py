"""Read-only calendar adapter for ICS feeds (files or secret feed URLs: Google 'secret iCal address', iCloud public link, Yahoo export)."""
from __future__ import annotations

from datetime import date, datetime, timedelta

import httpx
import icalendar
import recurring_ical_events

from .models import CalendarEvent


class IcsCalendar:
    def __init__(self, name: str, text: str | None = None, url: str | None = None, path: str | None = None):
        self.name, self._text, self._url, self._path = name, text, url, path

    def _load(self) -> icalendar.Calendar:
        text = self._text
        if text is None and self._path:
            text = open(self._path, encoding="utf-8").read()
        if text is None and self._url:
            r = httpx.get(self._url.replace("webcal://", "https://"), timeout=20, follow_redirects=True)
            r.raise_for_status()
            text = r.text
        if text is None:
            raise ValueError("calendar has no source")
        return icalendar.Calendar.from_ical(text)

    def events(self, start: datetime | date, end: datetime | date) -> list[CalendarEvent]:
        cal = self._load()
        out = []
        for ev in recurring_ical_events.of(cal).between(start, end):
            s = ev.get("DTSTART").dt
            e = ev.get("DTEND").dt if ev.get("DTEND") else None
            all_day = not isinstance(s, datetime)
            out.append(CalendarEvent(calendar=self.name, uid=str(ev.get("UID", "")), title=str(ev.get("SUMMARY", "(no title)")), start=s, end=e,
                                     all_day=all_day, location=str(ev["LOCATION"]) if ev.get("LOCATION") else None,
                                     description=str(ev["DESCRIPTION"])[:1000] if ev.get("DESCRIPTION") else None,
                                     status=str(ev["STATUS"]) if ev.get("STATUS") else None,
                                     organizer=str(ev["ORGANIZER"]).replace("mailto:", "") if ev.get("ORGANIZER") else None))
        key = lambda e: (e.start if isinstance(e.start, datetime) else datetime.combine(e.start, datetime.min.time()).astimezone()).timestamp()  # noqa: E731
        try:
            return sorted(out, key=key)
        except TypeError:
            return out

    def search(self, query: str, days_back: int = 30, days_ahead: int = 365) -> list[CalendarEvent]:
        now = datetime.now().astimezone()
        q = query.lower()
        return [e for e in self.events(now - timedelta(days=days_back), now + timedelta(days=days_ahead))
                if q in e.title.lower() or q in (e.location or "").lower() or q in (e.description or "").lower()]
