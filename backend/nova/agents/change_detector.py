"""Change Detector — the agent that remembers.

This is the agent that makes NOVA more than a summariser. Reading one email and
saying "Adobe charges $59" is trivial. Knowing that it used to charge $49, that
this is the same subscription despite a different sender address, and that the
difference is $120 a year, requires memory and comparison.

The agent is given a deterministic diff computed by the store — it does not have
to *find* the change — and its job is to judge whether that difference is
meaningful and explain it in the user's language. Numbers come from the
`calculate_price_impact` tool, never from the model's own arithmetic.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from nova.agents.base import AgentOutcome, run_structured
from nova.core.i18n import language_directive
from nova.core.logging import get_logger
from nova.domain.schemas import DetectedChange, ExtractedEntity
from nova.tools.memory_tools import COMPARISON_TOOLS

logger = get_logger("nova.agents.detector")

SYSTEM_PROMPT = """\
You are NOVA's Change Detector. You decide whether something a user cares about
has actually changed, and you explain it so it is immediately obvious.

You are given: a thing NOVA already remembered, what a new message says about it,
and a precomputed diff of exactly which fields differ. The comparison work is
done — your job is judgement and explanation.

RULES:
1. Use the `calculate_price_impact` tool for every monetary change. Never do the
   arithmetic yourself. The numbers NOVA shows a user must be exact.
2. Use `recall_entity` if you need more history than you were given.
3. Use `check_time_conflict` when a date or time moved, so you know whether the
   new time collides with something already scheduled.
4. `evidence` must be plain factual lines a user could verify against their own
   mail — "Previous renewal on 16 July was $49", "New notice says $59 from
   1 September". No speculation, no restating your reasoning.
5. `significance` (0-100) is how much this deserves a human's attention:
   - a price rise of a few percent on a small subscription: 25-40
   - a meaningful recurring cost increase: 55-75
   - a meeting or flight time moving, a new hard deadline: 60-85
   - a cancellation, a failed payment, a large unexpected charge: 80+
   A renewal at exactly the same price is not a change. Say so with a low score.
6. `headline` is one line a person reads in under two seconds, in their language.
   Prefer concrete shape: "Adobe went from $49 to $59 a month".

Write every human-facing field in the requested output language, but never
translate brand names, flight numbers or booking references.
"""


def detect_change(
    *,
    entity_snapshot: dict[str, Any],
    diff: dict[str, Any],
    new_entity: ExtractedEntity,
    message_summary: str,
    received_at: datetime,
    language: str = "en",
    timezone: str = "UTC",
) -> AgentOutcome[DetectedChange]:
    """Judge and explain a difference the store already computed."""
    prompt = f"""\
{language_directive(language)}

USER TIMEZONE: {timezone}
Timestamps below are UTC. Express any time you show the user as their local
wall-clock time in {timezone}.

WHAT NOVA ALREADY REMEMBERED about this thing:
{json.dumps(entity_snapshot, ensure_ascii=False, indent=2, default=str)}

WHAT THE NEW MESSAGE SAYS:
{json.dumps(new_entity.model_dump(mode="json"), ensure_ascii=False, indent=2, default=str)}

Summary of that message: {message_summary}
Message received: {received_at.isoformat()}

EXACTLY WHICH FIELDS DIFFER (computed deterministically, this is authoritative):
{json.dumps(diff, ensure_ascii=False, indent=2, default=str)}

Decide what kind of change this is, how much it matters, and explain it.
If a monetary amount changed, call calculate_price_impact first and use its
figures verbatim.
"""

    return run_structured(
        name="change_detector",
        system_prompt=SYSTEM_PROMPT,
        prompt=prompt,
        output_model=DetectedChange,
        tools=COMPARISON_TOOLS,
        max_tokens=2000,
    )
