"""NOVA's planning engine.

A calendar records that a flight leaves at 08:30. It does not tell you when to
get up. Working that out means chaining several facts together — how early to be
at the airport, how long the journey takes, how long you need to get ready — and
that chain is what people actually do in their heads every time.

This module does the chaining. Deliberately deterministic:

* Time arithmetic must be exactly right, every time, in every timezone.
* Every number that is an assumption rather than a fact is labelled as one and
  carried through to the UI, so NOVA never quietly invents real-world data.

The model's job is to read the message and pull out the facts. This module's job
is to reason over them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from nova.core.i18n import t
from nova.core.timeutil import day_label as _day
from nova.core.timeutil import hm as _local_hm

StepKind = Literal["wake", "prepare", "leave", "arrive", "buffer", "event", "reminder", "deadline"]


# --------------------------------------------------------------------------
# Assumptions
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class PlanningDefaults:
    """Every assumption NOVA makes, in one place, all overridable.

    These are estimates, not facts. Each one that gets used ends up visible in
    the plan as an explicit assumption line.
    """

    # How early to be at the airport, by journey type.
    airport_lead_international_min: int = 180
    airport_lead_domestic_min: int = 120
    # Journey to a destination when NOVA has no real travel data.
    default_travel_min: int = 45
    airport_travel_min: int = 45
    clinic_travel_min: int = 25
    meeting_travel_min: int = 20
    # Getting ready before leaving the house.
    morning_prep_min: int = 40
    daytime_prep_min: int = 15
    # Reminder lead times.
    deadline_reminder_days: int = 2
    renewal_reminder_days: int = 3
    meeting_reminder_min: int = 15
    # A wake-up earlier than this is flagged as unusually early.
    unreasonably_early_hour: int = 4


DEFAULTS = PlanningDefaults()


@dataclass
class Assumption:
    """One estimated value, surfaced to the user rather than buried."""

    key: str
    label: str
    minutes: int | None = None
    source: Literal["estimate", "from_message", "user_setting"] = "estimate"

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "label": self.label, "minutes": self.minutes,
                "source": self.source, "is_estimate": self.source == "estimate"}


@dataclass
class PlanStepDraft:
    occurs_at: datetime
    title: str
    detail: str | None = None
    step_kind: StepKind = "step"  # type: ignore[assignment]
    duration_minutes: int | None = None
    is_estimate: bool = False
    estimate_basis: str | None = None
    creates_reminder: bool = False


@dataclass
class PlanDraft:
    plan_type: str
    title: str
    summary: str
    anchor_at: datetime
    anchor_title: str
    steps: list[PlanStepDraft] = field(default_factory=list)
    assumptions: list[Assumption] = field(default_factory=list)
    entity_key: str | None = None

    @property
    def starts_at(self) -> datetime:
        return min((s.occurs_at for s in self.steps), default=self.anchor_at)

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_type": self.plan_type,
            "title": self.title,
            "summary": self.summary,
            "anchor_at": self.anchor_at.isoformat(),
            "anchor_title": self.anchor_title,
            "entity_key": self.entity_key,
            "assumptions": [a.to_dict() for a in self.assumptions],
            "steps": [{
                "occurs_at": s.occurs_at.isoformat(),
                "title": s.title,
                "detail": s.detail,
                "step_kind": s.step_kind,
                "duration_minutes": s.duration_minutes,
                "is_estimate": s.is_estimate,
                "estimate_basis": s.estimate_basis,
                "creates_reminder": s.creates_reminder,
            } for s in sorted(self.steps, key=lambda x: x.occurs_at)],
        }


def _at_local_hour(dt: datetime, hour: int, tz: str | None) -> datetime:
    """Move to a sensible hour in the user's day, not in UTC."""
    from nova.core.timeutil import at_local

    return at_local(dt, hour, 0, tz)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _hm(dt: datetime, tz: str | None = None) -> str:
    """Wall-clock time as the user reads it — never raw UTC."""
    return _local_hm(dt, tz)


# --------------------------------------------------------------------------
# Travel plan — the flight case
# --------------------------------------------------------------------------


