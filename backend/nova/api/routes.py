"""NOVA's HTTP surface.

Shaped around what the product needs to say, not around the tables underneath:
`/home` answers "is there anything I need to know?" in one round trip, because
that is the question the whole product exists to answer.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from nova.agents import conversation
from nova.agents.base import AgentUnavailable, active_engine, bedrock_health, engine_status
from nova.agents.orchestrator import Orchestrator
from nova.core.config import get_settings
from nova.core.i18n import (
    available_languages, currency_format, load_catalog, t,
)
from nova.core.logging import get_logger, trace_context
from nova.core.timeutil import is_valid_tz, to_local
from nova.core.security import (
    ConfirmationError, assert_action_allowed, issue_confirmation_token,
)
from nova.demo.seed import demo_status, seed_demo
from nova.domain import schemas as S
from nova.integrations.base import IntegrationError
from nova.integrations.registry import (
    get_calendar_source, get_mail_source, google_oauth_available, is_demo_mode,
)
from nova.store import repo
from nova.tools.context import tool_context

from nova.api.deps import (
    action_view, aware, change_view, current_user_id, entity_view, get_db, item_view,
    plan_view, reminder_view, resolve_language, run_view, timeline_view, utcnow,
)

logger = get_logger("nova.api")
router = APIRouter()


# ==========================================================================
# Health and metadata
# ==========================================================================


@router.get("/health")
def health(session: Session = Depends(get_db)) -> dict[str, Any]:
    """Liveness plus an honest statement of which reasoner is actually running."""
    settings = get_settings()
    return {
        "status": "ok",
        "app": settings.app_name,
        "env": settings.env,
        "reasoning": engine_status(),
        "storage": settings.storage_backend,
        "google_oauth_configured": google_oauth_available(),
        "time": utcnow(),
    }


@router.get("/health/bedrock")
def health_bedrock() -> dict[str, Any]:
    """Actively probe Bedrock. Separate route because it costs a real call."""
    return bedrock_health()


@router.get("/i18n/languages")
def languages() -> list[dict[str, str]]:
    return available_languages()


@router.get("/i18n/{code}")
def catalog(code: str) -> dict[str, Any]:
    return load_catalog(code)


# ==========================================================================
# Home — the one screen that matters
# ==========================================================================


@router.get("/home")
def home(session: Session = Depends(get_db), user_id: str = Depends(current_user_id),
         lang: str = Depends(resolve_language)) -> dict[str, Any]:
    """Everything the home screen needs, in one call.

    Deliberately not paginated and deliberately capped: if this endpoint ever
    needs paging, NOVA is surfacing too much and the product has drifted.
    """
    now = utcnow()
    pref = repo.get_preferences(session, user_id)
    user = repo.ensure_user(session, user_id)

    needs = repo.list_attention_items(session, user_id, statuses=["needs_attention"],
                                       limit=10)
    handled = repo.list_attention_items(session, user_id, statuses=["handled"], limit=20)

    day_end = now.replace(hour=23, minute=59, second=59)
    today_events = repo.list_timeline(session, user_id, start=now - timedelta(hours=2),
                                       end=day_end, limit=12)
    upcoming = repo.list_timeline(session, user_id, start=day_end,
                                   end=now + timedelta(days=7), limit=10)

    plans = repo.list_plans(session, user_id, statuses=["proposed", "accepted"],
                            upcoming_only=True, limit=6)
    reminders = repo.list_reminders(session, user_id, statuses=["proposed", "scheduled"],
                                     limit=20)
    reminders_by_plan: dict[str, list[Any]] = {}
    for reminder in reminders:
        reminders_by_plan.setdefault(reminder.plan_id or "", []).append(reminder)

    changes = repo.recent_changes(session, user_id, since=now - timedelta(days=7), limit=8)
    watching = repo.list_entities(session, user_id, limit=200)
    pulse = repo.last_pulse(session, user_id)
    signals_week = repo.count_signals(session, user_id, since=now - timedelta(days=7))

    return {
        "greeting": _greeting(now, lang, pref.timezone),
        "user_name": user.display_name,
        "language": lang,
        "data_mode": pref.data_mode,
        "reasoning": engine_status(),
        "needs_attention": [item_view(session, user_id, i) for i in needs],
        "today": [timeline_view(e) for e in today_events],
        "upcoming": [timeline_view(e) for e in upcoming],
        "plans": [plan_view(p, reminders_by_plan.get(p.id, [])) for p in plans],
        "changes": [change_view(c) for c in changes],
        "handled": [{"id": i.id, "title": i.title, "category": i.category,
                     "score": i.score} for i in handled],
        "watching_count": len([e for e in watching if e.active]),
        "attention": {
            "reviewed_this_week": signals_week,
            "surfaced": len(needs),
            "handled_quietly": len(handled),
        },
        "last_pulse": {
            "at": aware(pulse.started_at) if pulse else None,
            "stats": pulse.stats if pulse else {},
        },
    }


def _greeting(now: datetime, lang: str, tz: str | None = None) -> str:
    """Morning or evening according to the user's clock, not the server's."""
    hour = to_local(now, tz).hour
    if hour < 5:
        key = "greeting.night"
    elif hour < 12:
        key = "greeting.morning"
    elif hour < 18:
        key = "greeting.afternoon"
    else:
        key = "greeting.evening"
    return t(key, lang)


# ==========================================================================
# Attention items
# ==========================================================================


@router.get("/attention")
def attention(status: str = Query(default="needs_attention"),
              session: Session = Depends(get_db),
              user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    statuses = None if status == "all" else [s.strip() for s in status.split(",")]
    items = repo.list_attention_items(session, user_id, statuses=statuses, limit=60)
    return {"items": [item_view(session, user_id, i) for i in items], "count": len(items)}


@router.get("/attention/{item_id}")
def attention_detail(item_id: str, session: Session = Depends(get_db),
                     user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    item = repo.get_attention_item(session, user_id, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="not_found")
    view = item_view(session, user_id, item, include_trace=True)
    if item.change:
        view["related_timeline"] = [
            timeline_view(e) for e in
            repo.link_timeline_events(session, user_id, item.change.entity_key)]
        entity = repo.get_entity(session, user_id, item.change.entity_key)
        view["entity"] = entity_view(entity) if entity else None
    plans = [p for p in repo.list_plans(session, user_id, limit=40)
             if p.attention_item_id == item_id]
    view["plans"] = [plan_view(p, repo.plan_reminders(session, user_id, p.id))
                     for p in plans]
    return view


@router.get("/filtered")
def filtered(days: int = Query(default=7, ge=1, le=90),
             session: Session = Depends(get_db),
             user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    """What NOVA read and deliberately did not show you.

    The product's central claim is that it filters. A claim like that has to be
    inspectable, or it is just an assertion — so this returns the messages that
    were understood and set aside, with the reason for each.
    """
    since = utcnow() - timedelta(days=days)
    signals = repo.list_signals(session, user_id, since=since, limit=200)
    surfaced_ids = {
        i.signal_id for i in
        repo.list_attention_items(session, user_id, statuses=["needs_attention"], limit=200)
    }

    rows = [{
        "id": s.id,
        "title": s.title,
        "summary": s.summary,
        "sender": s.sender_name or s.sender,
        "category": s.category,
        "disposition": s.disposition,
        "importance": s.importance,
        "received_at": aware(s.received_at),
    } for s in signals if s.id not in surfaced_ids]

    by_disposition: dict[str, int] = {}
    for row in rows:
        by_disposition[row["disposition"]] = by_disposition.get(row["disposition"], 0) + 1

    return {
        "count": len(rows),
        "window_days": days,
        "by_disposition": by_disposition,
        "items": rows[:60],
    }


@router.get("/explain/{item_id}")
def explain(item_id: str, session: Session = Depends(get_db),
            user_id: str = Depends(current_user_id),
            lang: str = Depends(resolve_language)) -> dict[str, Any]:
    """"Why am I seeing this?" — evidence and mechanics, never inner monologue."""
    item = repo.get_attention_item(session, user_id, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="not_found")

    runs = repo.list_agent_runs(session, user_id, ids=item.agent_run_ids or [])
    steps: list[dict[str, str]] = []
    change = item.change

    if change:
        entity = repo.get_entity(session, user_id, change.entity_key)
        if entity:
            steps.append({"kind": "matched",
                          "text": f"Matched this to {entity.name}, first seen "
                                  f"{aware(entity.first_seen):%d %b %Y}."})
        for line in (change.evidence or []):
            steps.append({"kind": "evidence", "text": line})
        if change.delta:
            steps.append({"kind": "computed", "text": f"Difference: {change.delta}"})
        if change.annualized_impact:
            entity_currency = (entity.currency if entity else None) or "USD"
            amount = currency_format(abs(change.annualized_impact), entity_currency, lang)
            sign = "+" if change.annualized_impact > 0 else "−"
            steps.append({"kind": "computed",
                          "text": f"{t('detail.annualImpact', lang)}: {sign}{amount}"})
    for source in (item.sources or []):
        steps.append({"kind": "source",
                      "text": f"Source: {source.get('label', source.get('id'))}"})
    steps.append({"kind": "decision",
                  "text": f"Attention score {item.score}/100 → "
                          f"{'shown to you' if item.status == 'needs_attention' else 'handled quietly'}"})

    return {
        "item_id": item.id,
        "title": item.title,
        "reasoning": item.reasoning,
        "steps": steps,
        "security_flag": item.security_flag,
        "agent_runs": [run_view(r) for r in runs],
        "engine": active_engine(),
        "language": lang,
    }


class StatusUpdate(BaseModel):
    status: Literal["needs_attention", "handled", "dismissed", "snoozed"]
    snooze_hours: int | None = Field(default=None, ge=1, le=720)


@router.post("/attention/{item_id}/status")
def set_status(item_id: str, payload: StatusUpdate,
               session: Session = Depends(get_db),
               user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    snoozed_until = (utcnow() + timedelta(hours=payload.snooze_hours)
                     if payload.status == "snoozed" and payload.snooze_hours else None)
    item = repo.set_item_status(session, user_id, item_id, payload.status,
                                 snoozed_until=snoozed_until)
    if item is None:
        raise HTTPException(status_code=404, detail="not_found")
    repo.record_audit(session, user_id, action_type="update_attention_score",
                      actor="user", subject=item.title,
                      detail={"status": payload.status})
    return item_view(session, user_id, item)


# ==========================================================================
# Actions — the confirmation boundary
# ==========================================================================


@router.post("/actions/{action_id}/prepare")
def prepare_action(action_id: str, session: Session = Depends(get_db),
                   user_id: str = Depends(current_user_id),
                   lang: str = Depends(resolve_language)) -> dict[str, Any]:
    """Mint a short-lived token for one action.

    The token is issued by the server to the user's own session and is required
    to execute. The agent never sees it and cannot mint one, which is what makes
    "requires confirmation" a boundary rather than a label.
    """
    action = repo.get_action(session, user_id, action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="not_found")
    if action.status in (S.ActionStatus.COMPLETED, S.ActionStatus.EXECUTING):
        raise HTTPException(status_code=409, detail="already_resolved")

    token = issue_confirmation_token(action.id, action.action_type, ttl_seconds=900)
    return {
        "action": action_view(action),
        "confirmation_token": token,
        "expires_in_seconds": 900,
        "warning": {
            "irreversible": action.is_irreversible,
            "externally_visible": action.is_externally_visible,
            "text": t("actions.confirmBody", lang),
        },
    }


class ExecutePayload(BaseModel):
    confirmation_token: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)


@router.post("/actions/{action_id}/execute")
def execute_action(action_id: str, payload: ExecutePayload,
                   session: Session = Depends(get_db),
                   user_id: str = Depends(current_user_id),
                   lang: str = Depends(resolve_language)) -> dict[str, Any]:
    """Run an action the user has explicitly confirmed."""
    action = repo.get_action(session, user_id, action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="not_found")

    try:
        assert_action_allowed(action.action_type,
                              confirmed_token=payload.confirmation_token,
                              action_id=action.id)
    except ConfirmationError as exc:
        repo.record_audit(session, user_id, action_type=action.action_type, actor="user",
                          outcome="denied", authority="confirmation_required",
                          subject=action.label, detail={"reason": str(exc)})
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    action.status = S.ActionStatus.EXECUTING
    session.flush()

    try:
        result = _perform(session, user_id, action, payload.parameters, lang)
        action.status = S.ActionStatus.COMPLETED
        action.result = result
        action.resolved_at = utcnow()
        outcome = "ok"
    except IntegrationError as exc:
        action.status = S.ActionStatus.FAILED
        action.result = str(exc)
        outcome = "failed"
        session.flush()
        repo.record_audit(session, user_id, action_type=action.action_type, actor="user",
                          outcome=outcome, authority="user_confirmed",
                          subject=action.label, detail={"error": exc.kind})
        raise HTTPException(status_code=502, detail={"kind": exc.kind,
                                                     "provider": exc.provider}) from exc
    except Exception as exc:
        action.status = S.ActionStatus.FAILED
        action.result = f"{type(exc).__name__}"
        session.flush()
        logger.exception("action execution failed")
        raise HTTPException(status_code=500, detail="action_failed") from exc

    session.flush()
    repo.record_audit(session, user_id, action_type=action.action_type, actor="user",
                      outcome=outcome, authority="user_confirmed",
                      subject=action.label, detail={"result": action.result})
    return action_view(action)


@router.post("/actions/{action_id}/reject")
def reject_action(action_id: str, session: Session = Depends(get_db),
                  user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    action = repo.get_action(session, user_id, action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="not_found")
    action.status = S.ActionStatus.REJECTED
    action.resolved_at = utcnow()
    session.flush()
    repo.record_audit(session, user_id, action_type=action.action_type, actor="user",
                      outcome="rejected", authority="user_declined", subject=action.label)
    return action_view(action)


def _perform(session: Session, user_id: str, action: Any,
             parameters: dict[str, Any], lang: str) -> str:
    """Carry out a confirmed action against the real integration."""
    kind = action.action_type

    if kind == "review_manually":
        return "acknowledged"

    if kind == "create_calendar_event":
        calendar = get_calendar_source(session, user_id)
        payload = {**(action.payload or {}), **parameters}
        starts_at = _parse_dt(payload.get("starts_at"))
        if starts_at is None:
            raise HTTPException(status_code=400, detail="starts_at_required")
        event = S.RawCalendarEvent(
            id=f"nova-{action.id}",
            title=str(payload.get("title") or action.label)[:200],
            description=str(payload.get("description") or ""),
            location=payload.get("location"),
            starts_at=starts_at,
            ends_at=_parse_dt(payload.get("ends_at")) or starts_at + timedelta(hours=1),
            organizer=None,
        )
        external_id = calendar.create_event(event)
        repo.upsert_calendar_event(session, user_id, event,
                                    entity_key=payload.get("entity_key"),
                                    is_demo=is_demo_mode(session, user_id))
        return f"created:{external_id}"

    if kind == "modify_calendar_event":
        calendar = get_calendar_source(session, user_id)
        payload = {**(action.payload or {}), **parameters}
        event_id = payload.get("event_id")
        new_start = _parse_dt(parameters.get("new_start") or payload.get("suggested_slot"))
        if not event_id or new_start is None:
            raise HTTPException(status_code=400, detail="event_id_and_new_start_required")
        calendar.move_event(event_id, new_start)
        return f"moved:{event_id}:{new_start.isoformat()}"

    if kind == "archive_email":
        mail = get_mail_source(session, user_id)
        message_id = (action.payload or {}).get("message_id")
        if not message_id:
            raise HTTPException(status_code=400, detail="message_id_required")
        mail.archive(message_id)
        return f"archived:{message_id}"

    if kind == "cancel_subscription":
        # NOVA does not hold a payment relationship with any vendor, so it must
        # not claim to have cancelled anything. It records the user's intent and
        # tells them plainly that the last step is theirs.
        entity_key = (action.payload or {}).get("entity_key")
        if entity_key:
            entity = repo.get_entity(session, user_id, entity_key)
            if entity:
                entity.active = False
                session.flush()
        return "marked_for_cancellation"

    raise HTTPException(status_code=400, detail=f"unsupported_action:{kind}")


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ==========================================================================
# Timeline, changes, plans, reminders
# ==========================================================================


@router.get("/timeline")
def timeline(days_back: int = Query(default=7, ge=0, le=365),
             days_ahead: int = Query(default=45, ge=1, le=365),
             session: Session = Depends(get_db),
             user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    now = utcnow()
    events = repo.list_timeline(session, user_id, start=now - timedelta(days=days_back),
                                 end=now + timedelta(days=days_ahead), limit=300)
    plans = repo.list_plans(session, user_id, limit=40)
    reminders = repo.list_reminders(session, user_id, upcoming_only=False, limit=100)
    by_plan: dict[str, list[Any]] = {}
    for reminder in reminders:
        by_plan.setdefault(reminder.plan_id or "", []).append(reminder)
    return {
        "now": now,
        "events": [timeline_view(e) for e in events],
        "plans": [plan_view(p, by_plan.get(p.id, [])) for p in plans],
    }


@router.get("/changes")
def changes(days: int = Query(default=30, ge=1, le=365),
            session: Session = Depends(get_db),
            user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    rows = repo.recent_changes(session, user_id,
                                since=utcnow() - timedelta(days=days), limit=100)
    return {"changes": [change_view(c) for c in rows], "count": len(rows)}


@router.get("/watching")
def watching(session: Session = Depends(get_db),
             user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    """Everything NOVA is keeping an eye on, so memory is never a black box."""
    entities = repo.list_entities(session, user_id, limit=300)
    subs = [e for e in entities if e.kind == "subscription"]
    monthly = sum((e.current_amount or 0) if e.billing_period == "monthly"
                  else (e.current_amount or 0) / 12 if e.billing_period == "yearly" else 0
                  for e in subs if (e.currency or "USD") == "USD")
    return {
        "entities": [entity_view(e) for e in entities],
        "subscription_count": len(subs),
        "estimated_monthly_usd": round(monthly, 2),
    }


@router.get("/plans")
def plans(session: Session = Depends(get_db),
          user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    rows = repo.list_plans(session, user_id, upcoming_only=True, limit=40)
    return {"plans": [plan_view(p, repo.plan_reminders(session, user_id, p.id))
                      for p in rows]}


class PlanDecision(BaseModel):
    accept: bool
    set_reminders: bool = True


@router.post("/plans/{plan_id}/decision")
def decide_plan(plan_id: str, payload: PlanDecision,
                session: Session = Depends(get_db),
                user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    """Accept or discard a plan. Accepting is what arms its reminders."""
    plan = repo.get_plan(session, user_id, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="not_found")

    status = "accepted" if payload.accept else "discarded"
    repo.set_plan_status(session, user_id, plan_id, status)

    for reminder in repo.plan_reminders(session, user_id, plan_id):
        if payload.accept and payload.set_reminders:
            repo.set_reminder_status(session, user_id, reminder.id, "scheduled")
        else:
            repo.set_reminder_status(session, user_id, reminder.id, "cancelled")

    repo.record_audit(session, user_id, action_type="plan_decision", actor="user",
                      outcome=status, authority="user_confirmed", subject=plan.title,
                      detail={"reminders": payload.set_reminders})
    session.flush()
    return plan_view(plan, repo.plan_reminders(session, user_id, plan_id))


@router.get("/reminders")
def reminders(session: Session = Depends(get_db),
              user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    """Scheduled reminders and alarms.

    The browser cannot own a device alarm clock. NOVA stores the intent and the
    client schedules a notification while it is open; `channel` is the seam a
    native app would plug into.
    """
    rows = repo.list_reminders(session, user_id, upcoming_only=True, limit=60)
    return {
        "reminders": [reminder_view(r) for r in rows],
        "delivery": {
            "channel": "browser",
            "reliable_while_open": True,
            "native_alarm_supported": False,
        },
    }


class ReminderDecision(BaseModel):
    status: Literal["scheduled", "cancelled", "fired", "proposed"]


@router.post("/reminders/{reminder_id}/status")
def set_reminder(reminder_id: str, payload: ReminderDecision,
                 session: Session = Depends(get_db),
                 user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    reminder = repo.set_reminder_status(session, user_id, reminder_id, payload.status)
    if reminder is None:
        raise HTTPException(status_code=404, detail="not_found")
    repo.record_audit(session, user_id, action_type="set_reminder", actor="user",
                      outcome=payload.status, authority="user_confirmed",
                      subject=reminder.title)
    return reminder_view(reminder)


# ==========================================================================
# Ask
# ==========================================================================


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


@router.post("/ask")
def ask(payload: Question, session: Session = Depends(get_db),
        user_id: str = Depends(current_user_id),
        lang: str = Depends(resolve_language)) -> dict[str, Any]:
    user = repo.ensure_user(session, user_id)
    with trace_context() as trace_id:
        with tool_context(session, user_id, lang, is_demo_mode(session, user_id)):
            try:
                outcome = conversation.ask(payload.question, language=lang,
                                            user_name=user.display_name)
            except AgentUnavailable as exc:
                raise HTTPException(status_code=503, detail={
                    "kind": "reasoning_unavailable", "cause": exc.cause,
                    "message": t("states.aiUnavailableBody", lang)}) from exc

        run = repo.save_agent_run(session, user_id, outcome.record.to_dict(),
                                   decision_summary="answered")
        answer = outcome.output
        return {
            "answer": answer.answer if answer else outcome.text,
            "highlights": answer.highlights if answer else [],
            "referenced_ids": answer.referenced_ids if answer else [],
            "trace_id": trace_id,
            "engine": active_engine(),
            "agent_run": run_view(repo.list_agent_runs(session, user_id,
                                                        ids=[run.id])[0]),
            "language": lang,
        }


# ==========================================================================
# Pulse — run the loop on demand
# ==========================================================================


@router.post("/pulse")
def pulse(session: Session = Depends(get_db),
          user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    """Collect from the connected sources and run the full NOVA loop once."""
    now = utcnow()
    degraded: list[str] = []
    messages: list[S.RawMessage] = []
    events: list[S.RawCalendarEvent] = []

    try:
        mail = get_mail_source(session, user_id)
        messages = mail.fetch_messages(since=now - timedelta(days=14), limit=40)
    except IntegrationError as exc:
        degraded.append(exc.provider)
        logger.warning("mail source unavailable: %s", exc.kind)

    try:
        calendar = get_calendar_source(session, user_id)
        events = calendar.fetch_events(start=now - timedelta(days=7),
                                        end=now + timedelta(days=60))
    except IntegrationError as exc:
        degraded.append(exc.provider)
        logger.warning("calendar source unavailable: %s", exc.kind)

    if not messages and not events and degraded:
        raise HTTPException(status_code=503, detail={"kind": "no_sources",
                                                     "degraded": degraded})

    orchestrator = Orchestrator(session, user_id,
                                is_demo=is_demo_mode(session, user_id))
    result = orchestrator.run_pulse(messages=messages, events=events, degraded=degraded)
    return result.model_dump(mode="json")


# ==========================================================================
# Demo
# ==========================================================================


@router.get("/demo/status")
def demo_state(session: Session = Depends(get_db),
               user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    return demo_status(session, user_id)


@router.post("/demo/seed")
def demo_seed(reset: bool = Query(default=True),
              session: Session = Depends(get_db),
              user_id: str = Depends(current_user_id),
              lang: str = Depends(resolve_language)) -> dict[str, Any]:
    """Replay the demo world through the real pipeline."""
    return seed_demo(session, user_id, reset=reset, language=lang)


# ==========================================================================
# Settings, privacy, integrations
# ==========================================================================


@router.get("/settings")
def get_settings_route(session: Session = Depends(get_db),
                       user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    pref = repo.get_preferences(session, user_id)
    user = repo.ensure_user(session, user_id)
    return {
        "language": pref.language,
        "sensitivity": pref.sensitivity,
        "autonomy": pref.autonomy,
        "timezone": pref.timezone,
        "quiet_hours_start": pref.quiet_hours_start,
        "quiet_hours_end": pref.quiet_hours_end,
        "store_content": pref.store_content,
        "retention_days": pref.retention_days,
        "onboarded": pref.onboarded,
        "data_mode": pref.data_mode,
        "display_name": user.display_name,
        "languages": available_languages(),
        "reasoning": engine_status(),
    }


class SettingsUpdate(BaseModel):
    language: str | None = None
    sensitivity: Literal["high", "balanced", "low"] | None = None
    autonomy: Literal["assisted", "balanced", "autopilot"] | None = None
    timezone: str | None = Field(default=None, max_length=64)
    quiet_hours_start: int | None = Field(default=None, ge=0, le=23)
    quiet_hours_end: int | None = Field(default=None, ge=0, le=23)
    store_content: bool | None = None
    retention_days: int | None = Field(default=None, ge=7, le=3650)
    onboarded: bool | None = None
    data_mode: Literal["demo", "live"] | None = None
    display_name: str | None = Field(default=None, max_length=120)


@router.put("/settings")
def update_settings(payload: SettingsUpdate, session: Session = Depends(get_db),
                    user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    fields = payload.model_dump(exclude_none=True)
    # An invalid zone from a client must never corrupt stored state.
    if fields.get("timezone") and not is_valid_tz(fields["timezone"]):
        raise HTTPException(status_code=422, detail="invalid_timezone")
    display_name = fields.pop("display_name", None)
    if display_name is not None:
        repo.ensure_user(session, user_id).display_name = display_name
    previous_language = repo.get_preferences(session, user_id).language
    if fields:
        repo.update_preferences(session, user_id, **fields)
    repo.record_audit(session, user_id, action_type="update_settings", actor="user",
                      detail={k: v for k, v in fields.items()})
    session.flush()

    # Insights are written in the language they were generated in. Switching
    # language should not leave a screen half-translated, so on demo data —
    # which is cheap and disposable — NOVA regenerates them. Real accounts keep
    # their existing insights and produce new ones in the new language, because
    # silently re-running an agent over someone's live mailbox is not a setting
    # change.
    new_language = fields.get("language")
    if new_language and new_language != previous_language:
        pref = repo.get_preferences(session, user_id)
        if pref.data_mode == "demo" and repo.list_attention_items(session, user_id, limit=1):
            seed_demo(session, user_id, reset=True, language=new_language)

    return get_settings_route(session, user_id)


@router.get("/integrations")
def integrations(session: Session = Depends(get_db),
                 user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    demo = is_demo_mode(session, user_id)
    out = []
    for provider, scopes in (("gmail", ["gmail.readonly"]),
                             ("google_calendar", ["calendar.readonly", "calendar.events"])):
        record = repo.get_integration(session, user_id, provider)
        if demo:
            status = "demo"
            connected = True
        elif record is None:
            status = "not_configured" if not google_oauth_available() else "disconnected"
            connected = False
        else:
            status = record.status
            connected = record.status == "connected"
        out.append({
            "provider": provider,
            "connected": connected,
            "status": status,
            "account_email": (record.account_email if record else None),
            "scopes": (record.scopes if record else scopes),
            "last_sync_at": aware(record.last_sync_at) if record else None,
            "error": (record.last_error if record else None),
        })
    return {
        "integrations": out,
        "oauth_configured": google_oauth_available(),
        "data_mode": "demo" if demo else "live",
    }


@router.delete("/integrations/{provider}")
def disconnect(provider: str, session: Session = Depends(get_db),
               user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    """Disconnect and destroy the stored credential."""
    if provider not in ("gmail", "google_calendar"):
        raise HTTPException(status_code=400, detail="unknown_provider")
    removed = repo.delete_integration(session, user_id, provider)
    repo.record_audit(session, user_id, action_type="disconnect_integration", actor="user",
                      outcome="ok" if removed else "noop", authority="user_confirmed",
                      subject=provider)
    return {"provider": provider, "disconnected": True, "token_deleted": removed}


@router.get("/privacy/export")
def export_data(session: Session = Depends(get_db),
                user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    repo.record_audit(session, user_id, action_type="export_data", actor="user")
    return repo.export_user_data(session, user_id)


@router.get("/privacy/audit")
def audit_log(session: Session = Depends(get_db),
              user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    rows = repo.list_audit(session, user_id, limit=200)
    return {"events": [{
        "id": e.id, "action_type": e.action_type, "actor": e.actor,
        "outcome": e.outcome, "authority": e.authority, "subject": e.subject,
        "detail": e.detail, "created_at": aware(e.created_at),
    } for e in rows]}


class DeleteConfirm(BaseModel):
    confirm: Literal["DELETE"]
    keep_preferences: bool = True


@router.post("/privacy/delete")
def delete_data(payload: DeleteConfirm = Body(...),
                session: Session = Depends(get_db),
                user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    """Erase everything NOVA holds. Requires an explicit literal confirmation."""
    counts = repo.purge_user_data(session, user_id,
                                   keep_preferences=payload.keep_preferences)
    repo.record_audit(session, user_id, action_type="delete_all_data", actor="user",
                      authority="user_confirmed", detail=counts)
    return {"deleted": counts}


@router.get("/activity")
def activity(limit: int = Query(default=60, ge=1, le=200),
             session: Session = Depends(get_db),
             user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    runs = repo.list_agent_runs(session, user_id, limit=limit)
    return {"runs": [run_view(r) for r in runs], "engine": active_engine()}
