"""Shared FastAPI dependencies and view-model builders."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterator

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from nova.core.i18n import negotiate_language
from nova.store import repo
from nova.store.db import get_session_factory


def get_db() -> Iterator[Session]:
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def current_user_id(request: Request) -> str:
    """The active user.

    This build ships a single local profile: NOVA is a personal agent and the
    hackathon deliverable runs on one machine. The identifier is threaded
    through every repository call and every tool context, so adding real
    authentication means replacing this one function — not auditing the
    codebase for missing user scoping.
    """
    return getattr(request.app.state, "user_id", repo.DEMO_USER_ID)


def resolve_language(
    session: Session = Depends(get_db),
    user_id: str = Depends(current_user_id),
    accept_language: str | None = Header(default=None, alias="Accept-Language"),
    x_nova_language: str | None = Header(default=None, alias="X-NOVA-Language"),
) -> str:
    """Explicit header wins, then the stored preference, then the browser."""
    if x_nova_language:
        return negotiate_language(None, x_nova_language)
    stored = repo.get_preferences(session, user_id).language
    return negotiate_language(accept_language, stored)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------
# Row → API shape
# --------------------------------------------------------------------------


def action_view(action: Any) -> dict[str, Any]:
    return {
        "id": action.id,
        "action_type": action.action_type,
        "label": action.label,
        "description": action.description,
        "status": action.status,
        "requires_confirmation": action.requires_confirmation,
        "is_irreversible": action.is_irreversible,
        "is_externally_visible": action.is_externally_visible,
        "payload": action.payload or {},
        "result": action.result,
        "created_at": aware(action.created_at),
        "resolved_at": aware(action.resolved_at),
    }


def change_view(change: Any) -> dict[str, Any] | None:
    if change is None:
        return None
    return {
        "id": change.id,
        "change_type": change.change_type,
        "entity_key": change.entity_key,
        "entity_name": change.entity_name,
        "headline": change.headline,
        "previous_value": change.previous_value,
        "new_value": change.new_value,
        "delta": change.delta,
        "delta_amount": change.delta_amount,
        "annualized_impact": change.annualized_impact,
        "significance": change.significance,
        "evidence": change.evidence or [],
        "sources": change.sources or [],
        "occurs_at": aware(change.occurs_at),
        "detected_at": aware(change.detected_at),
        "language": change.language,
    }


def item_view(session: Session, user_id: str, item: Any, *,
              include_trace: bool = False) -> dict[str, Any]:
    view: dict[str, Any] = {
        "id": item.id,
        "status": item.status,
        "priority": item.priority,
        "score": item.score,
        "category": item.category,
        "title": item.title,
        "what_happened": item.what_happened,
        "why_it_matters": item.why_it_matters,
        "recommendation": item.recommendation,
        "reasoning": item.reasoning,
        "language": item.language,
        "change": change_view(item.change),
        "sources": item.sources or [],
        "actions": [action_view(a) for a in item.actions],
        "security_flag": item.security_flag,
        "created_at": aware(item.created_at),
        "updated_at": aware(item.updated_at),
        "time_sensitive_until": aware(item.time_sensitive_until),
        "agent_runs": [],
    }
    if include_trace:
        runs = repo.list_agent_runs(session, user_id, ids=item.agent_run_ids or [])
        view["agent_runs"] = [run_view(r) for r in runs]
    return view


def run_view(run: Any) -> dict[str, Any]:
    return {
        "id": run.id,
        "agent": run.agent,
        "model_id": run.model_id,
        "trace_id": run.trace_id,
        "duration_ms": run.duration_ms,
        "input_tokens": run.input_tokens,
        "output_tokens": run.output_tokens,
        "cycles": run.cycles,
        "tool_calls": run.tool_calls or [],
        "stop_reason": run.stop_reason,
        "error": run.error,
        "decision_summary": run.decision_summary,
        "created_at": aware(run.created_at),
    }


def timeline_view(event: Any) -> dict[str, Any]:
    return {
        "id": event.id,
        "occurs_at": aware(event.occurs_at),
        "kind": event.kind,
        "title": event.title,
        "subtitle": event.subtitle,
        "detail": event.detail,
        "entity_key": event.entity_key,
        "category": event.category,
        "priority": event.priority,
        "is_all_day": event.is_all_day,
        "sources": event.sources or [],
        "related_ids": event.related_ids or [],
        "attention_item_id": event.attention_item_id,
        "language": event.language,
    }


def plan_view(plan: Any, reminders: list[Any] | None = None) -> dict[str, Any]:
    by_step = {r.plan_step_id: r for r in (reminders or []) if r.plan_step_id}
    return {
        "id": plan.id,
        "plan_type": plan.plan_type,
        "title": plan.title,
        "summary": plan.summary,
        "status": plan.status,
        "anchor_at": aware(plan.anchor_at),
        "anchor_title": plan.anchor_title,
        "entity_key": plan.entity_key,
        "attention_item_id": plan.attention_item_id,
        "assumptions": plan.assumptions or [],
        "language": plan.language,
        "created_at": aware(plan.created_at),
        "accepted_at": aware(plan.accepted_at),
        "steps": [{
            "id": s.id,
            "occurs_at": aware(s.occurs_at),
            "title": s.title,
            "detail": s.detail,
            "step_kind": s.step_kind,
            "duration_minutes": s.duration_minutes,
            "is_estimate": s.is_estimate,
            "estimate_basis": s.estimate_basis,
            "creates_reminder": s.creates_reminder,
            "reminder": reminder_view(by_step[s.id]) if s.id in by_step else None,
        } for s in plan.steps],
    }


def reminder_view(reminder: Any) -> dict[str, Any]:
    return {
        "id": reminder.id,
        "kind": reminder.kind,
        "title": reminder.title,
        "body": reminder.body,
        "fire_at": aware(reminder.fire_at),
        "status": reminder.status,
        "plan_id": reminder.plan_id,
        "entity_key": reminder.entity_key,
        "language": reminder.language,
        "channel": reminder.channel,
    }


def entity_view(entity: Any) -> dict[str, Any]:
    return {
        "entity_key": entity.entity_key,
        "kind": entity.kind,
        "name": entity.name,
        "vendor": entity.vendor,
        "amount": entity.current_amount,
        "currency": entity.currency,
        "billing_period": entity.billing_period,
        "next_occurrence": aware(entity.next_occurrence),
        "first_seen": aware(entity.first_seen),
        "last_seen": aware(entity.last_seen),
        "history": entity.history or [],
        "active": entity.active,
    }
