"""Demo mail and calendar sources.

These implement exactly the same interface as the Google ones, so the demo runs
through the real orchestrator, the real agents and the real database. The only
thing that differs is where the bytes came from.
"""

from __future__ import annotations

from datetime import datetime, timezone

from nova.demo import scenario
from nova.domain.schemas import RawCalendarEvent, RawMessage
from nova.integrations.base import CalendarSource, MailSource, SourceStatus


class DemoMailSource(MailSource):
    provider = "gmail"

    def __init__(self, *, include_history: bool = False) -> None:
        self.include_history = include_history

    def fetch_messages(self, *, since: datetime | None = None,
                       limit: int = 25) -> list[RawMessage]:
        messages = (scenario.history_messages() if self.include_history
                    else scenario.current_messages())
        if since is not None:
            cutoff = since if since.tzinfo else since.replace(tzinfo=timezone.utc)
            messages = [m for m in messages if m.received_at >= cutoff]
        messages.sort(key=lambda m: m.received_at)
        return messages[:limit]

    def status(self) -> SourceStatus:
        return SourceStatus(provider="gmail", connected=True, status="demo",
                            account_email=scenario.DEMO_ACCOUNT,
                            scopes=["gmail.readonly"])

    def archive(self, message_id: str) -> None:
        # Demo mail is immutable; archiving is recorded in the audit log by the
        # caller and has no external effect.
        return None


class DemoCalendarSource(CalendarSource):
    provider = "google_calendar"

    def __init__(self) -> None:
        self._created: list[RawCalendarEvent] = []
        self._moved: dict[str, datetime] = {}

    def fetch_events(self, *, start: datetime, end: datetime,
                     limit: int = 100) -> list[RawCalendarEvent]:
        events = list(scenario.calendar_events()) + self._created
        for event in events:
            if event.id in self._moved:
                delta = event.ends_at - event.starts_at if event.ends_at else None
                event.starts_at = self._moved[event.id]
                if delta:
                    event.ends_at = event.starts_at + delta
        out = [e for e in events if start <= e.starts_at <= end]
        out.sort(key=lambda e: e.starts_at)
        return out[:limit]

    def status(self) -> SourceStatus:
        return SourceStatus(provider="google_calendar", connected=True, status="demo",
                            account_email=scenario.DEMO_ACCOUNT,
                            scopes=["calendar.readonly"])

    def create_event(self, event: RawCalendarEvent) -> str:
        self._created.append(event)
        return event.id

    def move_event(self, event_id: str, new_start: datetime,
                   new_end: datetime | None = None) -> None:
        self._moved[event_id] = new_start