def plan_travel(
    *,
    departure_at: datetime,
    title: str,
    lang: str = "en",
    tz: str | None = None,
    is_international: bool = True,
    location: str | None = None,
    reference: str | None = None,
    travel_minutes: int | None = None,
    stated_arrival_minutes: int | None = None,
    entity_key: str | None = None,
    defaults: PlanningDefaults = DEFAULTS,
) -> PlanDraft:
    """Work backwards from a departure time to when the user must wake up."""
    departure_at = _aware(departure_at)
    assumptions: list[Assumption] = []

    if stated_arrival_minutes is not None:
        lead = stated_arrival_minutes
        assumptions.append(Assumption("airport_lead", t("plan.assume.leadFromMessage", lang,
                                                        minutes=lead), lead, "from_message"))
    else:
        lead = (defaults.airport_lead_international_min if is_international
                else defaults.airport_lead_domestic_min)
        key = "plan.assume.leadInternational" if is_international else "plan.assume.leadDomestic"
        assumptions.append(Assumption("airport_lead", t(key, lang, minutes=lead), lead, "estimate"))

    if travel_minutes is not None:
        journey = travel_minutes
        assumptions.append(Assumption("travel", t("plan.assume.travelKnown", lang,
                                                  minutes=journey), journey, "from_message"))
    else:
        journey = defaults.airport_travel_min
        assumptions.append(Assumption("travel", t("plan.assume.travelEstimate", lang,
                                                  minutes=journey), journey, "estimate"))

    prep = defaults.morning_prep_min
    assumptions.append(Assumption("prep", t("plan.assume.prep", lang, minutes=prep),
                                  prep, "estimate"))

    arrive_at = departure_at - timedelta(minutes=lead)
    leave_at = arrive_at - timedelta(minutes=journey)
    wake_at = leave_at - timedelta(minutes=prep)

    steps = [
        PlanStepDraft(wake_at, t("plan.step.wakeUp", lang), t("plan.step.wakeUpDetail", lang,
                      time=_hm(leave_at, tz)), "wake", creates_reminder=True,
                      is_estimate=True, estimate_basis=t("plan.basis.wake", lang, minutes=prep)),
        PlanStepDraft(leave_at, t("plan.step.leaveHome", lang),
                      t("plan.step.leaveHomeDetail", lang, minutes=journey, place=location
                        or t("plan.place.airport", lang)),
                      "leave", duration_minutes=journey, creates_reminder=True,
                      is_estimate=travel_minutes is None,
                      estimate_basis=t("plan.basis.travel", lang, minutes=journey)),
        PlanStepDraft(arrive_at, t("plan.step.arriveAirport", lang),
                      t("plan.step.arriveAirportDetail", lang, minutes=lead),
                      "arrive", is_estimate=stated_arrival_minutes is None,
                      estimate_basis=t("plan.basis.lead", lang, minutes=lead)),
        PlanStepDraft(departure_at, title,
                      reference or (location or None), "event"),
    ]

    summary = t("plan.summary.travel", lang, wake=_hm(wake_at, tz), leave=_hm(leave_at, tz),
                depart=_hm(departure_at, tz))
    return PlanDraft(plan_type="travel", title=t("plan.title.travel", lang, event=title),
                     summary=summary, anchor_at=departure_at, anchor_title=title,
                     steps=steps, assumptions=assumptions, entity_key=entity_key)


# --------------------------------------------------------------------------
# Appointment plan — the dentist case
# --------------------------------------------------------------------------


