"""Data access. Everything that touches the database goes through here."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Sequence

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from nova.core.logging import get_logger
from nova.domain import schemas as S
from nova.matching.entity import MatchCandidate, merge_aliases
from nova.store import models as M

logger = get_logger("nova.repo")

DEMO_USER_ID = "demo0000000000000000000000000001"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    """SQLite drops tzinfo; restore UTC so comparisons never explode."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------
# Users and preferences
# --------------------------------------------------------------------------


def ensure_user(session: Session, user_id: str = DEMO_USER_ID, *,
                email: str | None = None, is_demo: bool = True) -> M.User:
    user = session.get(M.User, user_id)
    if user is None:
        user = M.User(id=user_id, email=email, is_demo=is_demo)
        session.add(user)
        session.flush()
    if user.preference is None:
        session.add(M.UserPreference(user_id=user.id))
        session.flush()
        session.refresh(user)
    return user


def get_preferences(session: Session, user_id: str) -> M.UserPreference:
    ensure_user(session, user_id)
    pref = session.get(M.UserPreference, user_id)
    if pref is None:  # pragma: no cover - ensure_user guarantees this
        pref = M.UserPreference(user_id=user_id)
        session.add(pref)
        session.flush()
    return pref


def update_preferences(session: Session, user_id: str, **fields: Any) -> M.UserPreference:
    pref = get_preferences(session, user_id)
    for key, value in fields.items():
        if value is not None and hasattr(pref, key):
            setattr(pref, key, value)
    session.flush()
    return pref


def user_language(session: Session, user_id: str) -> str:
    return get_preferences(session, user_id).language


# --------------------------------------------------------------------------
# Email signals
# --------------------------------------------------------------------------


def signal_exists(session: Session, user_id: str, fingerprint: str) -> bool:
    stmt = select(M.EmailSignal.id).where(
        M.EmailSignal.user_id == user_id, M.EmailSignal.fingerprint == fingerprint)
    return session.execute(stmt).first() is not None


def save_signal(session: Session, user_id: str, *, message: S.RawMessage,
                analysis: S.MessageAnalysis, fingerprint: str,
                injection: dict[str, Any], excerpt: str | None,
                is_demo: bool) -> M.EmailSignal:
    signal = M.EmailSignal(
        user_id=user_id,
        message_id=message.id,
        thread_id=message.thread_id,
        fingerprint=fingerprint,
        sender=message.sender[:320],
        sender_name=message.sender_name,
        subject=message.subject[:500],
        received_at=message.received_at,
        category=str(analysis.category),
        disposition=str(analysis.disposition),
        importance=analysis.importance,
        confidence=analysis.confidence,
        detected_language=analysis.detected_language,
        title=analysis.title[:300],
        summary=analysis.summary,
        action_hint=(analysis.action_hint or None),
        is_automated_sender=analysis.is_automated_sender,
        entities=[e.model_dump(mode="json") for e in analysis.entities],
        injection_risk=int(injection.get("risk", 0)),
        injection_findings=injection.get("findings", []),
        excerpt=excerpt,
        is_demo=is_demo,
    )
    session.add(signal)
    session.flush()
    return signal


def list_signals(session: Session, user_id: str, *, limit: int = 100,
                 since: datetime | None = None,
                 dispositions: Sequence[str] | None = None) -> list[M.EmailSignal]:
    stmt = select(M.EmailSignal).where(M.EmailSignal.user_id == user_id)
    if since:
        stmt = stmt.where(M.EmailSignal.received_at >= since)
    if dispositions:
        stmt = stmt.where(M.EmailSignal.disposition.in_(list(dispositions)))
    stmt = stmt.order_by(M.EmailSignal.received_at.desc()).limit(limit)
    return list(session.execute(stmt).scalars())


def count_signals(session: Session, user_id: str, *, since: datetime | None = None) -> int:
    stmt = select(func.count(M.EmailSignal.id)).where(M.EmailSignal.user_id == user_id)
    if since:
        stmt = stmt.where(M.EmailSignal.received_at >= since)
    return int(session.execute(stmt).scalar() or 0)


# --------------------------------------------------------------------------
# Calendar
# --------------------------------------------------------------------------


