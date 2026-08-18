"""Planning, conflicts and reminders — the arithmetic must be exactly right.

A plan that gets someone to the airport an hour late is worse than no plan, so
these numbers are pinned down precisely rather than approximately.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from nova.planning.engine import (
    DEFAULTS, ScheduledBlock, find_conflicts, is_likely_movable, is_unusually_early,
    plan_appointment, plan_deadline, plan_travel, reminders_for_plan, suggest_free_slot,
)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    base = datetime.now(timezone.utc) + timedelta(days=day)
    return base.replace(hour=hour, minute=minute, second=0, microsecond=0)


class TestTravelPlan:
    """The flight story: 08:30 departure becomes a wake-up time."""

    def test_works_backwards_from_departure(self) -> None:
        plan = plan_travel(
            departure_at=at(8, 8, 30), title="HY 273", lang="en",
            is_international=True, travel_minutes=45,
        )
        times = {s.step_kind: s.occurs_at for s in plan.steps}

        # 08:30 − 180 lead − 45 journey − 40 prep
        assert times["arrive"].strftime("%H:%M") == "05:30"
        assert times["leave"].strftime("%H:%M") == "04:45"
        assert times["wake"].strftime("%H:%M") == "04:05"
        assert times["event"].strftime("%H:%M") == "08:30"

    def test_domestic_flights_get_a_shorter_lead(self) -> None:
        international = plan_travel(departure_at=at(8, 10, 0), title="F", is_international=True)
        domestic = plan_travel(departure_at=at(8, 10, 0), title="F", is_international=False)
        assert min(s.occurs_at for s in domestic.steps) > min(
            s.occurs_at for s in international.steps)

    def test_a_stated_lead_time_beats_the_default(self) -> None:
        plan = plan_travel(departure_at=at(8, 10, 0), title="F",
                            stated_arrival_minutes=90, travel_minutes=30)
        arrive = next(s for s in plan.steps if s.step_kind == "arrive")
        assert arrive.occurs_at.strftime("%H:%M") == "08:30"
        assert not arrive.is_estimate

    def test_every_assumption_is_declared(self) -> None:
        """NOVA must never present a guess as a fact."""
        plan = plan_travel(departure_at=at(8, 8, 30), title="F")
        keys = {a.key for a in plan.assumptions}
        assert keys == {"airport_lead", "travel", "prep"}
        assert any(a.source == "estimate" for a in plan.assumptions)

    def test_a_known_journey_is_not_marked_as_an_estimate(self) -> None:
        plan = plan_travel(departure_at=at(8, 8, 30), title="F", travel_minutes=45)
        travel = next(a for a in plan.assumptions if a.key == "travel")
        assert travel.source == "from_message"

    def test_writes_in_the_users_language(self) -> None:
        uz = plan_travel(departure_at=at(8, 8, 30), title="HY 273", lang="uz")
        assert "uyg" in uz.summary.lower() or "chiq" in uz.summary.lower()
        assert "HY 273" in uz.anchor_title  # never translate a flight number


class TestAppointmentPlan:
    """The dentist story: 'arrive 20 minutes early' has to be honoured."""

    def test_honours_the_stated_arrival(self) -> None:
        plan = plan_appointment(
            starts_at=at(6, 15, 0), title="Dentist", location="Smile Clinic",
            stated_arrival_minutes=20, travel_minutes=25,
        )
        times = {s.step_kind: s.occurs_at for s in plan.steps}
        assert times["arrive"].strftime("%H:%M") == "14:40"
        assert times["leave"].strftime("%H:%M") == "14:15"
        assert times["event"].strftime("%H:%M") == "15:00"

    def test_no_arrival_step_when_none_was_asked_for(self) -> None:
        plan = plan_appointment(starts_at=at(6, 15, 0), title="Meeting", travel_minutes=20)
        assert not any(s.step_kind == "arrive" for s in plan.steps)


class TestDeadlinePlan:
    def test_reminds_ahead_of_the_due_date(self) -> None:
        plan = plan_deadline(due_at=at(10, 23, 59), title="Innovation Grant")
        reminder = next(s for s in plan.steps if s.step_kind == "reminder")
        due = next(s for s in plan.steps if s.step_kind == "deadline")
        assert (due.occurs_at - reminder.occurs_at).days == DEFAULTS.deadline_reminder_days

    def test_a_deadline_inside_the_window_still_reminds_in_the_future(self) -> None:
        """Never schedule a reminder in the past."""
        plan = plan_deadline(due_at=at(1, 12, 0), title="Tomorrow")
        reminder = next(s for s in plan.steps if s.step_kind == "reminder")
        assert reminder.occurs_at > datetime.now(timezone.utc)


class TestReminders:
    def test_the_wake_step_becomes_an_alarm(self) -> None:
        """The distinction that makes 'wake you at 05:00?' meaningful."""
        plan = plan_travel(departure_at=at(8, 8, 30), title="F", travel_minutes=45)
        drafts = reminders_for_plan(plan)
        kinds = {d.kind for d in drafts}
        assert "alarm" in kinds
        assert "reminder" in kinds
        assert next(d for d in drafts if d.kind == "alarm").title

    def test_only_marked_steps_produce_reminders(self) -> None:
        plan = plan_travel(departure_at=at(8, 8, 30), title="F")
        assert len(reminders_for_plan(plan)) == sum(
            1 for s in plan.steps if s.creates_reminder)

    def test_dedupe_keys_are_stable(self) -> None:
        args = dict(departure_at=at(8, 8, 30), title="F", travel_minutes=45)
        first = reminders_for_plan(plan_travel(**args))
        second = reminders_for_plan(plan_travel(**args))
        assert [d.dedupe_key for d in first] == [d.dedupe_key for d in second]

    def test_flags_an_unreasonably_early_start(self) -> None:
        assert is_unusually_early(at(1, 3, 30))
        assert not is_unusually_early(at(1, 7, 0))


class TestConflicts:
    """The meeting story: 16:00 is already the gym."""

    def test_detects_an_exact_overlap(self) -> None:
        gym = ScheduledBlock("gym", "Gym", at(4, 16, 0), at(4, 17, 0))
        conflicts = find_conflicts(starts_at=at(4, 16, 0), duration_minutes=60,
                                    title="Project sync", existing=[gym])
        assert len(conflicts) == 1
        assert conflicts[0].existing.title == "Gym"
        assert conflicts[0].overlap_minutes == 60

    def test_detects_a_partial_overlap(self) -> None:
        gym = ScheduledBlock("gym", "Gym", at(4, 16, 0), at(4, 17, 0))
        conflicts = find_conflicts(starts_at=at(4, 16, 30), duration_minutes=60,
                                    title="Sync", existing=[gym])
        assert conflicts[0].overlap_minutes == 30

    def test_adjacent_events_do_not_conflict(self) -> None:
        gym = ScheduledBlock("gym", "Gym", at(4, 16, 0), at(4, 17, 0))
        assert not find_conflicts(starts_at=at(4, 17, 0), duration_minutes=60,
                                   title="Sync", existing=[gym])

    def test_orders_by_severity(self) -> None:
        blocks = [
            ScheduledBlock("a", "Small", at(4, 16, 45), at(4, 17, 15)),
            ScheduledBlock("b", "Big", at(4, 16, 0), at(4, 17, 0)),
        ]
        conflicts = find_conflicts(starts_at=at(4, 16, 0), duration_minutes=60,
                                    title="Sync", existing=blocks)
        assert conflicts[0].existing.title == "Big"

    def test_movability_is_only_a_hint_for_ordering_choices(self) -> None:
        assert is_likely_movable("Gym")
        assert is_likely_movable("Sportzal trening")
        assert not is_likely_movable("Project sync with the client")

    def test_suggests_a_genuinely_free_slot(self) -> None:
        blocks = [ScheduledBlock("a", "Busy", at(4, 16, 0), at(4, 18, 0))]
        slot = suggest_free_slot(duration_minutes=60, earliest=at(4, 16, 0),
                                  latest=at(4, 21, 0), existing=blocks)
        assert slot is not None
        assert not find_conflicts(starts_at=slot, duration_minutes=60,
                                   title="", existing=blocks)

    def test_returns_nothing_when_the_day_is_full(self) -> None:
        blocks = [ScheduledBlock("a", "All day", at(4, 0, 0), at(5, 23, 59))]
        assert suggest_free_slot(duration_minutes=60, earliest=at(4, 9, 0),
                                  latest=at(4, 20, 0), existing=blocks) is None


class TestTimezoneSafety:
    def test_naive_inputs_are_treated_as_utc(self) -> None:
        naive = datetime.now().replace(microsecond=0) + timedelta(days=5)
        plan = plan_travel(departure_at=naive, title="F")
        assert all(s.occurs_at.tzinfo is not None for s in plan.steps)

    @pytest.mark.parametrize("hour", [0, 1, 23])
    def test_plans_across_midnight_do_not_break(self, hour: int) -> None:
        plan = plan_travel(departure_at=at(8, hour, 30), title="F", travel_minutes=45)
        ordered = sorted(plan.steps, key=lambda s: s.occurs_at)
        assert ordered[0].step_kind == "wake"
        assert ordered[-1].step_kind == "event"