def plan_appointment(
    *,
    starts_at: datetime,
    title: str,
    lang: str = "en",
    tz: str | None = None,
    location: str | None = None,
    stated_arrival_minutes: int | None = None,
    travel_minutes: int | None = None,
    entity_key: str | None = None,
    defaults: PlanningDefaults = DEFAULTS,
) -> PlanDraft:
    """Plan the run-up to an appointment, honouring 'arrive 20 minutes early'."""
    starts_at = _aware(starts_at)
    assumptions: list[Assumption] = []

    if stated_arrival_minutes is not None:
        early = stated_arrival_minutes
        assumptions.append(Assumption("arrive_early", t("plan.assume.arriveEarlyStated", lang,
                                                        minutes=early), early, "from_message"))
    else:
        early = 0

    journey = travel_minutes if travel_minutes is not None else defaults.clinic_travel_min
    assumptions.append(Assumption(
        "travel",
        t("plan.assume.travelKnown" if travel_minutes is not None else "plan.assume.travelEstimate",
          lang, minutes=journey),
        journey, "from_message" if travel_minutes is not None else "estimate"))

    arrive_at = starts_at - timedelta(minutes=early)
    leave_at = arrive_at - timedelta(minutes=journey)

    steps: list[PlanStepDraft] = [
        PlanStepDraft(leave_at, t("plan.step.leaveFor", lang, place=location or title),
                      t("plan.step.leaveHomeDetail", lang, minutes=journey,
                        place=location or title),
                      "leave", duration_minutes=journey, creates_reminder=True,
                      is_estimate=travel_minutes is None,
                      estimate_basis=t("plan.basis.travel", lang, minutes=journey)),
    ]
    if early:
        steps.append(PlanStepDraft(
            arrive_at, t("plan.step.arriveEarly", lang, minutes=early),
            t("plan.step.arriveEarlyDetail", lang), "arrive",
            is_estimate=False, estimate_basis=None))
    steps.append(PlanStepDraft(starts_at, title, location, "event"))

    summary = t("plan.summary.appointment", lang, leave=_hm(leave_at, tz), start=_hm(starts_at, tz))
    return PlanDraft(plan_type="appointment", title=t("plan.title.appointment", lang, event=title),
                     summary=summary, anchor_at=starts_at, anchor_title=title,
                     steps=steps, assumptions=assumptions, entity_key=entity_key)


# --------------------------------------------------------------------------
# Deadline plan
# --------------------------------------------------------------------------


def plan_deadline(
    *,
    due_at: datetime,
    title: str,
    lang: str = "en",
    tz: str | None = None,
    entity_key: str | None = None,
    defaults: PlanningDefaults = DEFAULTS,
) -> PlanDraft:
    """A deadline needs warning time, not a journey."""
    due_at = _aware(due_at)
    lead_days = defaults.deadline_reminder_days
    # Land the reminder in working hours rather than inheriting a 23:59 cutoff —
    # being told about a deadline at midnight helps nobody.
    remind_at = _at_local_hour(due_at - timedelta(days=lead_days), 9, tz)
    now = datetime.now(timezone.utc)
    if remind_at <= now:
        # Already inside the warning window — remind promptly instead of in the past.
        remind_at = now + timedelta(hours=1)

    assumptions = [Assumption("deadline_lead", t("plan.assume.deadlineLead", lang, days=lead_days),
                              lead_days * 24 * 60, "estimate")]
    steps = [
        PlanStepDraft(remind_at, t("plan.step.deadlineReminder", lang, event=title),
                      t("plan.step.deadlineReminderDetail", lang, days=lead_days),
                      "reminder", creates_reminder=True),
        PlanStepDraft(due_at, title, t("plan.step.deadlineDue", lang), "deadline"),
    ]
    return PlanDraft(plan_type="deadline", title=t("plan.title.deadline", lang, event=title),
                     summary=t("plan.summary.deadline", lang, date=_day(due_at, tz),
                               days=lead_days),
                     anchor_at=due_at, anchor_title=title, steps=steps,
                     assumptions=assumptions, entity_key=entity_key)


# --------------------------------------------------------------------------
# Conflict detection
# --------------------------------------------------------------------------