def upsert_calendar_event(session: Session, user_id: str, event: S.RawCalendarEvent,
                          *, entity_key: str | None = None,
                          is_demo: bool = True) -> tuple[M.CalendarEventRecord, dict[str, Any]]:
    """Store a calendar event, returning it plus whatever changed since last time."""
    stmt = select(M.CalendarEventRecord).where(
        M.CalendarEventRecord.user_id == user_id,
        M.CalendarEventRecord.external_id == event.id)
    record = session.execute(stmt).scalar_one_or_none()
    diff: dict[str, Any] = {}

    if record is None:
        record = M.CalendarEventRecord(
            user_id=user_id, external_id=event.id, title=event.title,
            description=event.description, location=event.location,
            starts_at=event.starts_at, ends_at=event.ends_at,
            attendees=list(event.attendees), organizer=event.organizer,
            status=event.status, entity_key=entity_key, is_demo=is_demo,
        )
        session.add(record)
        session.flush()
        return record, {"created": True}

    old_start = _aware(record.starts_at)
    if old_start and event.starts_at and old_start != event.starts_at:
        diff["starts_at"] = {"from": old_start.isoformat(), "to": event.starts_at.isoformat()}
    if (record.location or "") != (event.location or ""):
        diff["location"] = {"from": record.location, "to": event.location}
    if record.status != event.status:
        diff["status"] = {"from": record.status, "to": event.status}
    if (record.title or "") != (event.title or ""):
        diff["title"] = {"from": record.title, "to": event.title}

    record.title = event.title
    record.description = event.description
    record.location = event.location
    record.starts_at = event.starts_at
    record.ends_at = event.ends_at
    record.attendees = list(event.attendees)
    record.organizer = event.organizer
    record.status = event.status
    if entity_key:
        record.entity_key = entity_key
    session.flush()
    return record, diff


def list_calendar_events(session: Session, user_id: str, *, start: datetime | None = None,
                         end: datetime | None = None, limit: int = 200
                         ) -> list[M.CalendarEventRecord]:
    stmt = select(M.CalendarEventRecord).where(M.CalendarEventRecord.user_id == user_id)
    if start:
        stmt = stmt.where(M.CalendarEventRecord.starts_at >= start)
    if end:
        stmt = stmt.where(M.CalendarEventRecord.starts_at <= end)
    stmt = stmt.order_by(M.CalendarEventRecord.starts_at.asc()).limit(limit)
    return list(session.execute(stmt).scalars())


# --------------------------------------------------------------------------
# Entities — NOVA's memory
# --------------------------------------------------------------------------


def list_entities(session: Session, user_id: str, *, kind: str | None = None,
                  limit: int = 300) -> list[M.Entity]:
    stmt = select(M.Entity).where(M.Entity.user_id == user_id)
    if kind:
        stmt = stmt.where(M.Entity.kind == kind)
    stmt = stmt.order_by(M.Entity.last_seen.desc()).limit(limit)
    return list(session.execute(stmt).scalars())


def match_candidates(session: Session, user_id: str, kind: str | None = None
                     ) -> list[MatchCandidate]:
    return [
        MatchCandidate(entity_key=e.entity_key, name=e.name, vendor=e.vendor,
                       aliases=list(e.aliases or ()), kind=e.kind)
        for e in list_entities(session, user_id, kind=kind)
    ]


def get_entity(session: Session, user_id: str, entity_key: str) -> M.Entity | None:
    stmt = select(M.Entity).where(M.Entity.user_id == user_id,
                                  M.Entity.entity_key == entity_key)
    return session.execute(stmt).scalar_one_or_none()


