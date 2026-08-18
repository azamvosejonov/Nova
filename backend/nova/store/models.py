"""Persistence model.

Design rule: store the *understanding*, not the mail. Message bodies are never
written to disk unless the user explicitly opts in; what NOVA keeps is the set
of extracted facts it needs in order to notice that something changed.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _uuid() -> str:
    return uuid.uuid4().hex


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    email: Mapped[str | None] = mapped_column(String(320), unique=True, nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(200))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    preference: Mapped["UserPreference"] = relationship(back_populates="user", uselist=False,
                                                        cascade="all, delete-orphan")


class UserPreference(Base):
    __tablename__ = "user_preferences"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"),
                                         primary_key=True)
    language: Mapped[str] = mapped_column(String(8), default="en")
    sensitivity: Mapped[str] = mapped_column(String(16), default="balanced")
    # assisted | balanced | autopilot — how much NOVA may do without asking.
    # Consequential actions require confirmation at every level.
    autonomy: Mapped[str] = mapped_column(String(16), default="balanced")
    # IANA name. Everything is stored in UTC and displayed in this zone.
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    quiet_hours_start: Mapped[int | None] = mapped_column(Integer)
    quiet_hours_end: Mapped[int | None] = mapped_column(Integer)
    store_content: Mapped[bool] = mapped_column(Boolean, default=False)
    retention_days: Mapped[int] = mapped_column(Integer, default=180)
    onboarded: Mapped[bool] = mapped_column(Boolean, default=False)
    data_mode: Mapped[str] = mapped_column(String(8), default="demo")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now,
                                                 onupdate=_now)

    user: Mapped[User] = relationship(back_populates="preference")


class Integration(Base):
    """A connected provider. The OAuth token is stored encrypted, never in plaintext."""

    __tablename__ = "integrations"
    __table_args__ = (UniqueConstraint("user_id", "provider", name="uq_integration"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24), default="disconnected")
    account_email: Mapped[str | None] = mapped_column(String(320))
    scopes: Mapped[list[Any]] = mapped_column(JSON, default=list)
    # Encrypted credential blob. Decrypted only inside the integration layer.
    token_blob: Mapped[str | None] = mapped_column(Text)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class EmailSignal(Base):
    """What NOVA understood from one message. The message itself is not kept."""

    __tablename__ = "email_signals"
    __table_args__ = (
        UniqueConstraint("user_id", "fingerprint", name="uq_signal_fingerprint"),
        Index("ix_signal_user_received", "user_id", "received_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    message_id: Mapped[str] = mapped_column(String(200))
    thread_id: Mapped[str | None] = mapped_column(String(200))
    fingerprint: Mapped[str] = mapped_column(String(64))
    sender: Mapped[str] = mapped_column(String(320), default="")
    sender_name: Mapped[str | None] = mapped_column(String(200))
    subject: Mapped[str] = mapped_column(String(500), default="")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    category: Mapped[str] = mapped_column(String(32), default="other")
    disposition: Mapped[str] = mapped_column(String(24), default="file")
    importance: Mapped[int] = mapped_column(Integer, default=0)
    confidence: Mapped[int] = mapped_column(Integer, default=0)
    detected_language: Mapped[str] = mapped_column(String(8), default="en")
    title: Mapped[str] = mapped_column(String(300), default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    action_hint: Mapped[str | None] = mapped_column(String(500))
    is_automated_sender: Mapped[bool] = mapped_column(Boolean, default=False)
    entities: Mapped[list[Any]] = mapped_column(JSON, default=list)

    injection_risk: Mapped[int] = mapped_column(Integer, default=0)
    injection_findings: Mapped[list[Any]] = mapped_column(JSON, default=list)

    # Only populated when the user opted into excerpt storage.
    excerpt: Mapped[str | None] = mapped_column(Text)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class CalendarEventRecord(Base):
    __tablename__ = "calendar_events"
    __table_args__ = (UniqueConstraint("user_id", "external_id", name="uq_cal_event"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    external_id: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(500), default="")
    description: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(String(400))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attendees: Mapped[list[Any]] = mapped_column(JSON, default=list)
    organizer: Mapped[str | None] = mapped_column(String(320))
    status: Mapped[str] = mapped_column(String(32), default="confirmed")
    entity_key: Mapped[str | None] = mapped_column(String(200), index=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now,
                                                 onupdate=_now)


class Entity(Base):
    """NOVA's long-term memory of one real-world thing.

    `entity_key` is the resolved identity (e.g. `subscription:adobe`). Everything
    NOVA has ever learned about that thing accumulates in `state` and `history`,
    which is precisely what makes "this is the same Adobe as last month" possible.
    """

    __tablename__ = "entities"
    __table_args__ = (
        UniqueConstraint("user_id", "entity_key", name="uq_entity_key"),
        Index("ix_entity_user_kind", "user_id", "kind"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    entity_key: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(300))
    vendor: Mapped[str | None] = mapped_column(String(200))
    aliases: Mapped[list[Any]] = mapped_column(JSON, default=list)

    current_amount: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    billing_period: Mapped[str] = mapped_column(String(16), default="unknown")
    next_occurrence: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    state: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    history: Mapped[list[Any]] = mapped_column(JSON, default=list)
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)


class ImportantChange(Base):
    __tablename__ = "important_changes"
    __table_args__ = (Index("ix_change_user_detected", "user_id", "detected_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    change_type: Mapped[str] = mapped_column(String(32))
    entity_key: Mapped[str] = mapped_column(String(200), index=True)
    entity_name: Mapped[str] = mapped_column(String(300))
    headline: Mapped[str] = mapped_column(String(500))
    previous_value: Mapped[str | None] = mapped_column(String(300))
    new_value: Mapped[str | None] = mapped_column(String(300))
    delta: Mapped[str | None] = mapped_column(String(200))
    delta_amount: Mapped[float | None] = mapped_column(Float)
    annualized_impact: Mapped[float | None] = mapped_column(Float)
    significance: Mapped[int] = mapped_column(Integer, default=0)
    evidence: Mapped[list[Any]] = mapped_column(JSON, default=list)
    sources: Mapped[list[Any]] = mapped_column(JSON, default=list)
    occurs_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    language: Mapped[str] = mapped_column(String(8), default="en")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)


class AttentionItem(Base):
    __tablename__ = "attention_items"
    __table_args__ = (Index("ix_attention_user_status", "user_id", "status", "score"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    change_id: Mapped[str | None] = mapped_column(ForeignKey("important_changes.id",
                                                             ondelete="SET NULL"))
    signal_id: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24), default="needs_attention")
    priority: Mapped[str] = mapped_column(String(16), default="medium")
    score: Mapped[int] = mapped_column(Integer, default=0)
    category: Mapped[str] = mapped_column(String(32), default="other")

    title: Mapped[str] = mapped_column(String(300))
    what_happened: Mapped[str] = mapped_column(Text, default="")
    why_it_matters: Mapped[str] = mapped_column(Text, default="")
    recommendation: Mapped[str] = mapped_column(Text, default="")
    reasoning: Mapped[str] = mapped_column(Text, default="")
    language: Mapped[str] = mapped_column(String(8), default="en")

    sources: Mapped[list[Any]] = mapped_column(JSON, default=list)
    security_flag: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    agent_run_ids: Mapped[list[Any]] = mapped_column(JSON, default=list)
    time_sensitive_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    snoozed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now,
                                                 onupdate=_now)

    change: Mapped[ImportantChange | None] = relationship(lazy="selectin")
    actions: Mapped[list["ProposedAction"]] = relationship(
        back_populates="item", cascade="all, delete-orphan", lazy="selectin")


class ProposedAction(Base):
    """An action NOVA suggests. Nothing here executes without an explicit confirmation."""

    __tablename__ = "proposed_actions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[str | None] = mapped_column(ForeignKey("attention_items.id",
                                                           ondelete="CASCADE"))
    action_type: Mapped[str] = mapped_column(String(48))
    label: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(24), default="proposed")
    requires_confirmation: Mapped[bool] = mapped_column(Boolean, default=True)
    is_irreversible: Mapped[bool] = mapped_column(Boolean, default=False)
    is_externally_visible: Mapped[bool] = mapped_column(Boolean, default=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    item: Mapped[AttentionItem | None] = relationship(back_populates="actions")


class TimelineEvent(Base):
    __tablename__ = "timeline_events"
    __table_args__ = (
        Index("ix_timeline_user_occurs", "user_id", "occurs_at"),
        UniqueConstraint("user_id", "dedupe_key", name="uq_timeline_dedupe"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    dedupe_key: Mapped[str] = mapped_column(String(200))
    occurs_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    kind: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(300))
    subtitle: Mapped[str | None] = mapped_column(String(300))
    detail: Mapped[str | None] = mapped_column(Text)
    entity_key: Mapped[str | None] = mapped_column(String(200), index=True)
    category: Mapped[str] = mapped_column(String(32), default="other")
    priority: Mapped[str] = mapped_column(String(16), default="medium")
    is_all_day: Mapped[bool] = mapped_column(Boolean, default=False)
    sources: Mapped[list[Any]] = mapped_column(JSON, default=list)
    related_ids: Mapped[list[Any]] = mapped_column(JSON, default=list)
    attention_item_id: Mapped[str | None] = mapped_column(String(32))
    language: Mapped[str] = mapped_column(String(8), default="en")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AgentRun(Base):
    """One agent invocation. Powers the in-product 'how NOVA worked this out' panel."""

    __tablename__ = "agent_runs"
    __table_args__ = (Index("ix_run_user_created", "user_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    agent: Mapped[str] = mapped_column(String(48))
    model_id: Mapped[str] = mapped_column(String(120))
    trace_id: Mapped[str] = mapped_column(String(64), index=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cycles: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls: Mapped[list[Any]] = mapped_column(JSON, default=list)
    stop_reason: Mapped[str | None] = mapped_column(String(48))
    error: Mapped[str | None] = mapped_column(String(500))
    decision_summary: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[str | None] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text, default="")
    language: Mapped[str] = mapped_column(String(8), default="en")
    priority: Mapped[str] = mapped_column(String(16), default="medium")
    delivered: Mapped[bool] = mapped_column(Boolean, default=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    held_for_quiet_hours: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Plan(Base):
    """A NOVA-generated plan: the steps that need to happen before an event.

    Plans are what separate NOVA from a calendar. A calendar records that a
    flight leaves at 08:30; a plan works backwards from that to when the user
    must wake up, and offers to hold those moments for them.
    """

    __tablename__ = "plans"
    __table_args__ = (Index("ix_plan_user_anchor", "user_id", "anchor_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    plan_type: Mapped[str] = mapped_column(String(32), default="event_preparation")
    title: Mapped[str] = mapped_column(String(300))
    summary: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(24), default="proposed")
    anchor_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    anchor_title: Mapped[str] = mapped_column(String(300), default="")
    entity_key: Mapped[str | None] = mapped_column(String(200), index=True)
    attention_item_id: Mapped[str | None] = mapped_column(String(32))
    # Every assumption NOVA made, surfaced to the user rather than hidden.
    assumptions: Mapped[list[Any]] = mapped_column(JSON, default=list)
    language: Mapped[str] = mapped_column(String(8), default="en")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    steps: Mapped[list["PlanStep"]] = relationship(
        back_populates="plan", cascade="all, delete-orphan", lazy="selectin",
        order_by="PlanStep.occurs_at")


class PlanStep(Base):
    __tablename__ = "plan_steps"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    plan_id: Mapped[str] = mapped_column(ForeignKey("plans.id", ondelete="CASCADE"), index=True)
    occurs_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str | None] = mapped_column(String(500))
    step_kind: Mapped[str] = mapped_column(String(32), default="step")
    duration_minutes: Mapped[int | None] = mapped_column(Integer)
    is_estimate: Mapped[bool] = mapped_column(Boolean, default=False)
    estimate_basis: Mapped[str | None] = mapped_column(String(300))
    creates_reminder: Mapped[bool] = mapped_column(Boolean, default=False)
    reminder_id: Mapped[str | None] = mapped_column(String(32))
    position: Mapped[int] = mapped_column(Integer, default=0)

    plan: Mapped[Plan] = relationship(back_populates="steps")


class Reminder(Base):
    """A reminder or alarm intent.

    `kind='alarm'` carries wake-up semantics. The record is the source of truth;
    delivery channels (browser notification, PWA, and in future a native alarm
    bridge) all read from here, so adding a channel never changes the model.
    """

    __tablename__ = "reminders"
    __table_args__ = (
        Index("ix_reminder_user_fire", "user_id", "fire_at", "status"),
        UniqueConstraint("user_id", "dedupe_key", name="uq_reminder_dedupe"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    dedupe_key: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(24), default="reminder")
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text, default="")
    fire_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(24), default="proposed")
    plan_id: Mapped[str | None] = mapped_column(String(32), index=True)
    plan_step_id: Mapped[str | None] = mapped_column(String(32))
    entity_key: Mapped[str | None] = mapped_column(String(200))
    timeline_event_id: Mapped[str | None] = mapped_column(String(32))
    language: Mapped[str] = mapped_column(String(8), default="en")
    channel: Mapped[str] = mapped_column(String(24), default="browser")
    fired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class OAuthState(Base):
    """One in-flight OAuth handshake.

    The signed `state` parameter proves the value came from this server, but a
    signature alone is replayable until it expires. This row is the other half:
    it is consumed atomically on first use, so a captured callback URL cannot be
    replayed, and it binds the handshake to the user who started it, so a
    callback can never attach someone else's Google account.
    """

    __tablename__ = "oauth_states"

    nonce: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(32), default="google")
    redirect_uri: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditEvent(Base):
    """Append-only record of everything NOVA did that touched the user's world.

    Separate from `agent_runs` on purpose: that answers "how did the model
    reason", this answers "what was actually done, by whom, under what authority".
    """

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_user_created", "user_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    action_type: Mapped[str] = mapped_column(String(48))
    actor: Mapped[str] = mapped_column(String(24), default="nova")
    outcome: Mapped[str] = mapped_column(String(24), default="ok")
    authority: Mapped[str] = mapped_column(String(32), default="safe_automatic")
    subject: Mapped[str | None] = mapped_column(String(300))
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    trace_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class PulseRun(Base):
    """Audit record of each autonomous background pass."""

    __tablename__ = "pulse_runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    trace_id: Mapped[str] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    stats: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
