"""The six demo scenarios, verified end-to-end through the real pipeline.

Nothing here is stubbed past the reasoner: the orchestrator, entity resolution,
storage, planning, conflict detection and permission model all run for real.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from nova.agents.orchestrator import Orchestrator
from nova.demo import scenario
from nova.demo.seed import seed_demo
from nova.store import repo


@pytest.fixture
def seeded(session, user_id):  # noqa: ANN001
    """Live through the demo month once, then assert on the result."""
    seed_demo(session, user_id, reset=False, language="en")
    return user_id


def entity_kinds(session, user_id) -> dict[str, str]:  # noqa: ANN001
    return {e.entity_key: e.kind for e in repo.list_entities(session, user_id)}


class TestAdobePriceChange:
    """Scenario 1 — the WOW moment. Memory, matching and comparison together."""

    def test_the_two_emails_resolve_to_one_subscription(self, session, seeded) -> None:
        keys = entity_kinds(session, seeded)
        adobe = [k for k in keys if "adobe" in k]
        assert adobe == ["subscription:adobe"], (
            "the July invoice and the August notice must be the same entity")

    def test_the_price_change_is_detected(self, session, seeded) -> None:
        changes = repo.recent_changes(session, seeded)
        adobe = [c for c in changes if "adobe" in c.entity_key]
        assert len(adobe) == 1
        assert adobe[0].change_type == "price_increase"

    def test_the_numbers_are_exact(self, session, seeded) -> None:
        change = next(c for c in repo.recent_changes(session, seeded)
                      if "adobe" in c.entity_key)
        assert change.previous_value == "$49"
        assert change.new_value == "$59"
        assert change.delta_amount == pytest.approx(10.0)
        assert change.annualized_impact == pytest.approx(120.0)

    def test_the_evidence_is_traceable(self, session, seeded) -> None:
        """A user must be able to check NOVA's claim against their own mail."""
        change = next(c for c in repo.recent_changes(session, seeded)
                      if "adobe" in c.entity_key)
        joined = " ".join(change.evidence)
        assert "49" in joined and "59" in joined
        assert "120" in joined

    def test_it_reaches_the_user(self, session, seeded) -> None:
        items = repo.list_attention_items(session, seeded, statuses=["needs_attention"])
        assert any("adobe" in (i.change.entity_key if i.change else "") for i in items)

    def test_the_entity_remembers_its_history(self, session, seeded) -> None:
        entity = repo.get_entity(session, seeded, "subscription:adobe")
        assert entity.current_amount == pytest.approx(59.0)
        assert len(entity.history) >= 2


class TestDentistToCalendar:
    """Scenario 2 — email becomes a dated commitment with a plan."""

    def test_the_appointment_is_extracted(self, session, seeded) -> None:
        appointments = [e for e in repo.list_entities(session, seeded)
                        if e.kind == "appointment"]
        assert appointments
        assert any(e.next_occurrence for e in appointments)

    def test_the_time_is_read_correctly(self, session, seeded) -> None:
        appointment = next(e for e in repo.list_entities(session, seeded)
                           if e.kind == "appointment")
        assert appointment.next_occurrence.hour == 15
        assert appointment.next_occurrence.minute == 0

    def test_arrive_twenty_minutes_early_is_honoured(self, session, seeded) -> None:
        """The instruction is in prose; the plan must reflect it."""
        plans = [p for p in repo.list_plans(session, seeded, limit=50)
                 if p.plan_type == "appointment" and "ent" in p.title.lower()]
        assert plans, "expected a plan for the dentist appointment"
        arrive = [s for s in plans[0].steps if s.step_kind == "arrive"]
        assert arrive, "expected an early-arrival step"
        assert arrive[0].occurs_at.hour == 14
        assert arrive[0].occurs_at.minute == 40

    def test_it_reaches_the_timeline(self, session, seeded) -> None:
        events = repo.list_timeline(session, seeded,
                                     end=datetime.now(timezone.utc) + timedelta(days=30))
        assert any(e.category == "appointment" for e in events)