def upsert_entity(session: Session, user_id: str, *, entity_key: str, kind: str, name: str,
                  vendor: str | None = None, amount: float | None = None,
                  currency: str = "USD", billing_period: str = "unknown",
                  occurs_at: datetime | None = None, attributes: dict[str, Any] | None = None,
                  source_ref: dict[str, Any] | None = None,
                  is_demo: bool = True) -> tuple[M.Entity, dict[str, Any]]:
    """Write what NOVA now knows, and report what is different from before.

    The returned diff is the raw material the Change Detector reasons over.
    """
    entity = get_entity(session, user_id, entity_key)
    attributes = attributes or {}
    diff: dict[str, Any] = {}

    if entity is None:
        entity = M.Entity(
            user_id=user_id, entity_key=entity_key, kind=kind, name=name, vendor=vendor,
            aliases=merge_aliases([], name, vendor), current_amount=amount, currency=currency,
            billing_period=billing_period, next_occurrence=occurs_at,
            state=dict(attributes), history=[], is_demo=is_demo,
        )
        entity.history = [_history_entry(amount, currency, occurs_at, attributes, source_ref)]
        session.add(entity)
        session.flush()
        return entity, {"created": True}

    prev_amount = entity.current_amount
    prev_occurs = _aware(entity.next_occurrence)

    if amount is not None and prev_amount is not None and abs(amount - prev_amount) > 0.009:
        diff["amount"] = {"from": prev_amount, "to": amount,
                          "currency": currency or entity.currency}
    elif amount is not None and prev_amount is None:
        diff["amount"] = {"from": None, "to": amount, "currency": currency}

    if occurs_at and prev_occurs and occurs_at != prev_occurs:
        diff["occurs_at"] = {"from": prev_occurs.isoformat(), "to": occurs_at.isoformat()}

    state = dict(entity.state or {})
    for key, value in attributes.items():
        old = state.get(key)
        if old is not None and str(old) != str(value):
            diff.setdefault("attributes", {})[key] = {"from": old, "to": value}
        state[key] = value

    entity.name = name or entity.name
    entity.vendor = vendor or entity.vendor
    entity.aliases = merge_aliases(entity.aliases or [], name, vendor)
    if amount is not None:
        entity.current_amount = amount
        entity.currency = currency or entity.currency
    if billing_period and billing_period != "unknown":
        entity.billing_period = billing_period
    if occurs_at:
        entity.next_occurrence = occurs_at
    entity.state = state
    entity.last_seen = _now()
    entity.active = True

    if diff:
        history = list(entity.history or [])
        history.append(_history_entry(amount, currency, occurs_at, attributes, source_ref))
        entity.history = history[-40:]

    session.flush()
    return entity, diff


def _history_entry(amount: float | None, currency: str, occurs_at: datetime | None,
                   attributes: dict[str, Any], source_ref: dict[str, Any] | None
                   ) -> dict[str, Any]:
    return {
        "at": _now().isoformat(),
        "amount": amount,
        "currency": currency,
        "occurs_at": occurs_at.isoformat() if occurs_at else None,
        "attributes": {k: str(v)[:120] for k, v in (attributes or {}).items()},
        "source": source_ref or {},
    }


def subscriptions(session: Session, user_id: str) -> list[M.Entity]:
    stmt = select(M.Entity).where(
        M.Entity.user_id == user_id,
        M.Entity.kind == "subscription",
    ).order_by(M.Entity.current_amount.desc().nullslast())
    return list(session.execute(stmt).scalars())


# --------------------------------------------------------------------------
# Changes, attention items, actions
# --------------------------------------------------------------------------


def save_change(session: Session, user_id: str, change: S.DetectedChange, *,
                entity_key: str, sources: list[dict[str, Any]], language: str,
                is_demo: bool) -> M.ImportantChange:
    record = M.ImportantChange(
        user_id=user_id,
        change_type=str(change.change_type),
        entity_key=entity_key,
        entity_name=change.entity_name[:300],
        headline=change.headline[:500],
        previous_value=(change.previous_value or None),
        new_value=(change.new_value or None),
        delta=(change.delta or None),
        delta_amount=change.delta_amount,
        annualized_impact=change.annualized_impact,
        significance=change.significance,
        evidence=list(change.evidence),
        sources=sources,
        occurs_at=change.occurs_at,
        language=language,
        is_demo=is_demo,
    )
    session.add(record)
    session.flush()
    return record


def recent_changes(session: Session, user_id: str, *, since: datetime | None = None,
                   limit: int = 50) -> list[M.ImportantChange]:
    stmt = select(M.ImportantChange).where(M.ImportantChange.user_id == user_id)
    if since:
        stmt = stmt.where(M.ImportantChange.detected_at >= since)
    stmt = stmt.order_by(M.ImportantChange.detected_at.desc()).limit(limit)
    return list(session.execute(stmt).scalars())


