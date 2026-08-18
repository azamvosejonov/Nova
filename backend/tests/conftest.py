"""Test fixtures.

Every test runs against the local deterministic reasoner, never Bedrock. A test
suite that calls a paid model is slow, costs money on every run, and gives you
assertions that can fail for reasons unrelated to your code. The orchestration,
matching, planning, permission and API logic under test is NOVA's own — and it
is exercised through the real Strands event loop either way.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Iterator

import pytest

os.environ.setdefault("NOVA_MODEL_PROVIDER", "local")
os.environ.setdefault("NOVA_SECRET_KEY", "test-only-key-not-a-real-secret")
os.environ.setdefault("NOVA_LOG_LEVEL", "WARNING")


@pytest.fixture(scope="session", autouse=True)
def _isolated_database() -> Iterator[None]:
    """Point NOVA at a throwaway database for the whole session."""
    tmpdir = tempfile.mkdtemp(prefix="nova-tests-")
    os.environ["NOVA_SQLITE_PATH"] = str(Path(tmpdir) / "test.db")

    from nova.core.config import get_settings
    from nova.store.db import init_db, reset_engine

    get_settings.cache_clear()
    reset_engine()
    init_db()
    yield
    reset_engine()


@pytest.fixture
def session() -> Iterator["Session"]:  # noqa: F821
    """A clean, isolated database session per test."""
    from nova.store.db import session_scope
    from nova.store import repo

    with session_scope() as db:
        user_id = f"test{os.urandom(8).hex()}"
        repo.ensure_user(db, user_id)
        db.user_id = user_id  # type: ignore[attr-defined]
        yield db


@pytest.fixture
def user_id(session) -> str:  # noqa: ANN001
    return session.user_id


@pytest.fixture
def bound(session, user_id):  # noqa: ANN001
    """Bind the agent tool context, as the orchestrator does at runtime."""
    from nova.tools.context import tool_context

    with tool_context(session, user_id, "en", True) as ctx:
        yield ctx


@pytest.fixture
def client() -> Iterator["TestClient"]:  # noqa: F821
    from fastapi.testclient import TestClient

    from nova.api.app import create_app

    with TestClient(create_app()) as test_client:
        yield test_client