@dataclass
class ScheduledBlock:
    """Anything already occupying time: a calendar event or a planned step."""

    id: str
    title: str
    starts_at: datetime
    ends_at: datetime
    source: Literal["calendar", "plan"] = "calendar"
    movable_hint: bool | None = None

    @property
    def duration_minutes(self) -> int:
        return max(1, int((self.ends_at - self.starts_at).total_seconds() // 60))


@dataclass
class Conflict:
    incoming_title: str
    incoming_starts_at: datetime
    incoming_ends_at: datetime
    existing: ScheduledBlock
    overlap_minutes: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "incoming_title": self.incoming_title,
            "incoming_starts_at": self.incoming_starts_at.isoformat(),
            "incoming_ends_at": self.incoming_ends_at.isoformat(),
            "existing_id": self.existing.id,
            "existing_title": self.existing.title,
            "existing_starts_at": self.existing.starts_at.isoformat(),
            "existing_ends_at": self.existing.ends_at.isoformat(),
            "overlap_minutes": self.overlap_minutes,
        }


#: Things people generally reschedule freely, versus things involving other people.
_LIKELY_MOVABLE = {"gym", "workout", "training", "sport", "run", "yoga", "swim", "lunch",
                   "break", "study", "reading", "sportzal", "trening", "спорт", "зал",
                   "тренировка", "обед", "spor", "antrenman", "yemek"}


def is_likely_movable(title: str) -> bool:
    """A heuristic used only to *order* the choices offered, never to act."""
    lowered = title.lower()
    return any(word in lowered for word in _LIKELY_MOVABLE)


def find_conflicts(
    *,
    starts_at: datetime,
    duration_minutes: int,
    title: str,
    existing: list[ScheduledBlock],
    ignore_ids: set[str] | None = None,
) -> list[Conflict]:
    """Find every existing commitment that overlaps a proposed time."""
    starts_at = _aware(starts_at)
    ends_at = starts_at + timedelta(minutes=max(5, duration_minutes))
    ignore = ignore_ids or set()
    conflicts: list[Conflict] = []

    for block in existing:
        if block.id in ignore:
            continue
        b_start, b_end = _aware(block.starts_at), _aware(block.ends_at)
        if b_start < ends_at and starts_at < b_end:
            overlap = int((min(ends_at, b_end) - max(starts_at, b_start)).total_seconds() // 60)
            if overlap > 0:
                conflicts.append(Conflict(title, starts_at, ends_at, block, overlap))

    return sorted(conflicts, key=lambda c: c.overlap_minutes, reverse=True)


def suggest_free_slot(
    *,
    duration_minutes: int,
    earliest: datetime,
    latest: datetime,
    existing: list[ScheduledBlock],
    step_minutes: int = 30,
    day_start_hour: int = 8,
    day_end_hour: int = 21,
) -> datetime | None:
    """Find the first sensible gap that fits, so 'Move Gym' can offer a real time."""
    earliest, latest = _aware(earliest), _aware(latest)
    cursor = earliest.replace(second=0, microsecond=0)
    cursor += timedelta(minutes=(-cursor.minute) % step_minutes)

    while cursor + timedelta(minutes=duration_minutes) <= latest:
        if day_start_hour <= cursor.hour < day_end_hour:
            if not find_conflicts(starts_at=cursor, duration_minutes=duration_minutes,
                                  title="", existing=existing):
                return cursor
        cursor += timedelta(minutes=step_minutes)
    return None


# --------------------------------------------------------------------------
# Reminder derivation
# --------------------------------------------------------------------------


@dataclass
class ReminderDraft:
    dedupe_key: str
    kind: Literal["reminder", "alarm"]
    title: str
    body: str
    fire_at: datetime
    step_index: int | None = None


def reminders_for_plan(plan: PlanDraft, lang: str = "en") -> list[ReminderDraft]:
    """Turn the steps that need a nudge into reminder/alarm intents.

    The first step of a plan that starts before dawn becomes an *alarm* rather
    than a reminder — that distinction is what makes "wake you at 05:00?" real.
    """
    drafts: list[ReminderDraft] = []
    ordered = sorted(plan.steps, key=lambda s: s.occurs_at)
    for index, step in enumerate(ordered):
        if not step.creates_reminder:
            continue
        kind: Literal["reminder", "alarm"] = "alarm" if step.step_kind == "wake" else "reminder"
        drafts.append(ReminderDraft(
            dedupe_key=f"{plan.plan_type}:{plan.anchor_at.isoformat()}:{step.step_kind}:{index}",
            kind=kind,
            title=step.title,
            body=step.detail or plan.summary,
            fire_at=step.occurs_at,
            step_index=index,
        ))
    return drafts


def is_unusually_early(dt: datetime, defaults: PlanningDefaults = DEFAULTS) -> bool:
    """Used to add a gentle 'that's very early' note rather than to block a plan."""
    return _aware(dt).hour < defaults.unreasonably_early_hour
