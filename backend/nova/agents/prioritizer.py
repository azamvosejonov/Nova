"""Attention Prioritizer — the agent that decides to stay quiet.

Every other part of NOVA produces information. This is the only part that
withholds it, and it is the reason the product is worth using. Its default
answer is "no, don't interrupt them".

A deterministic score is computed first from things that are facts — money at
stake, how soon it happens, confidence, the user's chosen sensitivity — and the
agent adjusts within a bounded range around it. That keeps the decision stable
and auditable: the same situation does not get a different verdict on Tuesday.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from nova.agents.base import AgentOutcome, run_structured
from nova.core.i18n import language_directive
from nova.core.logging import get_logger
from nova.domain.schemas import AttentionDecision

logger = get_logger("nova.agents.prioritizer")

SYSTEM_PROMPT = """\
You are NOVA's Attention Prioritizer. You protect the user's attention.

NOVA's promise is that it stays quiet. Interrupting someone has a real cost, and
you are the only part of the system that pays it. Your default answer is
should_interrupt = false. Say true only when a person would be worse off for not
seeing this within the next day or so — money they did not agree to, a
commitment that moved, a deadline they could miss, something that needs a
decision only they can make.

Do NOT interrupt for: confirmations of things going as expected, receipts,
newsletters, marketing, a subscription renewing at its usual price, or an event
that is already correctly on the calendar and unchanged.

You are given a deterministic baseline score computed from facts. Stay within
±15 of it unless something is genuinely off — for example, the amount is small
but it is a payment failure, or the amount is large but it is an expected annual
renewal the user already knows about. If you move outside that band, your
`reasoning` must say why.

WRITE FOR A HUMAN, in the requested output language:
- title: a short noun phrase. "Adobe subscription increased", not "Alert:
  Your Adobe Creative Cloud subscription price has been increased".
- what_happened: the fact, plainly. Include the concrete numbers or times.
- why_it_matters: the consequence for this person. If it does not matter much,
  say that honestly.
- recommendation: what you would actually do. If nothing needs doing, say
  nothing needs doing.
- reasoning: the answer to "why am I seeing this?" — a short evidence trail
  referencing what NOVA compared. Never describe your own thought process or
  mention scores, agents, models or prompts. The user should read facts.

proposed_action: only when there is a concrete useful step. Use
create_calendar_event for a real dated event NOVA should hold, review_manually
when a human must look at it themselves, cancel_subscription only when the user
would plausibly want to stop paying. Null when nothing should happen.
"""


@dataclass
class ScoringInput:
    """The facts the deterministic baseline is computed from."""

    significance: int = 0
    importance: int = 0
    confidence: int = 100
    money_delta_annual: float | None = None
    occurs_at: datetime | None = None
    is_schedule_change: bool = False
    has_conflict: bool = False
    is_security_flagged: bool = False
    is_automated_sender: bool = False
    sensitivity: str = "balanced"


def compute_baseline_score(inp: ScoringInput) -> tuple[int, list[str]]:
    """Score attention from facts alone, with a trail of what drove it.

    Deterministic on purpose: it is testable, it does not drift between runs,
    and when a user asks why something was flagged there is a real answer.
    """
    factors: list[str] = []
    score = float(max(inp.significance, inp.importance * 0.6))
    factors.append(f"base {score:.0f} from significance/importance")

    # Money at stake, on an annual basis, compressed so nothing dominates.
    if inp.money_delta_annual:
        magnitude = abs(inp.money_delta_annual)
        if magnitude >= 1000:
            bump = 28
        elif magnitude >= 300:
            bump = 20
        elif magnitude >= 100:
            bump = 14
        elif magnitude >= 30:
            bump = 8
        else:
            bump = 3
        score += bump
        factors.append(f"+{bump} annual impact ≈ {magnitude:.0f}")

    # Proximity: something happening tomorrow beats something in three months.
    if inp.occurs_at:
        occurs = inp.occurs_at if inp.occurs_at.tzinfo else inp.occurs_at.replace(
            tzinfo=timezone.utc)
        hours = (occurs - datetime.now(timezone.utc)).total_seconds() / 3600
        if hours < 0:
            score -= 20
            factors.append("-20 already passed")
        elif hours <= 24:
            score += 22
            factors.append("+22 within 24 hours")
        elif hours <= 72:
            score += 14
            factors.append("+14 within 3 days")
        elif hours <= 24 * 7:
            score += 7
            factors.append("+7 within a week")
        elif hours > 24 * 60:
            score -= 8
            factors.append("-8 more than two months away")

    if inp.is_schedule_change:
        score += 10
        factors.append("+10 a commitment moved")
    if inp.has_conflict:
        score += 18
        factors.append("+18 collides with something already scheduled")
    if inp.is_security_flagged:
        score += 25
        factors.append("+25 message contained a manipulation attempt")
    if inp.is_automated_sender and not inp.money_delta_annual:
        score -= 6
        factors.append("-6 automated sender, nothing financial")

    # Confidence scales the whole thing: NOVA should not interrupt on a guess.
    confidence_factor = 0.55 + 0.45 * (max(0, min(100, inp.confidence)) / 100)
    score *= confidence_factor
    factors.append(f"×{confidence_factor:.2f} confidence {inp.confidence}")

    sensitivity_shift = {"high": 10, "balanced": 0, "low": -12}.get(inp.sensitivity, 0)
    if sensitivity_shift:
        score += sensitivity_shift
        factors.append(f"{sensitivity_shift:+d} user sensitivity '{inp.sensitivity}'")

    return max(0, min(100, int(round(score)))), factors


def prioritize(
    *,
    scoring: ScoringInput,
    context: dict[str, Any],
    language: str = "en",
    timezone: str = "UTC",
    threshold: int = 60,
) -> tuple[AgentOutcome[AttentionDecision], int, list[str]]:
    """Decide whether to interrupt. Returns the decision plus the baseline trail."""
    baseline, factors = compute_baseline_score(scoring)

    prompt = f"""\
{language_directive(language)}

USER TIMEZONE: {timezone}
Timestamps below are UTC. Any time you write for the user must be expressed as
their local wall-clock time in {timezone}.

SITUATION:
{json.dumps(context, ensure_ascii=False, indent=2, default=str)}

DETERMINISTIC BASELINE SCORE: {baseline}/100
How it was computed: {"; ".join(factors)}

The interrupt threshold for this user is {threshold}. Their notification
sensitivity is "{scoring.sensitivity}".

Decide whether this genuinely warrants interrupting them, set a final score
(stay within ±15 of {baseline} unless you explain otherwise), and write the card
they will read.
"""

    outcome = run_structured(
        name="attention_prioritizer",
        system_prompt=SYSTEM_PROMPT,
        prompt=prompt,
        output_model=AttentionDecision,
        max_tokens=1800,
    )

    if outcome.output is not None:
        # Guard the band in code as well as in the prompt, so a drifting model
        # cannot quietly turn NOVA into a notification firehose.
        drift = outcome.output.score - baseline
        if abs(drift) > 25:
            clamped = baseline + (25 if drift > 0 else -25)
            logger.info("clamping prioritizer score %s -> %s (baseline %s)",
                        outcome.output.score, clamped, baseline)
            outcome.output.score = max(0, min(100, clamped))
        # The interrupt flag must agree with the final score.
        outcome.output.should_interrupt = outcome.output.score >= threshold

    return outcome, baseline, factors
