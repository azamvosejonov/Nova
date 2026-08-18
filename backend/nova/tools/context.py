"""Request-scoped binding for agent tools.

Strands tools are plain functions, so they need a way to reach the current
user's data without taking a session argument the model would have to invent.
A context variable gives each agent run a scoped, read-only handle — and means
a tool can never be tricked into operating on a different user's data, because
the model never supplies the user id.
"""

from __future__ import annotations

import contextvars
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator

from sqlalchemy.orm import Session


@dataclass(frozen=True)
class ToolContext:
    session: Session
    user_id: str
    language: str
    is_demo: bool = True


_ctx: contextvars.ContextVar[ToolContext | None] = contextvars.ContextVar(
    "nova_tool_context", default=None)


class ToolContextMissing(RuntimeError):
    pass


@contextmanager
def tool_context(session: Session, user_id: str, language: str,
                 is_demo: bool = True) -> Iterator[ToolContext]:
    ctx = ToolContext(session=session, user_id=user_id, language=language, is_demo=is_demo)
    token = _ctx.set(ctx)
    try:
        yield ctx
    finally:
        _ctx.reset(token)


def current_context() -> ToolContext:
    ctx = _ctx.get()
    if ctx is None:
        raise ToolContextMissing("agent tool called outside of a bound NOVA context")
    return ctx