def save_attention_item(session: Session, user_id: str, decision: S.AttentionDecision, *,
                        category: str, change_id: str | None, signal_id: str | None,
                        sources: list[dict[str, Any]], language: str,
                        security_flag: dict[str, Any] | None,
                        agent_run_ids: list[str], is_demo: bool) -> M.AttentionItem:
    item = M.AttentionItem(
        user_id=user_id,
        change_id=change_id,
        signal_id=signal_id,
        status=(S.AttentionStatus.NEEDS_ATTENTION if decision.should_interrupt
                else S.AttentionStatus.HANDLED),
        priority=str(decision.priority),
        score=decision.score,
        category=category,
        title=decision.title[:300],
        what_happened=decision.what_happened,
        why_it_matters=decision.why_it_matters,
        recommendation=decision.recommendation,
        reasoning=decision.reasoning,
        language=language,
        sources=sources,
        security_flag=security_flag,
        agent_run_ids=agent_run_ids,
        time_sensitive_until=decision.time_sensitive_until,
        is_demo=is_demo,
    )
    session.add(item)
    session.flush()
    return item


def list_attention_items(session: Session, user_id: str, *, statuses: Sequence[str] | None = None,
                         limit: int = 100) -> list[M.AttentionItem]:
    stmt = select(M.AttentionItem).where(M.AttentionItem.user_id == user_id)
    if statuses:
        stmt = stmt.where(M.AttentionItem.status.in_(list(statuses)))
    stmt = stmt.order_by(M.AttentionItem.score.desc(), M.AttentionItem.created_at.desc())
    stmt = stmt.limit(limit)
    return list(session.execute(stmt).scalars())


def get_attention_item(session: Session, user_id: str, item_id: str) -> M.AttentionItem | None:
    stmt = select(M.AttentionItem).where(M.AttentionItem.user_id == user_id,
                                          M.AttentionItem.id == item_id)
    return session.execute(stmt).scalar_one_or_none()


def set_item_status(session: Session, user_id: str, item_id: str, status: str,
                    *, snoozed_until: datetime | None = None) -> M.AttentionItem | None:
    item = get_attention_item(session, user_id, item_id)
    if item is None:
        return None
    item.status = status
    item.snoozed_until = snoozed_until
    session.flush()
    return item


def add_action(session: Session, user_id: str, item_id: str | None, *, action_type: str,
               label: str, description: str, requires_confirmation: bool,
               is_irreversible: bool, is_externally_visible: bool,
               payload: dict[str, Any] | None = None) -> M.ProposedAction:
    action = M.ProposedAction(
        user_id=user_id, item_id=item_id, action_type=action_type, label=label[:200],
        description=description, requires_confirmation=requires_confirmation,
        is_irreversible=is_irreversible, is_externally_visible=is_externally_visible,
        payload=payload or {},
        status=(S.ActionStatus.AWAITING_CONFIRMATION if requires_confirmation
                else S.ActionStatus.PROPOSED),
    )
    session.add(action)
    session.flush()
    return action


def get_action(session: Session, user_id: str, action_id: str) -> M.ProposedAction | None:
    stmt = select(M.ProposedAction).where(M.ProposedAction.user_id == user_id,
                                           M.ProposedAction.id == action_id)
    return session.execute(stmt).scalar_one_or_none()


# --------------------------------------------------------------------------
# Timeline
# --------------------------------------------------------------------------


def upsert_timeline_event(session: Session, user_id: str, *, dedupe_key: str,
                          occurs_at: datetime, kind: str, title: str,
                          subtitle: str | None = None, detail: str | None = None,
                          entity_key: str | None = None, category: str = "other",
                          priority: str = "medium", is_all_day: bool = False,
                          sources: list[dict[str, Any]] | None = None,
                          related_ids: list[str] | None = None,
                          attention_item_id: str | None = None,
                          language: str = "en", is_demo: bool = True) -> M.TimelineEvent:
    stmt = select(M.TimelineEvent).where(M.TimelineEvent.user_id == user_id,
                                          M.TimelineEvent.dedupe_key == dedupe_key)
    event = session.execute(stmt).scalar_one_or_none()
    if event is None:
        event = M.TimelineEvent(user_id=user_id, dedupe_key=dedupe_key, occurs_at=occurs_at,
                                kind=kind, title=title[:300], subtitle=subtitle,
                                detail=detail, entity_key=entity_key, category=category,
                                priority=priority, is_all_day=is_all_day,
                                sources=sources or [], related_ids=related_ids or [],
                                attention_item_id=attention_item_id, language=language,
                                is_demo=is_demo)
        session.add(event)
    else:
        event.occurs_at = occurs_at
        event.title = title[:300]
        event.subtitle = subtitle
        event.detail = detail
        event.priority = priority
        event.language = language
        if sources:
            merged = {(s.get("kind"), s.get("id")): s for s in (event.sources or []) + sources}
            event.sources = list(merged.values())
        if related_ids:
            event.related_ids = sorted(set((event.related_ids or []) + related_ids))
        if attention_item_id:
            event.attention_item_id = attention_item_id
    session.flush()
    return event


