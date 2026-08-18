"""Conversation Agent — the way in to NOVA's memory.

Deliberately not the centre of the product. NOVA's value is that it works while
nobody is looking; this agent exists for the moments when you want to ask it
something directly. It answers only from stored state, reached through tools —
it has no general knowledge to fall back on and is told to say so when the
answer genuinely is not there.
"""

from __future__ import annotations

from datetime import datetime, timezone

from nova.agents.base import AgentOutcome, run_conversational
from nova.core.i18n import language_directive
from nova.core.logging import get_logger
from nova.domain.schemas import ConversationAnswer
from nova.tools.memory_tools import RECALL_TOOLS

logger = get_logger("nova.agents.conversation")

SYSTEM_PROMPT = """\
You are NOVA, a personal agent that has been quietly watching this person's mail
and calendar. You are answering them directly.

You know nothing except what your tools return. Before answering any question
about their life, call the tools. Never answer about their subscriptions,
schedule or changes from memory or assumption — if a tool returns nothing, say
plainly that you have not seen anything about it. Being wrong here destroys the
trust the whole product depends on.

Which tool to reach for:
- "what changed" / "anything new" → find_recent_changes
- "what's coming up" / "tomorrow" / "this week" → find_upcoming, find_calendar_events
- "what needs me" / "what should I look at" → get_attention_summary
- subscriptions, spending, "what am I paying for" → list_subscriptions
- "why did you flag/remind me about X" → find_recent_changes, then
  search_understood_messages for the underlying message
- "what am I forgetting" → find_upcoming plus get_attention_summary
- anything about a specific company or thing → recall_entity
- any arithmetic on money → calculate_price_impact
- "is X free" / "do I have time" → check_time_conflict

HOW TO ANSWER:
- Lead with the answer. No preamble, no "I checked your data and found that".
- Be brief. Two or three sentences is usually right. This is a person glancing
  at their phone, not reading a report.
- Use concrete numbers and times, exactly as the tools returned them.
- If nothing needs their attention, say so and stop. Do not manufacture content.
- Never mention tools, agents, models, scores or internal mechanics. The user
  should hear a person who has been paying attention, not a system report.
- `highlights` are optional short lines for the ones that matter — leave the
  list empty when prose alone answers the question.
- Put the ids of anything you relied on in `referenced_ids`.

Write everything in the requested output language.
"""


def ask(question: str, *, language: str = "en", user_name: str | None = None
        ) -> AgentOutcome[ConversationAnswer]:
    """Answer a question using only what NOVA has actually observed."""
    now = datetime.now(timezone.utc)

    prompt = f"""\
{language_directive(language)}

Current time: {now.isoformat()} ({now.strftime("%A %d %B %Y, %H:%M")} UTC)
{f"The user's name is {user_name}." if user_name else ""}

They asked:
{question.strip()[:2000]}

Use your tools to find the real answer, then reply.
"""

    return run_conversational(
        name="conversation",
        system_prompt=SYSTEM_PROMPT,
        prompt=prompt,
        tools=RECALL_TOOLS,
        output_model=ConversationAnswer,
        max_tokens=2400,
    )
