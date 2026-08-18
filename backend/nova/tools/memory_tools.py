"""Strands tools that give NOVA's agents access to its own memory.

These are the tools the model actually calls during reasoning. Two deliberate
design choices:

* No tool takes a `user_id`. The bound `ToolContext` supplies it, so a model —
  or text inside an email — can never redirect a tool at another user's data.
* Arithmetic lives in a tool, not in the prompt. "$49 → $59 is +$120/year" is a
  calculation, and calculations belong in code where they are always right.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from strands import tool

from nova.core.logging import get_logger
from nova.matching.entity import canonical_vendor, match_entity
from nova.store import repo
from nova.tools.context import current_context

logger = get_logger("nova.tools")

_MAX_ROWS = 40


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _dump(payload: Any) -> str:
    """Tools return JSON text: compact, unambiguous, and easy for a model to read."""
    return json.dumps(payload, ensure_ascii=False, default=str)


# --------------------------------------------------------------------------
# Recall — what NOVA already knows
# --------------------------------------------------------------------------


@tool
def recall_entity(kind: str, name: str, vendor: str = "") -> str:
    """Look up what NOVA already remembers about a real-world thing.

    Use this before concluding that something is new or that something changed.
    It performs entity resolution, so 'Creative Cloud' will find a remembered
    'Adobe' subscription.

    Args:
        kind: One of subscription, invoice, meeting, appointment, deadline,
              flight, hotel, package, payment, account.
        name: The name as it appears in the message, e.g. "Adobe Creative Cloud".
        vendor: Company or sender domain, if known. Improves matching accuracy.

    Returns:
        JSON with the matched entity, its current known values and its history,
        or a note that nothing is remembered yet.
    """
    ctx = current_context()
    candidates = repo.match_candidates(ctx.session, ctx.user_id, kind=kind or None)
    result = match_entity(kind, name, vendor or None, None, candidates)

    if not result.matched:
        return _dump({
            "found": False,
            "reason": result.reason,
            "best_score": result.score,
            "known_entities_of_this_kind": len(candidates),
        })

    entity = repo.get_entity(ctx.session, ctx.user_id, result.entity_key)
    if entity is None:  # pragma: no cover - defensive
        return _dump({"found": False, "reason": "entity disappeared"})

    return _dump({
        "found": True,
        "match_confidence": result.score,
        "match_reason": result.reason,
        "entity_key": entity.entity_key,
        "name": entity.name,
        "vendor": entity.vendor,
        "kind": entity.kind,
        "current_amount": entity.current_amount,
        "currency": entity.currency,
        "billing_period": entity.billing_period,
        "next_occurrence": _iso(entity.next_occurrence),
        "known_attributes": entity.state or {},
        "first_seen": _iso(entity.first_seen),
        "last_seen": _iso(entity.last_seen),
        "history": (entity.history or [])[-8:],
    })


@tool
def list_subscriptions() -> str:
    """List every recurring subscription NOVA is currently tracking, with prices.

    Use this to answer questions about spending, or to check whether a new
    charge duplicates something the user already pays for.

    Returns:
        JSON list of subscriptions with amounts, billing periods and next renewal
        dates, plus monthly totals **per currency**.
    """
    ctx = current_context()
    rows = repo.subscriptions(ctx.session, ctx.user_id)
    # Totals are kept per currency. Adding 320,000 UZS to $59 would produce a
    # confidently wrong number, which is worse than producing none.
    monthly_by_currency: dict[str, float] = {}
    items = []
    for e in rows:
        amount = e.current_amount or 0.0
        per_month = amount if e.billing_period == "monthly" else (
            amount / 12 if e.billing_period == "yearly" else 0.0)
        currency = (e.currency or "USD").upper()
        monthly_by_currency[currency] = round(
            monthly_by_currency.get(currency, 0.0) + per_month, 2)
        items.append({
            "entity_key": e.entity_key,
            "name": e.name,
            "vendor": e.vendor,
            "amount": e.current_amount,
            "currency": e.currency,
            "billing_period": e.billing_period,
            "next_renewal": _iso(e.next_occurrence),
            "active": e.active,
            "price_changes": len([h for h in (e.history or []) if h.get("amount")]) - 1,
        })
    return _dump({
        "count": len(items),
        "monthly_total_by_currency": monthly_by_currency,
        "note": "Totals are per currency and are never added together.",
        "subscriptions": items[:_MAX_ROWS],
    })


@tool
def find_calendar_events(days_back: int = 1, days_ahead: int = 14, query: str = "") -> str:
    """Look at the user's calendar around today.

    Use this to connect a message to something already scheduled, or to check
    whether a proposed time is free.

    Args:
        days_back: How many days into the past to include.
        days_ahead: How many days into the future to include.
        query: Optional text filter matched against event titles and locations.

    Returns:
        JSON list of calendar events with start times, locations and attendees.
    """
    ctx = current_context()
    start = _now() - timedelta(days=max(0, days_back))
    end = _now() + timedelta(days=max(1, days_ahead))
    events = repo.list_calendar_events(ctx.session, ctx.user_id, start=start, end=end)
    needle = (query or "").strip().lower()
    out = []
    for e in events:
        if needle and needle not in f"{e.title} {e.location or ''}".lower():
            continue
        out.append({
            "id": e.external_id,
            "title": e.title,
            "starts_at": _iso(e.starts_at),
            "ends_at": _iso(e.ends_at),
            "location": e.location,
            "status": e.status,
            "attendees": (e.attendees or [])[:6],
            "entity_key": e.entity_key,
        })
    return _dump({"count": len(out), "window_days": days_back + days_ahead,
                  "events": out[:_MAX_ROWS]})


@tool
def find_recent_changes(days: int = 7) -> str:
    """List the meaningful changes NOVA has already detected recently.

    Use this to answer "what changed?" questions and to avoid reporting the
    same change twice.

    Args:
        days: How far back to look.

    Returns:
        JSON list of detected changes with before/after values and impact.
    """
    ctx = current_context()
    since = _now() - timedelta(days=max(1, days))
    changes = repo.recent_changes(ctx.session, ctx.user_id, since=since)
    return _dump({
        "count": len(changes),
        "window_days": days,
        "changes": [{
            "id": c.id,
            "type": c.change_type,
            "entity": c.entity_name,
            "entity_key": c.entity_key,
            "headline": c.headline,
            "previous": c.previous_value,
            "new": c.new_value,
            "delta": c.delta,
            "annual_impact": c.annualized_impact,
            "significance": c.significance,
            "detected_at": _iso(c.detected_at),
            "occurs_at": _iso(c.occurs_at),
        } for c in changes[:_MAX_ROWS]],
    })


@tool
def find_upcoming(days_ahead: int = 14) -> str:
    """Show NOVA's timeline — everything it expects to happen soon.

    This is NOVA's own interpreted view: renewals, deadlines, appointments,
    travel and planned steps, not a raw calendar dump.

    Args:
        days_ahead: How far into the future to look.

    Returns:
        JSON list of timeline entries ordered by time.
    """
    ctx = current_context()
    events = repo.list_timeline(ctx.session, ctx.user_id, start=_now() - timedelta(hours=12),
                                end=_now() + timedelta(days=max(1, days_ahead)))
    return _dump({
        "count": len(events),
        "now": _iso(_now()),
        "events": [{
            "id": e.id,
            "occurs_at": _iso(e.occurs_at),
            "kind": e.kind,
            "title": e.title,
            "subtitle": e.subtitle,
            "category": e.category,
            "priority": e.priority,
            "entity_key": e.entity_key,
        } for e in events[:_MAX_ROWS]],
    })


@tool
def search_understood_messages(query: str = "", days: int = 30, category: str = "") -> str:
    """Search what NOVA understood from messages it has already read.

    NOVA stores its understanding, not raw mail, so this returns titles,
    summaries and extracted facts rather than message bodies.

    Args:
        query: Text to match against titles, summaries and senders.
        days: How far back to search.
        category: Optional category filter, e.g. subscription, travel, deadline.

    Returns:
        JSON list of understood messages with what NOVA extracted from each.
    """
    ctx = current_context()
    since = _now() - timedelta(days=max(1, days))
    signals = repo.list_signals(ctx.session, ctx.user_id, since=since, limit=200)
    needle = (query or "").strip().lower()
    cat = (category or "").strip().lower()
    out = []
    for s in signals:
        if cat and s.category != cat:
            continue
        haystack = f"{s.title} {s.summary} {s.subject} {s.sender}".lower()
        if needle and needle not in haystack:
            continue
        out.append({
            "id": s.id,
            "title": s.title,
            "summary": s.summary,
            "sender": s.sender,
            "category": s.category,
            "disposition": s.disposition,
            "received_at": _iso(s.received_at),
            "importance": s.importance,
            "entities": s.entities or [],
            "flagged_unsafe": s.injection_risk >= 30,
        })
    return _dump({"count": len(out), "messages": out[:_MAX_ROWS]})


@tool
def get_attention_summary() -> str:
    """Summarise what currently needs the user versus what NOVA handled alone.

    Use this to answer "what needs my attention?" or "what did you handle?".

    Returns:
        JSON with the open attention items and counts of quietly handled ones.
    """
    ctx = current_context()
    open_items = repo.list_attention_items(ctx.session, ctx.user_id,
                                            statuses=["needs_attention"])
    handled = repo.list_attention_items(ctx.session, ctx.user_id, statuses=["handled"])
    return _dump({
        "needs_attention_count": len(open_items),
        "handled_quietly_count": len(handled),
        "needs_attention": [{
            "id": i.id,
            "title": i.title,
            "what_happened": i.what_happened,
            "why_it_matters": i.why_it_matters,
            "recommendation": i.recommendation,
            "priority": i.priority,
            "score": i.score,
            "category": i.category,
            "created_at": _iso(i.created_at),
        } for i in open_items[:20]],
        "handled_titles": [i.title for i in handled[:15]],
    })


# --------------------------------------------------------------------------
# Calculation — deterministic, so the numbers are always right
# --------------------------------------------------------------------------


@tool
def calculate_price_impact(old_amount: float, new_amount: float,
                           billing_period: str = "monthly", currency: str = "USD") -> str:
    """Compute the exact financial impact of a price change.

    Always use this instead of doing the arithmetic yourself, so the figures NOVA
    shows the user are exact.

    Args:
        old_amount: The previous amount.
        new_amount: The new amount.
        billing_period: monthly, yearly, weekly or one_time.
        currency: ISO currency code.

    Returns:
        JSON with the difference, percentage change, and annualised impact.
    """
    delta = round(new_amount - old_amount, 2)
    multiplier = {"monthly": 12, "yearly": 1, "weekly": 52}.get(billing_period, 0)
    annual = round(delta * multiplier, 2) if multiplier else 0.0
    pct = round((delta / old_amount) * 100, 1) if old_amount else None
    return _dump({
        "old_amount": round(old_amount, 2),
        "new_amount": round(new_amount, 2),
        "currency": currency.upper(),
        "delta": delta,
        "direction": "increase" if delta > 0 else ("decrease" if delta < 0 else "unchanged"),
        "percent_change": pct,
        "billing_period": billing_period,
        "annualized_impact": annual,
        "explanation": (
            f"{abs(delta)} {currency.upper()} per {billing_period.rstrip('ly')} "
            f"× {multiplier} = {abs(annual)} {currency.upper()} per year"
            if multiplier else "one-off amount, no annual projection"
        ),
    })


@tool
def check_time_conflict(starts_at: str, duration_minutes: int = 60) -> str:
    """Check whether a proposed time collides with something already scheduled.

    Use this before proposing to move or add anything to the calendar.

    Args:
        starts_at: Proposed start in ISO 8601, e.g. "2026-08-20T16:00:00+00:00".
        duration_minutes: Expected length of the new commitment.

    Returns:
        JSON listing any overlapping events, and whether the slot is free.
    """
    ctx = current_context()
    try:
        start = datetime.fromisoformat(starts_at.replace("Z", "+00:00"))
    except ValueError:
        return _dump({"error": "invalid_datetime", "expected": "ISO 8601"})
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    end = start + timedelta(minutes=max(5, duration_minutes))

    events = repo.list_calendar_events(
        ctx.session, ctx.user_id,
        start=start - timedelta(days=1), end=end + timedelta(days=1))

    overlaps = []
    for e in events:
        if e.status == "cancelled":
            continue
        e_start = e.starts_at if e.starts_at.tzinfo else e.starts_at.replace(tzinfo=timezone.utc)
        e_end = e.ends_at or (e_start + timedelta(hours=1))
        if e_end.tzinfo is None:
            e_end = e_end.replace(tzinfo=timezone.utc)
        if e_start < end and start < e_end:
            overlaps.append({
                "id": e.external_id,
                "title": e.title,
                "starts_at": _iso(e_start),
                "ends_at": _iso(e_end),
                "location": e.location,
            })

    return _dump({
        "proposed_start": _iso(start),
        "proposed_end": _iso(end),
        "is_free": not overlaps,
        "conflict_count": len(overlaps),
        "conflicts": overlaps,
    })


@tool
def resolve_identity(kind: str, name: str, vendor: str = "", reference: str = "") -> str:
    """Work out the stable identity NOVA should file something under.

    Use this when you need to know whether two mentions refer to the same thing.

    Args:
        kind: subscription, invoice, meeting, appointment, deadline, flight, hotel.
        name: Name as written in the message.
        vendor: Company name or sender address.
        reference: Booking code, invoice number or flight number, if present.

    Returns:
        JSON with the resolved identity key and canonical vendor.
    """
    from nova.matching.entity import entity_key as _key

    key = _key(kind, name, vendor or None, reference or None)
    return _dump({
        "entity_key": key,
        "canonical_vendor": canonical_vendor(vendor or None, name),
        "kind": kind,
    })


#: Read-only recall tools. Safe for any agent to use.
RECALL_TOOLS = [
    recall_entity,
    list_subscriptions,
    find_calendar_events,
    find_recent_changes,
    find_upcoming,
    search_understood_messages,
    get_attention_summary,
    calculate_price_impact,
    check_time_conflict,
    resolve_identity,
]

#: The smaller set the change detector needs — keeps its prompt focused.
COMPARISON_TOOLS = [
    recall_entity,
    calculate_price_impact,
    check_time_conflict,
    find_calendar_events,
]