def list_timeline(session: Session, user_id: str, *, start: datetime | None = None,
                  end: datetime | None = None, limit: int = 200) -> list[M.TimelineEvent]:
    stmt = select(M.TimelineEvent).where(M.TimelineEvent.user_id == user_id)
    if start:
        stmt = stmt.where(M.TimelineEvent.occurs_at >= start)
    if end:
        stmt = stmt.where(M.TimelineEvent.occurs_at <= end)
    stmt = stmt.order_by(M.TimelineEvent.occurs_at.asc()).limit(limit)
    return list(session.execute(stmt).scalars())


def link_timeline_events(session: Session, user_id: str, entity_key: str) -> list[M.TimelineEvent]:
    """Every timeline entry NOVA has connected to the same real-world thing."""
    stmt = select(M.TimelineEvent).where(M.TimelineEvent.user_id == user_id,
                                          M.TimelineEvent.entity_key == entity_key)
    return list(session.execute(stmt).scalars())


# --------------------------------------------------------------------------
# Agent runs, notifications, pulses
# --------------------------------------------------------------------------


def save_agent_run(session: Session, user_id: str, record: dict[str, Any],
                   *, decision_summary: str | None = None) -> M.AgentRun:
    run = M.AgentRun(
        user_id=user_id,
        agent=record.get("agent", "unknown"),
        model_id=record.get("model_id", ""),
        trace_id=record.get("trace_id", ""),
        duration_ms=int(record.get("duration_ms", 0)),
        input_tokens=int(record.get("input_tokens", 0)),
        output_tokens=int(record.get("output_tokens", 0)),
        cycles=int(record.get("cycles", 0)),
        tool_calls=record.get("tool_calls", []),
        stop_reason=record.get("stop_reason"),
        error=(str(record.get("error"))[:500] if record.get("error") else None),
        decision_summary=(decision_summary[:500] if decision_summary else None),
    )
    session.add(run)
    session.flush()
    return run


def list_agent_runs(session: Session, user_id: str, *, limit: int = 60,
                    ids: Iterable[str] | None = None) -> list[M.AgentRun]:
    stmt = select(M.AgentRun).where(M.AgentRun.user_id == user_id)
    if ids:
        id_list = [i for i in ids if i]
        if not id_list:
            return []
        stmt = stmt.where(M.AgentRun.id.in_(id_list))
    stmt = stmt.order_by(M.AgentRun.created_at.desc()).limit(limit)
    return list(session.execute(stmt).scalars())


def add_notification(session: Session, user_id: str, *, item_id: str | None, title: str,
                     body: str, language: str, priority: str,
                     held: bool = False) -> M.Notification:
    note = M.Notification(user_id=user_id, item_id=item_id, title=title[:300], body=body,
                          language=language, priority=priority, delivered=not held,
                          held_for_quiet_hours=held)
    session.add(note)
    session.flush()
    return note


def list_notifications(session: Session, user_id: str, *, unread_only: bool = False,
                       limit: int = 50) -> list[M.Notification]:
    stmt = select(M.Notification).where(M.Notification.user_id == user_id)
    if unread_only:
        stmt = stmt.where(M.Notification.read_at.is_(None))
    stmt = stmt.order_by(M.Notification.created_at.desc()).limit(limit)
    return list(session.execute(stmt).scalars())


def start_pulse(session: Session, user_id: str, trace_id: str) -> M.PulseRun:
    run = M.PulseRun(user_id=user_id, trace_id=trace_id)
    session.add(run)
    session.flush()
    return run


