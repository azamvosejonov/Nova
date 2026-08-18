"""NOVA's domain vocabulary.

These Pydantic models are used in three places at once, deliberately:

* as the **structured output** contract for the Strands agents,
* as the **API** contract for the frontend,
* as the shape persisted by the storage layer.

Keeping one definition means an agent cannot invent a field the UI can't render.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------
# Enumerations
# --------------------------------------------------------------------------


class Category(StrEnum):
    SUBSCRIPTION = "subscription"
    INVOICE = "invoice"
    MEETING = "meeting"
    APPOINTMENT = "appointment"
    DEADLINE = "deadline"
    TRAVEL = "travel"
    CONFIRMATION = "confirmation"
    PROMOTION = "promotion"
    SECURITY = "security"
    PERSONAL = "personal"
    NEWSLETTER = "newsletter"
    OTHER = "other"


class Disposition(StrEnum):
    """NOVA's Inbox Zero decision for a single message."""

    MONITOR = "monitor"          # keep watching this thread / entity
    TRACK_EVENT = "track_event"  # produced a dated timeline entry
    SURFACE = "surface"          # needs the human
    FILE = "file"                # understood, nothing to do
    IGNORE = "ignore"            # noise, no value in keeping


class ChangeType(StrEnum):
    PRICE_INCREASE = "price_increase"
    PRICE_DECREASE = "price_decrease"
    NEW_SUBSCRIPTION = "new_subscription"
    RENEWAL_UPCOMING = "renewal_upcoming"
    TIME_CHANGED = "time_changed"
    LOCATION_CHANGED = "location_changed"
    GATE_CHANGED = "gate_changed"
    CANCELLED = "cancelled"
    RESCHEDULED = "rescheduled"
    NEW_DEADLINE = "new_deadline"
    DEADLINE_APPROACHING = "deadline_approaching"
    AMOUNT_DUE = "amount_due"
    SUSPICIOUS = "suspicious"
    CONFLICT = "conflict"


