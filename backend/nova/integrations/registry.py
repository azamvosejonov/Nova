"""Chooses which sources a user's pulse reads from.

Demo mode and a live account differ only here. Everything downstream — the
orchestrator, the agents, the store — is identical.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from nova.core.config import get_settings
from nova.core.logging import get_logger
from nova.integrations.base import CalendarSource, IntegrationError, MailSource
from nova.integrations.demo_source import DemoCalendarSource, DemoMailSource
from nova.store import repo

logger = get_logger("nova.integrations")

# Demo calendar sources hold created/moved events in memory for the session, so
# the same instance must be reused across requests for one user.
_demo_calendars: dict[str, DemoCalendarSource] = {}


def demo_calendar_for(user_id: str) -> DemoCalendarSource:
    if user_id not in _demo_calendars:
        _demo_calendars[user_id] = DemoCalendarSource()
    return _demo_calendars[user_id]


def reset_demo_calendar(user_id: str) -> None:
    _demo_calendars.pop(user_id, None)


def is_demo_mode(session: Session, user_id: str) -> bool:
    return repo.get_preferences(session, user_id).data_mode == "demo"


def get_mail_source(session: Session, user_id: str, *,
                    include_history: bool = False) -> MailSource:
    """The user's mail source, or a clear error explaining why there isn't one."""
    if is_demo_mode(session, user_id):
        return DemoMailSource(include_history=include_history)

    integration = repo.get_integration(session, user_id, "gmail")
    if integration is None or integration.status != "connected":
        raise IntegrationError("Gmail is not connected", provider="gmail",
                               kind="not_configured", recoverable=True)

    from nova.integrations.google_source import GmailSource

    return GmailSource(session=session, user_id=user_id, integration=integration)


def get_calendar_source(session: Session, user_id: str) -> CalendarSource:
    if is_demo_mode(session, user_id):
        return demo_calendar_for(user_id)

    integration = repo.get_integration(session, user_id, "google_calendar")
    if integration is None or integration.status != "connected":
        raise IntegrationError("Calendar is not connected", provider="google_calendar",
                               kind="not_configured", recoverable=True)

    from nova.integrations.google_source import GoogleCalendarSource

    return GoogleCalendarSource(session=session, user_id=user_id, integration=integration)


def google_oauth_available() -> bool:
    settings = get_settings()
    return settings.google_oauth_configured or bool(settings.google_oauth_secret_id)
