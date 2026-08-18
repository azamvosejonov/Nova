"""The NOVA Orchestrator — the loop that runs while nobody is watching.

    COLLECT → UNDERSTAND → RESOLVE → COMPARE → PRIORITIZE → PLAN → ACT
            → REMIND → ASK HUMAN WHEN NECESSARY → REMEMBER

Division of labour throughout: the **model** reads and judges, **code** decides
identity, arithmetic, time and permissions. That split is deliberate. A model is
excellent at "this email is about a dentist appointment" and unreliable at "this
is the same Adobe subscription as three months ago, and $10 a month is $120 a
year". Putting the second class of work in code is what makes NOVA's output
stable enough to trust.

Nothing in this loop performs an externally visible action. Where an action is
warranted the loop *proposes* it and stops; only an explicit confirmation from
the user, carrying a signed token, causes anything to leave NOVA.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

from sqlalchemy.orm import Session

from nova.agents import change_detector, inbox_analyst, prioritizer
from nova.agents.base import AgentUnavailable
from nova.core.config import get_settings
from nova.core.i18n import t
from nova.core.logging import (
    AgentRunRecord, current_trace_id, get_logger, log, trace_context,
)
from nova.core.security import CONFIRMATION_REQUIRED_ACTIONS, content_fingerprint
from nova.domain import schemas as S
from nova.matching.entity import entity_key as make_entity_key
from nova.planning import engine as planning
from nova.store import repo
from nova.tools.context import tool_context

logger = get_logger("nova.orchestrator")

#: Actions NOVA may propose. Anything outside this set is never generated.
_PROPOSABLE = {
    "create_calendar_event", "modify_calendar_event", "cancel_calendar_event",
    "cancel_subscription", "archive_email", "review_manually",
}

#: Entity kinds that deserve a plan rather than just a diary entry.
_PLANNABLE = {"flight", "appointment", "meeting", "deadline", "hotel"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@dataclass
class PulseStats:
    messages_seen: int = 0
    messages_analyzed: int = 0
    messages_skipped: int = 0
    events_seen: int = 0
    changes_detected: int = 0
    items_surfaced: int = 0
    items_handled: int = 0
    plans_created: int = 0
    reminders_created: int = 0
    conflicts_found: int = 0
    degraded_sources: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "messages_seen": self.messages_seen,
            "messages_analyzed": self.messages_analyzed,
            "messages_skipped": self.messages_skipped,
            "events_seen": self.events_seen,
            "changes_detected": self.changes_detected,
            "items_surfaced": self.items_surfaced,
            "items_handled": self.items_handled,
            "plans_created": self.plans_created,
            "reminders_created": self.reminders_created,
            "conflicts_found": self.conflicts_found,
            "degraded_sources": self.degraded_sources,
            "errors": self.errors[:10],
        }


class Orchestrator:
    """One pulse of NOVA's attention over a user's world."""

    def __init__(self, session: Session, user_id: str, *, is_demo: bool = True) -> None:
        self.session = session
        self.user_id = user_id
        self.is_demo = is_demo
        self.settings = get_settings()
        pref = repo.get_preferences(session, user_id)
        self.language = pref.language
        self.sensitivity = pref.sensitivity
        self.store_content = pref.store_content
        self.autonomy = getattr(pref, "autonomy", "balanced")
        self.timezone = getattr(pref, "timezone", None) or "UTC"
        self.threshold = self._threshold_for(pref.sensitivity)
        self.stats = PulseStats()
        self._run_ids: list[str] = []

    @staticmethod
    def _threshold_for(sensitivity: str) -> int:
        base = get_settings().attention_threshold
        return {"high": base - 15, "balanced": base, "low": base + 15}.get(sensitivity, base)

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------

    def run_pulse(self, *, messages: Sequence[S.RawMessage],
                  events: Sequence[S.RawCalendarEvent],
                  degraded: Sequence[str] = ()) -> S.PulseResult:
        """Run the whole loop over a batch of freshly collected information."""
        with trace_context() as trace_id:
            started = _now()
            clock = time.perf_counter()
            pulse = repo.start_pulse(self.session, self.user_id, trace_id)
            self.stats.degraded_sources = list(degraded)

            with tool_context(self.session, self.user_id, self.language, self.is_demo):
                # COLLECT is done by the caller (integration layer). The calendar
                # is ingested first so that message analysis can already see it.
                self._ingest_calendar(events)
                self._process_messages(messages)
                self._sweep_upcoming()

            stats = self.stats.as_dict()
            repo.finish_pulse(self.session, pulse, stats)
            repo.enforce_retention(self.session, self.user_id)

            duration_ms = int((time.perf_counter() - clock) * 1000)
            log(logger, 20, "pulse complete", duration_ms=duration_ms, **stats)

            reviewed = self.stats.messages_analyzed + self.stats.messages_skipped
            return S.PulseResult(
                trace_id=trace_id,
                started_at=started,
                finished_at=_now(),
                duration_ms=duration_ms,
                messages_seen=self.stats.messages_seen,
                messages_analyzed=self.stats.messages_analyzed,
                events_seen=self.stats.events_seen,
                changes_detected=self.stats.changes_detected,
                items_surfaced=self.stats.items_surfaced,
                items_handled=self.stats.items_handled,
                degraded_sources=self.stats.degraded_sources,
                errors=self.stats.errors[:10],
                attention_saved=max(0, reviewed - self.stats.items_surfaced),
            )

    # ------------------------------------------------------------------
    # COLLECT / RESOLVE — calendar
    # ------------------------------------------------------------------

    def _ingest_calendar(self, events: Sequence[S.RawCalendarEvent]) -> None:
        """Store calendar events and notice when one has moved."""
        for event in events:
            self.stats.events_seen += 1
            key = make_entity_key("meeting", event.title, event.organizer)
            record, diff = repo.upsert_calendar_event(
                self.session, self.user_id, event, entity_key=key, is_demo=self.is_demo)

            repo.upsert_timeline_event(
                self.session, self.user_id,
                dedupe_key=f"calendar:{event.id}",
                occurs_at=event.starts_at,
                kind="calendar_event",
                title=event.title,
                subtitle=event.location,
                entity_key=key,
                category=str(S.Category.MEETING),
                priority=str(S.Priority.LOW),
                sources=[{"kind": "calendar", "id": event.id, "label": event.title}],
                language=self.language,
                is_demo=self.is_demo,
            )

            # A calendar event that moved on its own is a real change, but the
            # user usually moved it themselves — so it is remembered, not raised.
            if diff and "starts_at" in diff:
                repo.record_audit(
                    self.session, self.user_id, action_type="calendar_event_moved",
                    subject=event.title, detail=diff, trace_id=current_trace_id())

    # ------------------------------------------------------------------
    # UNDERSTAND → COMPARE → PRIORITIZE → PLAN
    # ------------------------------------------------------------------

    def _process_messages(self, messages: Sequence[S.RawMessage]) -> None:
        batch = list(messages)[: self.settings.pulse_batch_size]
        for message in batch:
            self.stats.messages_seen += 1
            try:
                self._process_one(message)
            except AgentUnavailable as exc:
                self.stats.errors.append(f"reasoning unavailable: {exc.cause}")
                if "bedrock" not in self.stats.degraded_sources:
                    self.stats.degraded_sources.append("bedrock")
                logger.warning("analysis skipped, reasoning unavailable: %s", exc.cause)
                break  # no point hammering an unreachable service
            except Exception as exc:  # one bad message must not stop the pulse
                self.stats.errors.append(f"{type(exc).__name__}")
                logger.exception("message processing failed")

    def _process_one(self, message: S.RawMessage) -> None:
        fingerprint = content_fingerprint(message.id, message.subject, message.sender)
        if repo.signal_exists(self.session, self.user_id, fingerprint):
            self.stats.messages_skipped += 1
            return

        # UNDERSTAND
        outcome, injection = inbox_analyst.analyze_message(
            message, language=self.language, timezone=self.timezone)
        analysis = outcome.output
        run = self._record_run(outcome.record, f"{analysis.disposition if analysis else 'failed'}")
        if analysis is None:
            self.stats.errors.append("analyst returned no structured output")
            return

        self.stats.messages_analyzed += 1
        excerpt = message.preview(600) if self.store_content else None
        signal = repo.save_signal(
            self.session, self.user_id, message=message, analysis=analysis,
            fingerprint=fingerprint, injection=injection, excerpt=excerpt,
            is_demo=self.is_demo)

        source_ref = {"kind": "email", "id": signal.id, "label": message.subject or analysis.title,
                      "occurred_at": message.received_at.isoformat()}

        # A message that tried to manipulate NOVA is surfaced on its own terms,
        # without ever running its content through the action pipeline.
        if analysis.contains_manipulation:
            self._surface_security(signal, analysis, injection, source_ref, [run])
            return

        if analysis.disposition == S.Disposition.IGNORE:
            repo.record_audit(self.session, self.user_id, action_type="classify_message",
                              subject=analysis.title, outcome="ignored",
                              detail={"category": str(analysis.category)},
                              trace_id=current_trace_id())
            return

        # RESOLVE + COMPARE, per entity the analyst found.
        handled_any = False
        for extracted in analysis.entities[:4]:
            handled_any |= self._handle_entity(
                extracted, analysis=analysis, signal_id=signal.id,
                received_at=message.received_at, source_ref=source_ref,
                analyst_run_id=run)

        if not handled_any and analysis.disposition == S.Disposition.SURFACE:
            # Worth a human's eyes, but not about a trackable entity.
            self._surface_plain(signal, analysis, source_ref, [run])

    # ------------------------------------------------------------------

    def _handle_entity(self, extracted: S.ExtractedEntity, *, analysis: S.MessageAnalysis,
                       signal_id: str, received_at: datetime,
                       source_ref: dict[str, Any], analyst_run_id: str) -> bool:
        """Resolve one extracted entity against memory and react to any change."""
        key = make_entity_key(extracted.kind, extracted.name, extracted.vendor,
                              extracted.reference)
        before = repo.get_entity(self.session, self.user_id, key)
        snapshot = self._snapshot(before)

        # REMEMBER (and compute the diff deterministically).
        entity, diff = repo.upsert_entity(
            self.session, self.user_id, entity_key=key, kind=extracted.kind,
            name=extracted.name, vendor=extracted.vendor,
            amount=extracted.amount.amount if extracted.amount else None,
            currency=extracted.amount.currency if extracted.amount else "USD",
            billing_period=extracted.billing_period,
            occurs_at=_aware(extracted.occurs_at),
            attributes=dict(extracted.attributes or {}),
            source_ref=source_ref, is_demo=self.is_demo,
        )

        self._add_timeline_for_entity(entity, extracted, analysis, source_ref)

        is_new = bool(diff.get("created"))
        meaningful = {k: v for k, v in diff.items() if k != "created"}

        # A commitment NOVA has never seen before is itself the news. There is
        # nothing to compare it against, so the Change Detector is skipped and
        # the entity goes straight to planning and the attention decision.
        if is_new and _aware(extracted.occurs_at) and extracted.kind in _PLANNABLE:
            return self._handle_new_commitment(
                entity, extracted, analysis=analysis, signal_id=signal_id,
                source_ref=source_ref, analyst_run_id=analyst_run_id)

        if not meaningful:
            # Nothing changed. This is the common case and it stays silent.
            return False

        # COMPARE — the agent judges and explains the diff.
        try:
            detect = change_detector.detect_change(
                entity_snapshot=snapshot, diff=meaningful, new_entity=extracted,
                message_summary=analysis.summary, received_at=received_at,
                language=self.language, timezone=self.timezone)
        except AgentUnavailable:
            raise
        change = detect.output
        detect_run = self._record_run(detect.record,
                                      str(change.change_type) if change else "no_change")
        if change is None:
            return False

        self.stats.changes_detected += 1
        change_record = repo.save_change(
            self.session, self.user_id, change, entity_key=key,
            sources=[source_ref], language=self.language, is_demo=self.is_demo)

        # PLAN — before deciding whether to interrupt, so the decision can
        # account for a conflict the plan uncovered.
        plan, conflicts = self._plan_for(entity, extracted, change, analysis)

        # PRIORITIZE
        occurs = _aware(change.occurs_at) or _aware(extracted.occurs_at)
        scoring = prioritizer.ScoringInput(
            significance=change.significance,
            importance=analysis.importance,
            confidence=analysis.confidence,
            money_delta_annual=change.annualized_impact,
            occurs_at=occurs,
            is_schedule_change=change.change_type in (
                S.ChangeType.TIME_CHANGED, S.ChangeType.RESCHEDULED,
                S.ChangeType.GATE_CHANGED, S.ChangeType.LOCATION_CHANGED,
                S.ChangeType.CANCELLED),
            has_conflict=bool(conflicts),
            is_security_flagged=False,
            is_automated_sender=analysis.is_automated_sender,
            sensitivity=self.sensitivity,
        )
        context = {
            "change": change.model_dump(mode="json"),
            "entity": self._snapshot(entity),
            "message_summary": analysis.summary,
            "category": str(analysis.category),
            "conflicts": [c.to_dict() for c in conflicts],
            "plan_prepared": plan.to_dict() if plan else None,
        }
        decide, baseline, factors = prioritizer.prioritize(
            scoring=scoring, context=context, language=self.language,
            timezone=self.timezone, threshold=self.threshold)
        decision = decide.output
        decide_run = self._record_run(
            decide.record,
            f"{'interrupt' if decision and decision.should_interrupt else 'quiet'} "
            f"@{decision.score if decision else '?'} (baseline {baseline})")
        if decision is None:
            return True

        item = repo.save_attention_item(
            self.session, self.user_id, decision, category=str(analysis.category),
            change_id=change_record.id, signal_id=signal_id, sources=[source_ref],
            language=self.language, security_flag=None,
            agent_run_ids=[analyst_run_id, detect_run, decide_run], is_demo=self.is_demo)

        if decision.should_interrupt:
            self.stats.items_surfaced += 1
            repo.add_notification(
                self.session, self.user_id, item_id=item.id, title=decision.title,
                body=decision.what_happened, language=self.language,
                priority=str(decision.priority), held=self._in_quiet_hours())
        else:
            self.stats.items_handled += 1

        # ACT — propose only; nothing external happens without confirmation.
        self._attach_actions(item, decision, conflicts, entity)

        if plan is not None:
            saved_plan = repo.save_plan(self.session, self.user_id, plan,
                                        language=self.language, attention_item_id=item.id,
                                        is_demo=self.is_demo)
            self._attach_reminders(saved_plan, plan)

        repo.record_audit(
            self.session, self.user_id, action_type="create_insight",
            subject=change.headline, detail={"score": decision.score, "baseline": baseline,
                                             "factors": factors},
            trace_id=current_trace_id())
        return True

    def _handle_new_commitment(self, entity: Any, extracted: S.ExtractedEntity, *,
                               analysis: S.MessageAnalysis, signal_id: str,
                               source_ref: dict[str, Any], analyst_run_id: str) -> bool:
        """A dated commitment NOVA is seeing for the first time.

        This is the dentist / flight / deadline path: plan around it first, so
        the attention decision already knows whether it collides with something.
        """
        plan, conflicts = self._plan_for(entity, extracted, None, analysis)
        occurs = _aware(extracted.occurs_at)

        scoring = prioritizer.ScoringInput(
            significance=analysis.importance,
            importance=analysis.importance,
            confidence=analysis.confidence,
            occurs_at=occurs,
            is_schedule_change=False,
            has_conflict=bool(conflicts),
            is_automated_sender=analysis.is_automated_sender,
            sensitivity=self.sensitivity,
        )
        context = {
            "new_commitment": True,
            "change": {
                "entity_name": extracted.name,
                "headline": analysis.title,
                "occurs_at": occurs.isoformat() if occurs else None,
                "evidence": [analysis.summary],
            },
            "entity": self._snapshot(entity),
            "category": str(analysis.category),
            "message_summary": analysis.summary,
            "conflicts": [c.to_dict() for c in conflicts],
            "plan_prepared": plan.to_dict() if plan else None,
        }
        decide, baseline, factors = prioritizer.prioritize(
            scoring=scoring, context=context, language=self.language,
            timezone=self.timezone, threshold=self.threshold)
        decision = decide.output
        decide_run = self._record_run(
            decide.record,
            f"new {extracted.kind} @{decision.score if decision else '?'}")
        if decision is None:
            return True

        item = repo.save_attention_item(
            self.session, self.user_id, decision, category=str(analysis.category),
            change_id=None, signal_id=signal_id, sources=[source_ref],
            language=self.language, security_flag=None,
            agent_run_ids=[analyst_run_id, decide_run], is_demo=self.is_demo)

        if decision.should_interrupt:
            self.stats.items_surfaced += 1
            repo.add_notification(
                self.session, self.user_id, item_id=item.id, title=decision.title,
                body=decision.what_happened, language=self.language,
                priority=str(decision.priority), held=self._in_quiet_hours())
        else:
            self.stats.items_handled += 1

        self._attach_actions(item, decision, conflicts, entity)

        if plan is not None:
            saved_plan = repo.save_plan(self.session, self.user_id, plan,
                                        language=self.language, attention_item_id=item.id,
                                        is_demo=self.is_demo)
            self._attach_reminders(saved_plan, plan)

        repo.record_audit(
            self.session, self.user_id, action_type="create_insight",
            subject=extracted.name,
            detail={"new_commitment": True, "score": decision.score,
                    "baseline": baseline, "factors": factors},
            trace_id=current_trace_id())
        return True

    # ------------------------------------------------------------------
    # PLAN
    # ------------------------------------------------------------------

    def _plan_for(self, entity: Any, extracted: S.ExtractedEntity,
                  change: S.DetectedChange | None, analysis: S.MessageAnalysis
                  ) -> tuple[planning.PlanDraft | None, list[planning.Conflict]]:
        """Build a plan for a dated commitment, and check what it collides with."""
        occurs = _aware(extracted.occurs_at) or _aware(change.occurs_at if change else None)
        if occurs is None or extracted.kind not in _PLANNABLE:
            return None, []
        if occurs < _now() - timedelta(hours=1):
            return None, []

        attrs = {k: str(v) for k, v in (extracted.attributes or {}).items()}
        arrive_early = _int_or_none(attrs.get("arrive_minutes_early"))
        travel = _int_or_none(attrs.get("travel_minutes"))
        duration = _int_or_none(attrs.get("duration_minutes")) or 60

        draft: planning.PlanDraft | None = None
        if extracted.kind == "flight":
            draft = planning.plan_travel(
                departure_at=occurs, title=extracted.name, lang=self.language,
                tz=self.timezone,
                is_international=attrs.get("is_international", "true").lower() != "false",
                location=extracted.location, reference=extracted.reference,
                travel_minutes=travel, stated_arrival_minutes=arrive_early,
                entity_key=entity.entity_key)
        elif extracted.kind in ("appointment", "meeting", "hotel"):
            draft = planning.plan_appointment(
                starts_at=occurs, title=extracted.name, lang=self.language,
                tz=self.timezone,
                location=extracted.location, stated_arrival_minutes=arrive_early,
                travel_minutes=travel, entity_key=entity.entity_key)
        elif extracted.kind == "deadline":
            draft = planning.plan_deadline(
                due_at=occurs, title=extracted.name, lang=self.language,
                tz=self.timezone,
                entity_key=entity.entity_key)

        conflicts = planning.find_conflicts(
            starts_at=occurs, duration_minutes=duration, title=extracted.name,
            existing=self._scheduled_blocks(occurs),
            ignore_ids={entity.entity_key or ""})
        if conflicts:
            self.stats.conflicts_found += 1

        if draft is not None:
            self.stats.plans_created += 1
        return draft, conflicts

    def _scheduled_blocks(self, around: datetime) -> list[planning.ScheduledBlock]:
        events = repo.list_calendar_events(
            self.session, self.user_id,
            start=around - timedelta(days=2), end=around + timedelta(days=2))
        blocks = []
        for e in events:
            if e.status == "cancelled":
                continue
            start = _aware(e.starts_at)
            end = _aware(e.ends_at) or (start + timedelta(hours=1))
            blocks.append(planning.ScheduledBlock(
                id=e.external_id, title=e.title, starts_at=start, ends_at=end,
                source="calendar", movable_hint=planning.is_likely_movable(e.title)))
        return blocks

    def _attach_reminders(self, saved_plan: Any, draft: planning.PlanDraft) -> None:
        """Create reminder/alarm intents for a plan, all awaiting confirmation.

        Steps are matched by instant, not by the raw column value: SQLite returns
        naive datetimes, so comparing a stored step against an in-memory draft
        silently fails unless both are normalised to UTC first.
        """
        steps_by_time = {_aware(s.occurs_at): s for s in saved_plan.steps}
        for reminder in planning.reminders_for_plan(draft, self.language):
            step = steps_by_time.get(_aware(reminder.fire_at))
            repo.save_reminder(
                self.session, self.user_id, dedupe_key=reminder.dedupe_key,
                kind=reminder.kind, title=reminder.title, body=reminder.body,
                fire_at=reminder.fire_at, language=self.language, plan_id=saved_plan.id,
                plan_step_id=step.id if step else None,
                entity_key=saved_plan.entity_key, status="proposed", is_demo=self.is_demo)
            self.stats.reminders_created += 1

    # ------------------------------------------------------------------
    # ACT — proposals only
    # ------------------------------------------------------------------

    def _attach_actions(self, item: Any, decision: S.AttentionDecision,
                        conflicts: list[planning.Conflict], entity: Any) -> None:
        """Turn the decision into offers. Every one of them stops for a human."""
        if conflicts:
            # A clash is a decision only the user can make. Offer the choices;
            # never pick one. `keep_both` is safe and needs no confirmation.
            clash = conflicts[0]
            existing_movable = planning.is_likely_movable(clash.existing.title)
            options = [
                ("modify_calendar_event", t("conflict.moveExisting", self.language,
                                            title=clash.existing.title),
                 {"target": "existing", "event_id": clash.existing.id,
                  "suggested_slot": self._suggest_slot(clash)}),
                ("modify_calendar_event", t("conflict.moveIncoming", self.language,
                                            title=clash.incoming_title),
                 {"target": "incoming"}),
            ]
            if not existing_movable:
                options.reverse()
            for action_type, label, payload in options:
                repo.add_action(
                    self.session, self.user_id, item.id, action_type=action_type,
                    label=label, description=t("conflict.body", self.language,
                                                incoming=clash.incoming_title,
                                                time=clash.incoming_starts_at.strftime("%H:%M"),
                                                existing=clash.existing.title),
                    requires_confirmation=True, is_irreversible=False,
                    is_externally_visible=True, payload=payload)
            repo.add_action(
                self.session, self.user_id, item.id, action_type="review_manually",
                label=t("conflict.keepBoth", self.language),
                description=t("conflict.keepBothNote", self.language),
                requires_confirmation=False, is_irreversible=False,
                is_externally_visible=False, payload={"resolution": "keep_both"})
            return

        proposed = (decision.proposed_action or "").strip()
        if proposed not in _PROPOSABLE:
            return

        requires = proposed in CONFIRMATION_REQUIRED_ACTIONS
        repo.add_action(
            self.session, self.user_id, item.id, action_type=proposed,
            label=decision.action_label or t(f"actions.types.{proposed}", self.language),
            description=decision.recommendation,
            requires_confirmation=requires,
            is_irreversible=proposed in ("cancel_subscription", "cancel_calendar_event"),
            is_externally_visible=proposed in (
                "cancel_subscription", "modify_calendar_event", "cancel_calendar_event"),
            payload={"entity_key": entity.entity_key if entity else None})

    def _suggest_slot(self, clash: planning.Conflict) -> str | None:
        slot = planning.suggest_free_slot(
            duration_minutes=clash.existing.duration_minutes,
            earliest=clash.existing.starts_at,
            latest=clash.existing.starts_at + timedelta(days=1),
            existing=self._scheduled_blocks(clash.existing.starts_at))
        return slot.isoformat() if slot else None

    # ------------------------------------------------------------------
    # Surfacing paths that bypass entity comparison
    # ------------------------------------------------------------------

    def _surface_security(self, signal: Any, analysis: S.MessageAnalysis,
                          injection: dict[str, Any], source_ref: dict[str, Any],
                          run_ids: list[str]) -> None:
        """Show a manipulation attempt to the user, and act on nothing."""
        lang = self.language
        decision = S.AttentionDecision(
            should_interrupt=True,
            score=max(65, analysis.importance),
            priority=S.Priority.HIGH,
            title=t("security.suspiciousTitle", lang),
            what_happened=t("security.injectionBody", lang),
            why_it_matters=t("security.suspiciousBody", lang),
            recommendation=t("security.reviewYourself", lang),
            reasoning=t("security.neverActed", lang),
            proposed_action="review_manually",
            action_label=t("actions.types.review_manually", lang),
        )
        item = repo.save_attention_item(
            self.session, self.user_id, decision, category=str(S.Category.SECURITY),
            change_id=None, signal_id=signal.id, sources=[source_ref], language=lang,
            security_flag={**injection, "note": analysis.manipulation_note},
            agent_run_ids=run_ids, is_demo=self.is_demo)
        self.stats.items_surfaced += 1
        repo.add_action(
            self.session, self.user_id, item.id, action_type="review_manually",
            label=t("actions.types.review_manually", lang),
            description=t("security.reviewYourself", lang),
            requires_confirmation=False, is_irreversible=False,
            is_externally_visible=False, payload={})
        repo.record_audit(
            self.session, self.user_id, action_type="injection_blocked",
            outcome="blocked", authority="policy", subject=signal.subject,
            detail={"risk": injection.get("risk"), "patterns": injection.get("patterns")},
            trace_id=current_trace_id())
        repo.add_notification(
            self.session, self.user_id, item_id=item.id, title=decision.title,
            body=decision.what_happened, language=lang, priority="high", held=False)

    def _surface_plain(self, signal: Any, analysis: S.MessageAnalysis,
                       source_ref: dict[str, Any], run_ids: list[str]) -> None:
        """Surface something important that isn't a change to a tracked entity."""
        scoring = prioritizer.ScoringInput(
            significance=analysis.importance, importance=analysis.importance,
            confidence=analysis.confidence, is_automated_sender=analysis.is_automated_sender,
            sensitivity=self.sensitivity)
        try:
            decide, baseline, _ = prioritizer.prioritize(
                scoring=scoring,
                context={"message": {"title": analysis.title, "summary": analysis.summary,
                                     "category": str(analysis.category),
                                     "action_hint": analysis.action_hint},
                         "no_history": "NOVA has not seen this before"},
                language=self.language, timezone=self.timezone,
                threshold=self.threshold)
        except AgentUnavailable:
            raise
        decision = decide.output
        run = self._record_run(decide.record, "surface" if decision
                               and decision.should_interrupt else "quiet")
        if decision is None:
            return
        item = repo.save_attention_item(
            self.session, self.user_id, decision, category=str(analysis.category),
            change_id=None, signal_id=signal.id, sources=[source_ref],
            language=self.language, security_flag=None,
            agent_run_ids=run_ids + [run], is_demo=self.is_demo)
        if decision.should_interrupt:
            self.stats.items_surfaced += 1
            repo.add_notification(
                self.session, self.user_id, item_id=item.id, title=decision.title,
                body=decision.what_happened, language=self.language,
                priority=str(decision.priority), held=self._in_quiet_hours())
        else:
            self.stats.items_handled += 1
        self._attach_actions(item, decision, [], None)

    # ------------------------------------------------------------------
    # REMIND — time-based sweep, no model needed
    # ------------------------------------------------------------------

    def _sweep_upcoming(self) -> None:
        """Notice things that became urgent purely through the passage of time."""
        soon = _now() + timedelta(days=self.settings and 7 or 7)
        for entity in repo.list_entities(self.session, self.user_id):
            occurs = _aware(entity.next_occurrence)
            if occurs is None or not (_now() < occurs <= soon):
                continue
            if entity.kind == "subscription" and entity.current_amount:
                repo.upsert_timeline_event(
                    self.session, self.user_id,
                    dedupe_key=f"renewal:{entity.entity_key}:{occurs.date()}",
                    occurs_at=occurs, kind="renewal",
                    title=entity.name,
                    subtitle=t("changeTypes.renewal_upcoming", self.language),
                    entity_key=entity.entity_key,
                    category=str(S.Category.SUBSCRIPTION),
                    priority=str(S.Priority.LOW),
                    language=self.language, is_demo=self.is_demo)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _add_timeline_for_entity(self, entity: Any, extracted: S.ExtractedEntity,
                                 analysis: S.MessageAnalysis,
                                 source_ref: dict[str, Any]) -> None:
        occurs = _aware(extracted.occurs_at)
        if occurs is None:
            return
        kind_map = {
            "flight": ("travel", S.Category.TRAVEL, S.Priority.MEDIUM),
            "hotel": ("travel", S.Category.TRAVEL, S.Priority.LOW),
            "appointment": ("appointment", S.Category.APPOINTMENT, S.Priority.MEDIUM),
            "meeting": ("meeting", S.Category.MEETING, S.Priority.MEDIUM),
            "deadline": ("deadline", S.Category.DEADLINE, S.Priority.HIGH),
            "invoice": ("payment", S.Category.INVOICE, S.Priority.MEDIUM),
            "subscription": ("renewal", S.Category.SUBSCRIPTION, S.Priority.LOW),
        }
        kind, category, priority = kind_map.get(
            extracted.kind, ("event", S.Category.OTHER, S.Priority.LOW))
        repo.upsert_timeline_event(
            self.session, self.user_id,
            dedupe_key=f"entity:{entity.entity_key}:{occurs.isoformat()}",
            occurs_at=occurs, kind=kind, title=extracted.name,
            subtitle=extracted.location or extracted.reference,
            detail=analysis.summary, entity_key=entity.entity_key,
            category=str(category), priority=str(priority),
            sources=[source_ref], language=self.language, is_demo=self.is_demo)

    def _snapshot(self, entity: Any) -> dict[str, Any]:
        if entity is None:
            return {"known": False, "note": "NOVA has never seen this before"}
        return {
            "known": True,
            "entity_key": entity.entity_key,
            "name": entity.name,
            "vendor": entity.vendor,
            "kind": entity.kind,
            "amount": entity.current_amount,
            "currency": entity.currency,
            "billing_period": entity.billing_period,
            "next_occurrence": entity.next_occurrence.isoformat()
            if entity.next_occurrence else None,
            "attributes": entity.state or {},
            "first_seen": entity.first_seen.isoformat() if entity.first_seen else None,
            "history": (entity.history or [])[-6:],
        }

    def _record_run(self, record: AgentRunRecord, summary: str) -> str:
        run = repo.save_agent_run(self.session, self.user_id, record.to_dict(),
                                  decision_summary=summary)
        self._run_ids.append(run.id)
        return run.id

    def _in_quiet_hours(self) -> bool:
        pref = repo.get_preferences(self.session, self.user_id)
        if pref.quiet_hours_start is None or pref.quiet_hours_end is None:
            return False
        hour = _now().hour
        start, end = pref.quiet_hours_start, pref.quiet_hours_end
        return start <= hour < end if start <= end else (hour >= start or hour < end)


def _int_or_none(value: Any) -> int | None:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None