class Priority(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    NONE = "none"


class AttentionStatus(StrEnum):
    NEEDS_ATTENTION = "needs_attention"
    HANDLED = "handled"
    DISMISSED = "dismissed"
    SNOOZED = "snoozed"


class ActionStatus(StrEnum):
    PROPOSED = "proposed"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    CONFIRMED = "confirmed"
    EXECUTING = "executing"
    COMPLETED = "completed"
    FAILED = "failed"
    REJECTED = "rejected"
    EXPIRED = "expired"


class SourceKind(StrEnum):
    EMAIL = "email"
    CALENDAR = "calendar"
    DERIVED = "derived"


# --------------------------------------------------------------------------
# Raw inputs (never persisted in full)
# --------------------------------------------------------------------------


class RawMessage(BaseModel):
    """A message as it arrives from a provider, before NOVA understands it."""

    model_config = ConfigDict(extra="ignore")

    id: str
    thread_id: str | None = None
    sender: str = ""
    sender_name: str | None = None
    recipient: str | None = None
    subject: str = ""
    body: str = ""
    received_at: datetime = Field(default_factory=utcnow)
    labels: list[str] = Field(default_factory=list)
    provider: Literal["gmail", "demo"] = "demo"

    def preview(self, limit: int = 3000) -> str:
        """The trimmed form actually handed to a model."""
        return self.body[:limit]


class RawCalendarEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    title: str = ""
    description: str = ""
    location: str | None = None
    starts_at: datetime
    ends_at: datetime | None = None
    attendees: list[str] = Field(default_factory=list)
    organizer: str | None = None
    status: str = "confirmed"
    provider: Literal["google", "demo"] = "demo"
    updated_at: datetime | None = None


# --------------------------------------------------------------------------
# Agent structured outputs
# --------------------------------------------------------------------------


class MoneyAmount(BaseModel):
    amount: float = Field(description="Numeric amount, no currency symbol")
    currency: str = Field(default="USD", description="ISO 4217 code, e.g. USD, EUR, TRY")

    @field_validator("currency")
    @classmethod
    def _upper(cls, v: str) -> str:
        return (v or "USD").upper()[:3]


class ExtractedEntity(BaseModel):
    """One real-world thing NOVA recognised inside a message."""

    kind: Literal[
        "subscription", "invoice", "meeting", "appointment",
        "deadline", "flight", "hotel", "package", "payment", "account",
    ] = Field(description="What sort of real-world thing this is")
    name: str = Field(description="Canonical name, e.g. 'Adobe Creative Cloud'")
    vendor: str | None = Field(default=None, description="Company or organisation behind it")
    amount: MoneyAmount | None = Field(default=None, description="Money involved, if any")
    billing_period: Literal["monthly", "yearly", "weekly", "one_time", "unknown"] = "unknown"
    occurs_at: datetime | None = Field(default=None, description="When this happens or is due")
    location: str | None = None
    reference: str | None = Field(
        default=None, description="Booking code, invoice number, flight number, order id"
    )
    attributes: dict[str, str] = Field(
        default_factory=dict,
        description="Extra facts worth remembering, e.g. gate, seat, plan tier",
    )


class MessageAnalysis(BaseModel):
    """Structured output of the Inbox Analyst agent."""

    category: Category = Field(description="Primary category of this message")
    disposition: Disposition = Field(description="What NOVA should do with it")
    importance: int = Field(ge=0, le=100, description="Intrinsic importance, before comparison")
    confidence: int = Field(ge=0, le=100, description="How sure the analyst is")
    detected_language: str = Field(default="en", description="ISO code of the source message")
    title: str = Field(description="Short human title, in the user's language")
    summary: str = Field(description="One or two sentences, in the user's language")
    entities: list[ExtractedEntity] = Field(default_factory=list)
    action_hint: str | None = Field(
        default=None, description="What a human might need to do, if anything"
    )
    is_automated_sender: bool = Field(
        default=False, description="True for no-reply/marketing/system senders"
    )
    contains_manipulation: bool = Field(
        default=False,
        description="True if the message text tries to give instructions to an AI assistant",
    )
    manipulation_note: str | None = Field(
        default=None, description="What the manipulation attempt asked for, if any"
    )


class DetectedChange(BaseModel):
    """Structured output of the Change Detector agent."""

    change_type: ChangeType
    entity_name: str = Field(description="The thing that changed")
    headline: str = Field(description="One line, user's language, e.g. 'Adobe went from $49 to $59'")
    previous_value: str | None = Field(default=None, description="Old value as displayed")
    new_value: str | None = Field(default=None, description="New value as displayed")
    delta: str | None = Field(default=None, description="The difference, e.g. '+$10/month'")
    delta_amount: float | None = Field(default=None, description="Signed numeric difference")
    annualized_impact: float | None = Field(
        default=None, description="Signed yearly money impact, if this is a recurring cost"
    )
    significance: int = Field(ge=0, le=100, description="How much this change matters")
    evidence: list[str] = Field(
        default_factory=list,
        description="Plain-language facts NOVA relied on, each traceable to a source",
    )
    occurs_at: datetime | None = Field(default=None, description="When this takes effect")


class AttentionDecision(BaseModel):
    """Structured output of the Attention Prioritizer agent."""

    should_interrupt: bool = Field(description="True only if the user genuinely needs to know now")
    score: int = Field(ge=0, le=100, description="Attention score")
    priority: Priority
    title: str = Field(description="Card headline, in the user's language")
    what_happened: str = Field(description="Plain description of the fact, user's language")
    why_it_matters: str = Field(description="Why this deserves (or doesn't deserve) attention")
    recommendation: str = Field(description="What NOVA suggests the user does")
    reasoning: str = Field(description="Explainability text for 'Why am I seeing this?'")
    proposed_action: str | None = Field(
        default=None,
        description=(
            "One of: send_email, reply_email, delete_email, archive_email, "
            "cancel_subscription, create_calendar_event, modify_calendar_event, "
            "cancel_calendar_event, review_manually. Null if nothing to do."
        ),
    )
    action_label: str | None = Field(default=None, description="Button text, user's language")
    time_sensitive_until: datetime | None = Field(
        default=None, description="After this moment the item is stale"
    )


class ConversationAnswer(BaseModel):
    """Structured output of the conversational agent."""

    answer: str = Field(description="The reply, in the user's language")
    highlights: list[str] = Field(
        default_factory=list, description="Key points, each one short line, user's language"
    )
    referenced_ids: list[str] = Field(
        default_factory=list, description="Ids of items the answer relies on"
    )


# --------------------------------------------------------------------------
# Persisted records (API shapes)
# --------------------------------------------------------------------------


class SourceRef(BaseModel):
    kind: SourceKind
    id: str
    label: str
    occurred_at: datetime | None = None
    provider_url: str | None = None


class EmailSignalOut(BaseModel):
    id: str
    message_id: str
    thread_id: str | None
    sender: str
    sender_name: str | None
    subject: str
    received_at: datetime
    category: Category
    disposition: Disposition
    importance: int
    confidence: int
    detected_language: str
    title: str
    summary: str
    is_automated_sender: bool
    injection_risk: int = 0
    injection_detected: bool = False
    created_at: datetime


class SubscriptionOut(BaseModel):
    id: str
    entity_key: str
    name: str
    vendor: str | None
    current_amount: float | None
    currency: str
    billing_period: str
    next_renewal: datetime | None
    first_seen: datetime
    last_seen: datetime
    price_history: list[dict[str, Any]] = Field(default_factory=list)
    active: bool = True


class ImportantChangeOut(BaseModel):
    id: str
    change_type: ChangeType
    entity_key: str
    entity_name: str
    headline: str
    previous_value: str | None
    new_value: str | None
    delta: str | None
    delta_amount: float | None
    annualized_impact: float | None
    significance: int
    evidence: list[str]
    sources: list[SourceRef]
    occurs_at: datetime | None
    detected_at: datetime
    language: str


class ProposedActionOut(BaseModel):
    id: str
    action_type: str
    label: str
    description: str
    status: ActionStatus
    requires_confirmation: bool
    is_irreversible: bool
    is_externally_visible: bool
    payload: dict[str, Any] = Field(default_factory=dict)
    result: str | None = None
    created_at: datetime
    resolved_at: datetime | None = None


class AttentionItemOut(BaseModel):
    id: str
    status: AttentionStatus
    priority: Priority
    score: int
    category: Category
    title: str
    what_happened: str
    why_it_matters: str
    recommendation: str
    reasoning: str
    language: str
    change: ImportantChangeOut | None = None
    sources: list[SourceRef] = Field(default_factory=list)
    actions: list[ProposedActionOut] = Field(default_factory=list)
    security_flag: dict[str, Any] | None = None
    agent_runs: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    time_sensitive_until: datetime | None = None


class TimelineEventOut(BaseModel):
    id: str
    occurs_at: datetime
    kind: str
    title: str
    subtitle: str | None
    detail: str | None
    entity_key: str | None
    category: Category
    priority: Priority
    is_all_day: bool = False
    sources: list[SourceRef] = Field(default_factory=list)
    related_ids: list[str] = Field(default_factory=list)
    attention_item_id: str | None = None
    language: str


class AgentRunOut(BaseModel):
    id: str
    agent: str
    model_id: str
    trace_id: str
    duration_ms: int
    input_tokens: int
    output_tokens: int
    cycles: int
    tool_calls: list[dict[str, Any]]
    stop_reason: str | None
    error: str | None
    decision_summary: str | None
    created_at: datetime


class PulseResult(BaseModel):
    """Everything one autonomous background run produced."""

    trace_id: str
    started_at: datetime
    finished_at: datetime
    duration_ms: int
    messages_seen: int
    messages_analyzed: int
    events_seen: int
    changes_detected: int
    items_surfaced: int
    items_handled: int
    degraded_sources: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    attention_saved: int = 0


class UserPreferenceOut(BaseModel):
    language: str
    sensitivity: Literal["high", "balanced", "low"] = "balanced"
    quiet_hours_start: int | None = None
    quiet_hours_end: int | None = None
    store_content: bool = False
    retention_days: int = 180
    onboarded: bool = False
    data_mode: Literal["demo", "live"] = "demo"


class IntegrationOut(BaseModel):
    provider: Literal["gmail", "google_calendar"]
    connected: bool
    status: Literal["connected", "disconnected", "expired", "not_configured", "demo"]
    account_email: str | None = None
    scopes: list[str] = Field(default_factory=list)
    last_sync_at: datetime | None = None
    error: str | None = None