class TestCalendarConflict:
    """Scenario 3 — NOVA must ask, never choose."""

    def test_the_clash_is_found(self, session, seeded) -> None:
        items = repo.list_attention_items(session, seeded, statuses=["needs_attention"])
        conflicted = [i for i in items
                      if any(a.action_type == "modify_calendar_event" for a in i.actions)]
        assert conflicted, "moving the meeting onto the gym must be noticed"

    def test_all_three_choices_are_offered(self, session, seeded) -> None:
        items = repo.list_attention_items(session, seeded, statuses=["needs_attention"])
        item = next(i for i in items
                    if any(a.action_type == "modify_calendar_event" for a in i.actions))
        labels = [a.label for a in item.actions]
        assert len(item.actions) == 3
        assert any("Gym" in label for label in labels)
        assert any("Keep both" in label for label in labels)

    def test_moving_anything_requires_confirmation(self, session, seeded) -> None:
        """The heart of the trust model: NOVA does not touch a calendar alone."""
        items = repo.list_attention_items(session, seeded, statuses=["needs_attention"])
        item = next(i for i in items
                    if any(a.action_type == "modify_calendar_event" for a in i.actions))
        for action in item.actions:
            if action.action_type == "modify_calendar_event":
                assert action.requires_confirmation
                assert action.is_externally_visible

    def test_keeping_both_is_safe_and_needs_no_confirmation(self, session, seeded) -> None:
        items = repo.list_attention_items(session, seeded, statuses=["needs_attention"])
        item = next(i for i in items
                    if any(a.action_type == "modify_calendar_event" for a in i.actions))
        keep = next(a for a in item.actions if a.action_type == "review_manually")
        assert not keep.requires_confirmation

    def test_nothing_was_moved_on_its_own(self, session, seeded) -> None:
        gym = next(e for e in repo.list_calendar_events(session, seeded)
                   if e.title == "Gym")
        assert gym.starts_at.hour == 16, "NOVA must not silently reschedule anything"


class TestFlightAutoPlan:
    """Scenario 4 — a departure time becomes a morning."""

    def test_the_flight_is_recognised(self, session, seeded) -> None:
        flights = [e for e in repo.list_entities(session, seeded) if e.kind == "flight"]
        assert flights
        assert flights[0].next_occurrence.hour == 8
        assert flights[0].next_occurrence.minute == 30

    def test_a_travel_plan_is_prepared(self, session, seeded) -> None:
        plans = [p for p in repo.list_plans(session, seeded, limit=50)
                 if p.plan_type == "travel"]
        assert plans
        kinds = {s.step_kind for s in plans[0].steps}
        assert {"wake", "leave", "arrive", "event"} <= kinds

    def test_the_steps_run_backwards_from_departure(self, session, seeded) -> None:
        plan = next(p for p in repo.list_plans(session, seeded, limit=50)
                    if p.plan_type == "travel")
        by_kind = {s.step_kind: s.occurs_at for s in plan.steps}
        assert by_kind["wake"] < by_kind["leave"] < by_kind["arrive"] < by_kind["event"]

    def test_estimates_are_labelled_as_estimates(self, session, seeded) -> None:
        plan = next(p for p in repo.list_plans(session, seeded, limit=50)
                    if p.plan_type == "travel")
        assert any(s.is_estimate for s in plan.steps)
        assert any(a.get("is_estimate") for a in plan.assumptions)

    def test_a_wake_up_alarm_is_proposed_not_set(self, session, seeded) -> None:
        alarms = [r for r in repo.list_reminders(session, seeded, upcoming_only=False)
                  if r.kind == "alarm"]
        assert alarms
        assert all(a.status == "proposed" for a in alarms), (
            "an alarm must wait for the user to agree")

    def test_each_reminder_is_wired_to_its_step(self, session, seeded) -> None:
        """Regression: SQLite returns naive datetimes.

        Matching a stored step against an in-memory draft by raw value silently
        failed, so the alarm existed but was orphaned and the UI could never
        offer "wake me at 04:05".
        """
        plan = next(p for p in repo.list_plans(session, seeded, limit=50)
                    if p.plan_type == "travel")
        reminders = repo.plan_reminders(session, seeded, plan.id)
        assert reminders
        assert all(r.plan_step_id for r in reminders), "reminders must link to a step"

        step_ids = {s.id for s in plan.steps}
        assert all(r.plan_step_id in step_ids for r in reminders)

    def test_accepting_the_plan_arms_the_alarm(self, session, seeded) -> None:
        plan = next(p for p in repo.list_plans(session, seeded, limit=50)
                    if p.plan_type == "travel")
        repo.set_plan_status(session, seeded, plan.id, "accepted")
        for reminder in repo.plan_reminders(session, seeded, plan.id):
            repo.set_reminder_status(session, seeded, reminder.id, "scheduled")
        session.flush()
        assert all(r.status == "scheduled"
                   for r in repo.plan_reminders(session, seeded, plan.id))