def finish_pulse(session: Session, pulse: M.PulseRun, stats: dict[str, Any]) -> M.PulseRun:
    pulse.finished_at = _now()
    started = _aware(pulse.started_at) or pulse.finished_at
    pulse.duration_ms = int((pulse.finished_at - started).total_seconds() * 1000)
    pulse.stats = stats
    return pulse


def last_pulse(session: Session, user_id: str) -> M.PulseRun | None:
    stmt = select(M.PulseRun).where(M.PulseRun.user_id == user_id)
    stmt = stmt.order_by(M.PulseRun.started_at.desc()).limit(1)
    return session.execute(stmt).scalar_one_or_none()


# --------------------------------------------------------------------------
# Plans and reminders
# --------------------------------------------------------------------------


def save_plan(session: Session, user_id: str, draft: Any, *, language: str,
              attention_item_id: str | None = None, is_demo: bool = True,
              status: str = "proposed") -> M.Plan:
    """Persist a PlanDraft from the planning engine, with all its steps."""
    existing = session.execute(
        select(M.Plan).where(M.Plan.user_id == user_id,
                             M.Plan.anchor_at == draft.anchor_at,
                             M.Plan.plan_type == draft.plan_type)
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    plan = M.Plan(
        user_id=user_id, plan_type=draft.plan_type, title=draft.title[:300],
        summary=draft.summary, status=status, anchor_at=draft.anchor_at,
        anchor_title=draft.anchor_title[:300], entity_key=draft.entity_key,
        attention_item_id=attention_item_id,
        assumptions=[a.to_dict() for a in draft.assumptions],
        language=language, is_demo=is_demo,
    )
    session.add(plan)
    session.flush()

    for position, step in enumerate(sorted(draft.steps, key=lambda s: s.occurs_at)):
        session.add(M.PlanStep(
            plan_id=plan.id, occurs_at=step.occurs_at, title=step.title[:300],
            detail=step.detail, step_kind=step.step_kind,
            duration_minutes=step.duration_minutes, is_estimate=step.is_estimate,
            estimate_basis=step.estimate_basis, creates_reminder=step.creates_reminder,
            position=position,
        ))
    session.flush()
    session.refresh(plan)
    return plan


def get_plan(session: Session, user_id: str, plan_id: str) -> M.Plan | None:
    stmt = select(M.Plan).where(M.Plan.user_id == user_id, M.Plan.id == plan_id)
    return session.execute(stmt).scalar_one_or_none()


def list_plans(session: Session, user_id: str, *, statuses: Sequence[str] | None = None,
               upcoming_only: bool = False, limit: int = 40) -> list[M.Plan]:
    stmt = select(M.Plan).where(M.Plan.user_id == user_id)
    if statuses:
        stmt = stmt.where(M.Plan.status.in_(list(statuses)))
    if upcoming_only:
        stmt = stmt.where(M.Plan.anchor_at >= _now() - timedelta(hours=6))
    stmt = stmt.order_by(M.Plan.anchor_at.asc()).limit(limit)
    return list(session.execute(stmt).scalars())


def set_plan_status(session: Session, user_id: str, plan_id: str, status: str) -> M.Plan | None:
    plan = get_plan(session, user_id, plan_id)
    if plan is None:
        return None
    plan.status = status
    if status == "accepted":
        plan.accepted_at = _now()
    session.flush()
    return plan


def save_reminder(session: Session, user_id: str, *, dedupe_key: str, kind: str, title: str,
                  body: str, fire_at: datetime, language: str, plan_id: str | None = None,
                  plan_step_id: str | None = None, entity_key: str | None = None,
                  status: str = "proposed", is_demo: bool = True) -> M.Reminder:
    stmt = select(M.Reminder).where(M.Reminder.user_id == user_id,
                                     M.Reminder.dedupe_key == dedupe_key)
    reminder = session.execute(stmt).scalar_one_or_none()
    if reminder is None:
        reminder = M.Reminder(user_id=user_id, dedupe_key=dedupe_key, kind=kind,
                              title=title[:300], body=body, fire_at=fire_at,
                              language=language, plan_id=plan_id, plan_step_id=plan_step_id,
                              entity_key=entity_key, status=status, is_demo=is_demo)
        session.add(reminder)
    else:
        reminder.title = title[:300]
        reminder.body = body
        reminder.fire_at = fire_at
        reminder.language = language
        if plan_id:
            reminder.plan_id = plan_id
    session.flush()
    return reminder


def list_reminders(session: Session, user_id: str, *, statuses: Sequence[str] | None = None,
                   upcoming_only: bool = True, limit: int = 60) -> list[M.Reminder]:
    stmt = select(M.Reminder).where(M.Reminder.user_id == user_id)
    if statuses:
        stmt = stmt.where(M.Reminder.status.in_(list(statuses)))
    if upcoming_only:
        stmt = stmt.where(M.Reminder.fire_at >= _now() - timedelta(hours=12))
    stmt = stmt.order_by(M.Reminder.fire_at.asc()).limit(limit)
    return list(session.execute(stmt).scalars())


def get_reminder(session: Session, user_id: str, reminder_id: str) -> M.Reminder | None:
    stmt = select(M.Reminder).where(M.Reminder.user_id == user_id,
                                     M.Reminder.id == reminder_id)
    return session.execute(stmt).scalar_one_or_none()


def set_reminder_status(session: Session, user_id: str, reminder_id: str,
                        status: str) -> M.Reminder | None:
    reminder = get_reminder(session, user_id, reminder_id)
    if reminder is None:
        return None
    reminder.status = status
    if status == "fired":
        reminder.fired_at = _now()
    session.flush()
    return reminder


def plan_reminders(session: Session, user_id: str, plan_id: str) -> list[M.Reminder]:
    stmt = select(M.Reminder).where(M.Reminder.user_id == user_id,
                                     M.Reminder.plan_id == plan_id)
    return list(session.execute(stmt).scalars().all())


# --------------------------------------------------------------------------
# Audit — what NOVA actually did, and under whose authority
# --------------------------------------------------------------------------


def record_audit(session: Session, user_id: str, *, action_type: str, actor: str = "nova",
                 outcome: str = "ok", authority: str = "safe_automatic",
                 subject: str | None = None, detail: dict[str, Any] | None = None,
                 trace_id: str | None = None) -> M.AuditEvent:
    event = M.AuditEvent(user_id=user_id, action_type=action_type, actor=actor,
                         outcome=outcome, authority=authority,
                         subject=(subject[:300] if subject else None),
                         detail=detail or {}, trace_id=trace_id)
    session.add(event)
    session.flush()
    return event


def list_audit(session: Session, user_id: str, *, limit: int = 100) -> list[M.AuditEvent]:
    stmt = select(M.AuditEvent).where(M.AuditEvent.user_id == user_id)
    stmt = stmt.order_by(M.AuditEvent.created_at.desc()).limit(limit)
    return list(session.execute(stmt).scalars())


# --------------------------------------------------------------------------
# OAuth handshakes — single-use by construction
# --------------------------------------------------------------------------


def create_oauth_state(session: Session, user_id: str, *, nonce: str, provider: str,
                       redirect_uri: str, ttl_seconds: int) -> M.OAuthState:
    """Record an in-flight handshake, and sweep any that have gone stale."""
    session.execute(
        delete(M.OAuthState).where(M.OAuthState.expires_at < _now() - timedelta(hours=1)))
    state = M.OAuthState(
        nonce=nonce, user_id=user_id, provider=provider, redirect_uri=redirect_uri,
        expires_at=_now() + timedelta(seconds=ttl_seconds))
    session.add(state)
    session.flush()
    return state


def consume_oauth_state(session: Session, nonce: str, provider: str) -> M.OAuthState | None:
    """Claim a handshake exactly once.

    The update is conditional on `consumed_at IS NULL`, so two concurrent
    callbacks with the same state cannot both succeed — the second sees zero
    rows affected and is rejected. Returns None when the nonce is unknown,
    already used, or expired.
    """
    now = _now()
    claimed = session.execute(
        update(M.OAuthState)
        .where(
            M.OAuthState.nonce == nonce,
            M.OAuthState.provider == provider,
            M.OAuthState.consumed_at.is_(None),
            M.OAuthState.expires_at >= now,
        )
        .values(consumed_at=now)
    ).rowcount

    if not claimed:
        return None
    return session.get(M.OAuthState, nonce)


def pending_oauth_state(session: Session, nonce: str) -> M.OAuthState | None:
    """Read a handshake without claiming it. Used only by tests and diagnostics."""
    return session.get(M.OAuthState, nonce)


# --------------------------------------------------------------------------
# Integrations
# --------------------------------------------------------------------------


def get_integration(session: Session, user_id: str, provider: str) -> M.Integration | None:
    stmt = select(M.Integration).where(M.Integration.user_id == user_id,
                                        M.Integration.provider == provider)
    return session.execute(stmt).scalar_one_or_none()


def upsert_integration(session: Session, user_id: str, provider: str, **fields: Any
                       ) -> M.Integration:
    integration = get_integration(session, user_id, provider)
    if integration is None:
        integration = M.Integration(user_id=user_id, provider=provider)
        session.add(integration)
    for key, value in fields.items():
        if hasattr(integration, key):
            setattr(integration, key, value)
    session.flush()
    return integration


def delete_integration(session: Session, user_id: str, provider: str) -> bool:
    integration = get_integration(session, user_id, provider)
    if integration is None:
        return False
    session.delete(integration)
    session.flush()
    return True


# --------------------------------------------------------------------------
# Data lifecycle
# --------------------------------------------------------------------------


_USER_SCOPED = (M.Notification, M.ProposedAction, M.Reminder, M.Plan, M.AttentionItem,
                M.ImportantChange, M.TimelineEvent, M.AgentRun, M.AuditEvent,
                M.PulseRun, M.EmailSignal, M.CalendarEventRecord, M.Entity)


def purge_user_data(session: Session, user_id: str, *, keep_preferences: bool = True,
                    demo_only: bool | None = None) -> dict[str, int]:
    """Erase what NOVA holds. Used by demo reset and by the privacy control."""
    counts: dict[str, int] = {}
    for model in _USER_SCOPED:
        stmt = delete(model).where(model.user_id == user_id)
        if demo_only is not None and hasattr(model, "is_demo"):
            stmt = stmt.where(model.is_demo.is_(demo_only))
        counts[model.__tablename__] = int(session.execute(stmt).rowcount or 0)
    if not keep_preferences:
        session.execute(delete(M.Integration).where(M.Integration.user_id == user_id))
        session.execute(delete(M.UserPreference).where(M.UserPreference.user_id == user_id))
    session.flush()
    return counts


def enforce_retention(session: Session, user_id: str) -> int:
    """Drop records older than the user's retention window."""
    pref = get_preferences(session, user_id)
    cutoff = _now() - timedelta(days=max(7, pref.retention_days))
    removed = 0
    for model, column in ((M.EmailSignal, M.EmailSignal.created_at),
                          (M.AgentRun, M.AgentRun.created_at),
                          (M.Notification, M.Notification.created_at)):
        stmt = delete(model).where(model.user_id == user_id, column < cutoff)
        removed += int(session.execute(stmt).rowcount or 0)
    session.flush()
    return removed


def export_user_data(session: Session, user_id: str) -> dict[str, Any]:
    """Everything NOVA holds about a user, as portable JSON."""
    def rows(model: Any) -> list[dict[str, Any]]:
        stmt = select(model).where(model.user_id == user_id)
        out = []
        for obj in session.execute(stmt).scalars():
            row = {}
            for col in obj.__table__.columns:
                if col.name in ("token_blob",):  # never export credentials
                    continue
                value = getattr(obj, col.name)
                row[col.name] = value.isoformat() if isinstance(value, datetime) else value
            out.append(row)
        return out

    pref = get_preferences(session, user_id)
    return {
        "exported_at": _now().isoformat(),
        "preferences": {c.name: getattr(pref, c.name) for c in pref.__table__.columns
                        if not isinstance(getattr(pref, c.name), datetime)},
        "entities": rows(M.Entity),
        "email_signals": rows(M.EmailSignal),
        "calendar_events": rows(M.CalendarEventRecord),
        "important_changes": rows(M.ImportantChange),
        "attention_items": rows(M.AttentionItem),
        "timeline_events": rows(M.TimelineEvent),
        "notifications": rows(M.Notification),
        "agent_runs": rows(M.AgentRun),
    }
