"""Seeding the demo world by actually living through it.

The demo is not a fixture of finished insights. It replays a month in two steps:
NOVA first reads the older messages and forms memories, then reads today's
messages and reacts to them. The Adobe comparison works for the same reason it
would work on a real account — because the $49 invoice was genuinely processed
first, and is genuinely in the database when the $59 notice arrives.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from nova.agents.orchestrator import Orchestrator
from nova.core.logging import get_logger, log
from nova.demo import scenario
from nova.integrations.demo_source import DemoMailSource
from nova.integrations.registry import demo_calendar_for, reset_demo_calendar
from nova.store import repo

logger = get_logger("nova.demo")


def seed_demo(session: Session, user_id: str, *, reset: bool = True,
              language: str | None = None) -> dict[str, Any]:
    """Run NOVA over the demo world. Returns what each wave produced."""
    # One transaction from start to finish. Committing after the purge would
    # expose an empty database to any concurrent read — which is exactly what a
    # client does when it reloads the home screen after changing language.
    if reset:
        repo.purge_user_data(session, user_id, keep_preferences=True, demo_only=True)
        reset_demo_calendar(user_id)
        session.flush()

    user = repo.ensure_user(session, user_id, email=scenario.DEMO_ACCOUNT, is_demo=True)
    if not user.display_name:
        user.display_name = scenario.DEMO_NAME
    scenario.set_demo_timezone(
        getattr(repo.get_preferences(session, user_id), "timezone", None))
    repo.update_preferences(session, user_id, data_mode="demo",
                            **({"language": language} if language else {}))
    session.flush()

    calendar = demo_calendar_for(user_id)
    window_start = datetime.now(timezone.utc) - timedelta(days=40)
    window_end = datetime.now(timezone.utc) + timedelta(days=60)
    events = calendar.fetch_events(start=window_start, end=window_end)

    # Wave 1 — a month ago. NOVA learns; nothing should be surfaced from this.
    history = DemoMailSource(include_history=True).fetch_messages(limit=50)
    past = Orchestrator(session, user_id, is_demo=True).run_pulse(
        messages=history, events=events)
    session.flush()

    # Wave 2 — today. Now the comparisons have something to compare against.
    current = DemoMailSource(include_history=False).fetch_messages(limit=50)
    today = Orchestrator(session, user_id, is_demo=True).run_pulse(
        messages=current, events=events)
    session.flush()

    result = {
        "history_pulse": past.model_dump(mode="json"),
        "today_pulse": today.model_dump(mode="json"),
        "messages_total": len(history) + len(current),
        "scenarios": list(scenario.SCENARIO_GUIDE),
    }
    log(logger, 20, "demo seeded",
        history_analyzed=past.messages_analyzed, today_analyzed=today.messages_analyzed,
        surfaced=today.items_surfaced, handled=today.items_handled,
        changes=today.changes_detected)
    return result


def demo_status(session: Session, user_id: str) -> dict[str, Any]:
    """Whether the demo has been seeded, for the UI to decide what to show."""
    items = repo.list_attention_items(session, user_id, limit=5)
    entities = repo.list_entities(session, user_id, limit=5)
    return {
        "seeded": bool(items or entities),
        "attention_items": len(repo.list_attention_items(session, user_id, limit=100)),
        "entities": len(repo.list_entities(session, user_id)),
        "scenarios": list(scenario.SCENARIO_GUIDE),
    }
