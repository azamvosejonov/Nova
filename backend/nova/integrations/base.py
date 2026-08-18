"""The contract every source of information implements.

Demo data and a real Gmail account enter NOVA through exactly the same
interface, so the agent loop cannot tell them apart. That is what makes the demo
honest: it exercises the real pipeline rather than a parallel fake one.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Sequence

from nova.domain.schemas import RawCalendarEvent, RawMessage


class IntegrationError(Exception):
    """A source failed in a way the user may need to know about."""

    def __init__(self, message: str, *, provider: str, kind: str = "unavailable",
                 recoverable: bool = True) -> None:
        super().__init__(message)
        self.provider = provider
        # unavailable | auth_expired | not_configured | rate_limited | forbidden
        self.kind = kind
        self.recoverable = recoverable


@dataclass
class SourceStatus:
    provider: str
    connected: bool
    status: str
    account_email: str | None = None
    scopes: Sequence[str] = ()
    last_sync_at: datetime | None = None
    error: str | None = None


class MailSource(ABC):
    """Somewhere messages come from."""

    provider: str

    @abstractmethod
    def fetch_messages(self, *, since: datetime | None = None,
                       limit: int = 25) -> list[RawMessage]:
        ...

    @abstractmethod
    def status(self) -> SourceStatus:
        ...

    def archive(self, message_id: str) -> None:
        """Archive a message. Only ever called after explicit confirmation."""
        raise NotImplementedError


class CalendarSource(ABC):
    """Somewhere events come from, and optionally go to."""

    provider: str

    @abstractmethod
    def fetch_events(self, *, start: datetime, end: datetime,
                     limit: int = 100) -> list[RawCalendarEvent]:
        ...

    @abstractmethod
    def status(self) -> SourceStatus:
        ...

    def create_event(self, event: RawCalendarEvent) -> str:
        """Create an event. Only ever called after explicit confirmation."""
        raise NotImplementedError

    def move_event(self, event_id: str, new_start: datetime,
                   new_end: datetime | None = None) -> None:
        """Move an event. Only ever called after explicit confirmation."""
        raise NotImplementedError