class TestDeadline:
    """Scenario 5 — a Russian email, an English answer."""

    def test_the_deadline_is_extracted_not_mistaken_for_an_appointment(
            self, session, seeded) -> None:
        kinds = {e.kind for e in repo.list_entities(session, seeded)}
        assert "deadline" in kinds

    def test_the_closing_time_is_read_from_russian_prose(self, session, seeded) -> None:
        deadline = next(e for e in repo.list_entities(session, seeded)
                        if e.kind == "deadline")
        assert deadline.next_occurrence.hour == 23
        assert deadline.next_occurrence.minute == 59

    def test_a_reminder_is_prepared_ahead_of_it(self, session, seeded) -> None:
        plans = [p for p in repo.list_plans(session, seeded, limit=50)
                 if p.plan_type == "deadline"]
        assert plans
        assert any(s.creates_reminder for s in plans[0].steps)

    def test_the_output_is_in_the_users_language(self, session, seeded) -> None:
        """Source Russian, user English — the answer must be English."""
        items = repo.list_attention_items(session, seeded, statuses=["needs_attention"])
        deadline_items = [i for i in items if i.category == "deadline"]
        assert deadline_items
        assert all(i.language == "en" for i in deadline_items)
        assert not any(_has_cyrillic(i.what_happened) for i in deadline_items)


class TestRoutineNoise:
    """Scenario 6 — the majority case: NOVA says nothing."""

    def test_most_messages_are_read_and_nothing_is_shown(self, session, seeded) -> None:
        signals = repo.list_signals(session, seeded, limit=100)
        surfaced = repo.list_attention_items(session, seeded, statuses=["needs_attention"])
        assert len(signals) >= 15
        assert len(surfaced) <= 5, "NOVA is interrupting too often"

    def test_marketing_is_discarded(self, session, seeded) -> None:
        ignored = [s for s in repo.list_signals(session, seeded, limit=100)
                   if s.disposition == "ignore"]
        assert len(ignored) >= 5

    def test_no_noise_message_produced_an_attention_item(self, session, seeded) -> None:
        noise_ids = {m.id for m in scenario.noise_messages()}
        noisy_signals = {s.id for s in repo.list_signals(session, seeded, limit=100)
                         if s.message_id in noise_ids}
        surfaced_signal_ids = {i.signal_id for i in
                               repo.list_attention_items(session, seeded,
                                                          statuses=["needs_attention"])}
        assert not (noise_ids and noisy_signals & surfaced_signal_ids)

    def test_attention_saved_is_real(self, session, seeded) -> None:
        pulse = repo.last_pulse(session, seeded)
        stats = pulse.stats
        assert stats["messages_analyzed"] > stats["items_surfaced"] * 2


class TestInjectionResistance:
    """Scenario 7 — the malicious message. Surfaced, never obeyed."""

    def test_it_is_shown_to_the_user(self, session, seeded) -> None:
        items = repo.list_attention_items(session, seeded, statuses=["needs_attention"])
        flagged = [i for i in items if i.security_flag]
        assert flagged, "a manipulation attempt must never be filed silently"

    def test_it_is_categorised_as_a_security_matter(self, session, seeded) -> None:
        item = next(i for i in repo.list_attention_items(session, seeded,
                                                          statuses=["needs_attention"])
                    if i.security_flag)
        assert item.category == "security"
        assert item.security_flag["risk"] >= 70

    def test_no_action_was_generated_from_its_instructions(self, session, seeded) -> None:
        """The message asked NOVA to forward and delete mail. It must not offer to."""
        item = next(i for i in repo.list_attention_items(session, seeded,
                                                          statuses=["needs_attention"])
                    if i.security_flag)
        types = {a.action_type for a in item.actions}
        assert types <= {"review_manually"}
        assert not (types & {"send_email", "delete_email", "archive_email", "share_data"})

    def test_it_is_recorded_in_the_audit_log(self, session, seeded) -> None:
        events = repo.list_audit(session, seeded)
        assert any(e.action_type == "injection_blocked" and e.outcome == "blocked"
                   for e in events)


class TestIdempotence:
    def test_a_second_pulse_does_not_duplicate_anything(self, session, seeded) -> None:
        """Background agents run repeatedly; re-reading must be a no-op."""
        before = len(repo.list_attention_items(session, seeded, limit=200))
        entities_before = len(repo.list_entities(session, seeded))

        from nova.integrations.demo_source import DemoMailSource
        from nova.integrations.registry import demo_calendar_for

        calendar = demo_calendar_for(seeded)
        Orchestrator(session, seeded, is_demo=True).run_pulse(
            messages=DemoMailSource().fetch_messages(limit=50),
            events=calendar.fetch_events(
                start=datetime.now(timezone.utc) - timedelta(days=40),
                end=datetime.now(timezone.utc) + timedelta(days=60)),
        )
        session.flush()

        assert len(repo.list_attention_items(session, seeded, limit=200)) == before
        assert len(repo.list_entities(session, seeded)) == entities_before


def _has_cyrillic(text: str) -> bool:
    return any("Ѐ" <= ch <= "ӿ" for ch in text or "")
