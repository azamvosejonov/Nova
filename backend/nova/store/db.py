"""Database session management and credential encryption at rest."""

from __future__ import annotations

import base64
import hashlib
from contextlib import contextmanager
from typing import Iterator

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from nova.core.config import get_settings
from nova.core.logging import get_logger
from nova.store.models import Base

logger = get_logger("nova.store")

_engine: Engine | None = None
_SessionFactory: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        settings = get_settings()
        url = f"sqlite:///{settings.sqlite_path}"
        _engine = create_engine(
            url,
            future=True,
            echo=False,
            connect_args={"check_same_thread": False, "timeout": 30},
        )

        @event.listens_for(_engine, "connect")
        def _set_sqlite_pragma(dbapi_conn, _record):  # noqa: ANN001
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.close()

    return _engine


def get_session_factory() -> sessionmaker[Session]:
    global _SessionFactory
    if _SessionFactory is None:
        _SessionFactory = sessionmaker(bind=get_engine(), expire_on_commit=False, future=True)
    return _SessionFactory


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope. Commits on success, rolls back on any exception."""
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db() -> None:
    Base.metadata.create_all(get_engine())
    logger.info("database ready at %s", get_settings().sqlite_path)


def reset_engine() -> None:
    """Drop cached engine/session factory. Used by tests."""
    global _engine, _SessionFactory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionFactory = None


# --------------------------------------------------------------------------
# Credential encryption
# --------------------------------------------------------------------------


def _fernet() -> Fernet:
    """Derive a symmetric key from the configured secret.

    In AWS the recommended path is to hold the OAuth client in Secrets Manager
    and this secret in SSM/Secrets Manager too — the key never lives in source.
    """
    secret = get_settings().secret_key.encode()
    digest = hashlib.sha256(b"nova.token.v1|" + secret).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt_secret(ciphertext: str) -> str | None:
    """Return None rather than raising when the key has rotated."""
    try:
        return _fernet().decrypt(ciphertext.encode()).decode()
    except (InvalidToken, ValueError):
        logger.warning("stored credential could not be decrypted (key rotated?)")
        return None
