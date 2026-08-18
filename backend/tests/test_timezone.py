"""Timezone correctness.

A personal agent that says "wake at 05:00" when the user's phone will say 10:00
is broken in the way that matters most. The rule under test throughout: store
and compute in UTC, interpret and display in the user's zone.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from nova.core.timeutil import at_local, aware, hm, is_valid_tz, resolve_tz, to_local
from nova.planning.engine import plan_travel


TASHKENT = "Asia/Tashkent"   # UTC+5, no DST
BERLIN = "Europe/Berlin"     # UTC+1/+2, has DST


class TestTimeUtilities:
    def test_a_bad_zone_falls_back_instead_of_raising(self) -> None:
        """A malformed client value must never break a plan."""
        assert str(resolve_tz("Mars/Olympus")) == "UTC"
        assert str(resolve_tz(None)) == "UTC"
        assert str(resolve_tz("")) == "UTC"

    def test_validation(self) -> None:
        assert is_valid_tz(TASHKENT)
        assert not is_valid_tz("Nowhere/Nothing")
        assert not is_valid_tz(None)

    def test_naive_datetimes_are_treated_as_utc(self) -> None:
        """SQLite hands datetimes back without tzinfo."""
        naive = datetime(2026, 8, 24, 8, 30)
        assert aware(naive).tzinfo is timezone.utc

    def test_local_rendering(self) -> None:
        instant = datetime(2026, 8, 24, 3, 30, tzinfo=timezone.utc)
        assert hm(instant, TASHKENT) == "08:30"
        assert hm(instant, "UTC") == "03:30"

    def test_at_local_round_trip(self) -> None:
        """"08:30 in Tashkent" is 03:30 UTC — and reads back as 08:30."""
        instant = at_local(datetime(2026, 8, 24, tzinfo=timezone.utc), 8, 30, TASHKENT)
        assert instant.astimezone(timezone.utc).hour == 3
        assert hm(instant, TASHKENT) == "08:30"

    def test_dst_is_handled(self) -> None:
        """Berlin is +2 in August and +1 in January; both must render as 09:00."""
        summer = at_local(datetime(2026, 8, 15, tzinfo=timezone.utc), 9, 0, BERLIN)
        winter = at_local(datetime(2026, 1, 15, tzinfo=timezone.utc), 9, 0, BERLIN)
        assert hm(summer, BERLIN) == "09:00"
        assert hm(winter, BERLIN) == "09:00"
        assert summer.astimezone(timezone.utc).hour != winter.astimezone(timezone.utc).hour


class TestPlanningInLocalTime:
    def test_summary_matches_the_steps(self, ) -> None:
        """The regression: the summary was rendered in UTC and the steps locally,
        so a plan could read "leave at 15:35" above a row saying 20:35."""
        departure = at_local(datetime(2026, 8, 24, tzinfo=timezone.utc), 8, 30, TASHKENT)
        plan = plan_travel(departure_at=departure, title="HY 273", tz=TASHKENT,
                            is_international=True, travel_minutes=45)

        assert "08:30" in plan.summary
        assert "04:05" in plan.summary
        for step in plan.steps:
            rendered = hm(step.occurs_at, TASHKENT)
            if step.step_kind == "wake":
                assert rendered == "04:05"
            if step.step_kind == "event":
                assert rendered == "08:30"

    def test_the_same_instant_reads_differently_in_two_zones(self) -> None:
        departure = datetime(2026, 8, 24, 3, 30, tzinfo=timezone.utc)
        tashkent = plan_travel(departure_at=departure, title="F", tz=TASHKENT,
                                travel_minutes=45)
        utc = plan_travel(departure_at=departure, title="F", tz="UTC", travel_minutes=45)

        assert "08:30" in tashkent.summary
        assert "03:30" in utc.summary
        # Same instants underneath — only the rendering differs.
        assert sorted(s.occurs_at for s in tashkent.steps) == \
               sorted(s.occurs_at for s in utc.steps)

    def test_arithmetic_stays_exact_across_a_midnight_boundary(self) -> None:
        """Wake-up lands on the previous calendar day in UTC but not locally."""
        departure = at_local(datetime(2026, 8, 24, tzinfo=timezone.utc), 8, 30, TASHKENT)
        plan = plan_travel(departure_at=departure, title="F", tz=TASHKENT,
                            is_international=True, travel_minutes=45)
        wake = next(s for s in plan.steps if s.step_kind == "wake")
        assert (departure - wake.occurs_at) == timedelta(minutes=180 + 45 + 40)


class TestMessageTimesAreLocal:
    """A confirmation saying "15:00" means 15:00 where the user is."""

    def test_appointment_time_is_read_in_the_users_zone(self, session, user_id,
                                                         bound) -> None:
        from nova.agents import inbox_analyst
        from nova.domain.schemas import RawMessage

        message = RawMessage(
            id="tz-appt", sender="clinic@example.com", sender_name="Clinic",
            subject="Appointment confirmed",
            body="Date: 22 August 2026\nTime: 15:00\nLocation: Smile Clinic",
            received_at=datetime.now(timezone.utc),
        )
        outcome, _ = inbox_analyst.analyze_message(message, language="en",
                                                    timezone=TASHKENT)
        entity = outcome.output.entities[0]
        assert entity.occurs_at is not None
        assert hm(entity.occurs_at, TASHKENT) == "15:00"
        # …which is 10:00 UTC, not 15:00 UTC.
        assert aware(entity.occurs_at).astimezone(timezone.utc).hour == 10

    def test_utc_users_are_unaffected(self, session, user_id, bound) -> None:
        from nova.agents import inbox_analyst
        from nova.domain.schemas import RawMessage

        message = RawMessage(
            id="tz-appt-utc", sender="clinic@example.com", sender_name="Clinic",
            subject="Appointment confirmed",
            body="Date: 22 August 2026\nTime: 15:00\nLocation: Clinic",
            received_at=datetime.now(timezone.utc),
        )
        outcome, _ = inbox_analyst.analyze_message(message, language="en", timezone="UTC")
        entity = outcome.output.entities[0]
        assert aware(entity.occurs_at).astimezone(timezone.utc).hour == 15


class TestSettingsValidation:
    def test_a_valid_zone_is_accepted(self, client) -> None:
        body = client.put("/api/settings", json={"timezone": TASHKENT}).json()
        assert body["timezone"] == TASHKENT

    def test_a_nonsense_zone_is_rejected(self, client) -> None:
        response = client.put("/api/settings", json={"timezone": "Mars/Olympus"})
        assert response.status_code == 422
        assert response.json()["detail"] == "invalid_timezone"

    def test_greeting_follows_the_users_clock(self, client) -> None:
        """Two users, same instant, different halves of the day."""
        client.put("/api/settings", json={"timezone": "Pacific/Kiritimati"})  # UTC+14
        first = client.get("/api/home").json()["greeting"]
        client.put("/api/settings", json={"timezone": "Pacific/Midway"})      # UTC-11
        second = client.get("/api/home").json()["greeting"]
        assert first and second
        client.put("/api/settings", json={"timezone": "UTC"})


class TestDemoWorldIsLocal:
    def test_the_flight_departs_at_0830_local(self, session, user_id) -> None:
        from nova.demo.seed import seed_demo
        from nova.store import repo

        repo.update_preferences(session, user_id, timezone=TASHKENT)
        session.commit()
        seed_demo(session, user_id, reset=True, language="en")

        flight = next(e for e in repo.list_entities(session, user_id)
                      if e.kind == "flight")
        assert hm(flight.next_occurrence, TASHKENT) == "08:30"

    def test_the_dentist_is_at_1500_local(self, session, user_id) -> None:
        from nova.demo.seed import seed_demo
        from nova.store import repo

        repo.update_preferences(session, user_id, timezone=TASHKENT)
        session.commit()
        seed_demo(session, user_id, reset=True, language="en")

        appointment = next(e for e in repo.list_entities(session, user_id)
                           if e.kind == "appointment")
        assert hm(appointment.next_occurrence, TASHKENT) == "15:00"

    def test_the_conflict_still_lands_on_the_gym(self, session, user_id) -> None:
        """Both sides must shift together, or the clash silently disappears."""
        from nova.demo.seed import seed_demo
        from nova.store import repo

        repo.update_preferences(session, user_id, timezone=TASHKENT)
        session.commit()
        seed_demo(session, user_id, reset=True, language="en")

        gym = next(e for e in repo.list_calendar_events(session, user_id)
                   if e.title == "Gym")
        assert hm(gym.starts_at, TASHKENT) == "16:00"

        items = repo.list_attention_items(session, user_id, statuses=["needs_attention"])
        assert any(a.action_type == "modify_calendar_event"
                   for i in items for a in i.actions), "the 16:00 clash must survive"


class TestUserFacingTextIsLocal:
    """Every time NOVA writes for a human must be in the user's zone.

    Regression: the conflict card read "moved to 11:00" (UTC) while the plan
    beside it read 16:00 — the same event, two different clocks.
    """

    def test_conflict_text_matches_the_calendar(self, session, user_id) -> None:
        from nova.core.timeutil import hm
        from nova.demo.seed import seed_demo
        from nova.store import repo

        repo.update_preferences(session, user_id, timezone=TASHKENT)
        session.commit()
        seed_demo(session, user_id, reset=True, language="en")

        items = repo.list_attention_items(session, user_id, statuses=["needs_attention"])
        conflicted = [i for i in items
                      if any(a.action_type == "modify_calendar_event" for a in i.actions)]
        assert conflicted
        assert "16:00" in conflicted[0].what_happened, conflicted[0].what_happened
        assert "11:00" not in conflicted[0].what_happened

        gym = next(e for e in repo.list_calendar_events(session, user_id)
                   if e.title == "Gym")
        assert hm(gym.starts_at, TASHKENT) == "16:00"

    def test_plan_summary_and_steps_agree(self, session, user_id) -> None:
        from nova.core.timeutil import hm
        from nova.demo.seed import seed_demo
        from nova.store import repo

        repo.update_preferences(session, user_id, timezone=TASHKENT)
        session.commit()
        seed_demo(session, user_id, reset=True, language="en")

        plan = next(p for p in repo.list_plans(session, user_id, limit=50)
                    if p.plan_type == "travel")
        wake = next(s for s in plan.steps if s.step_kind == "wake")
        assert hm(wake.occurs_at, TASHKENT) in plan.summary
