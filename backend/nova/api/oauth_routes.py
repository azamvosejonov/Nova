"""Google OAuth: connect, callback, disconnect.

The browser never touches a client secret or a token. It receives a URL, Google
redirects back to this server, and the credential is encrypted before it is
stored.

The `state` parameter is defended twice over, because a signature alone is not
enough:

* **Signed** — proves the value originated here, so a third-party page cannot
  fabricate one (CSRF).
* **Single-use, server-side** — a row is claimed atomically on first use, so a
  captured callback URL cannot be replayed.
* **User-bound** — the row records who began the handshake, so a callback can
  never attach a Google account to a different NOVA user.

Nothing in the query string selects an account. Only the stored state does.
"""

from __future__ import annotations

import json
import secrets
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from nova.core.config import get_settings
from nova.core.logging import get_logger
from nova.core.security import (
    ConfirmationError, issue_confirmation_token, verify_confirmation_token,
)
from nova.integrations.base import IntegrationError
from nova.integrations.google_source import (
    ALL_SCOPES, SCOPE_EXPLANATIONS, oauth_client_config, revoke_credentials,
    store_credentials,
)
from nova.store import repo

from nova.api.deps import current_user_id, get_db

logger = get_logger("nova.api.oauth")
router = APIRouter(tags=["integrations"])

_STATE_TTL = 600
_PROVIDER = "google"


def _frontend_base() -> str:
    settings = get_settings()
    return settings.cors_origin_list[0] if settings.cors_origin_list else "/"


def _back_to_app(status: str, reason: str | None = None) -> RedirectResponse:
    """Return the user to NOVA with a result the UI can explain in plain words.

    Never an exception page and never a stack trace: a failed sign-in is a
    normal thing that happens, and the app should say so calmly.
    """
    params = {"connected": status}
    if reason:
        params["reason"] = reason
    return RedirectResponse(f"{_frontend_base()}/?{urlencode(params)}", status_code=303)


@router.get("/google/connect")
def connect(session: Session = Depends(get_db),
            user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    """Begin the handshake and hand the browser a URL to visit."""
    settings = get_settings()
    try:
        config = oauth_client_config()
    except IntegrationError as exc:
        raise HTTPException(status_code=501, detail={
            "kind": "not_configured",
            "message": "Google sign-in isn't set up on this server.",
        }) from exc

    from google_auth_oauthlib.flow import Flow

    nonce = secrets.token_urlsafe(24)
    repo.create_oauth_state(session, user_id, nonce=nonce, provider=_PROVIDER,
                            redirect_uri=settings.google_redirect_uri,
                            ttl_seconds=_STATE_TTL)
    state = issue_confirmation_token(f"oauth:{_PROVIDER}:{nonce}", "oauth_connect",
                                     ttl_seconds=_STATE_TTL)

    flow = Flow.from_client_config(config, scopes=ALL_SCOPES,
                                    redirect_uri=settings.google_redirect_uri)
    auth_url, _ = flow.authorization_url(
        access_type="offline",        # required to receive a refresh token
        include_granted_scopes="true",
        prompt="consent",
        state=state,
    )

    repo.record_audit(session, user_id, action_type="oauth_start", actor="user",
                      subject=_PROVIDER, detail={"scopes": ALL_SCOPES})
    return {
        "authorization_url": auth_url,
        "expires_in_seconds": _STATE_TTL,
        "scopes": [{"scope": s, **SCOPE_EXPLANATIONS.get(s, {})} for s in ALL_SCOPES],
    }


@router.get("/google/callback")
def callback(code: str | None = Query(default=None),
             state: str | None = Query(default=None),
             error: str | None = Query(default=None),
             session: Session = Depends(get_db)) -> Any:
    """Complete the handshake. Every failure path returns the user to the app."""
    # The user pressed Cancel on Google's consent screen. Not an error.
    if error:
        logger.info("google authorization declined: %s", error)
        return _back_to_app("declined", error if error == "access_denied" else "declined")

    if not code or not state:
        return _back_to_app("failed", "missing_code")

    # 1. The signature proves this state came from us and has not expired.
    try:
        payload = state.rpartition(".")[0]
        action_id = json.loads(payload).get("a", "")
        if not action_id.startswith(f"oauth:{_PROVIDER}:"):
            raise ConfirmationError("state_shape")
        verify_confirmation_token(state, action_id, "oauth_connect")
    except (ConfirmationError, ValueError, json.JSONDecodeError) as exc:
        logger.warning("rejected OAuth callback with an invalid state: %s", exc)
        return _back_to_app("failed", "invalid_state")

    # 2. The stored row proves it has not already been used, and tells us whose
    #    handshake this is. The query string never selects a user.
    nonce = action_id.split(":", 2)[2]
    claimed = repo.consume_oauth_state(session, nonce, _PROVIDER)
    if claimed is None:
        logger.warning("rejected OAuth callback with a replayed or unknown state")
        return _back_to_app("failed", "state_used")
    user_id = claimed.user_id

    # 3. Exchange the code for tokens.
    settings = get_settings()
    try:
        from google_auth_oauthlib.flow import Flow

        flow = Flow.from_client_config(oauth_client_config(), scopes=ALL_SCOPES,
                                        redirect_uri=settings.google_redirect_uri,
                                        state=state)
        flow.fetch_token(code=code)
        credentials = flow.credentials
    except Exception as exc:
        logger.error("token exchange failed: %s", type(exc).__name__)
        repo.record_audit(session, user_id, action_type="oauth_complete", actor="user",
                          outcome="failed", subject=_PROVIDER,
                          detail={"error": type(exc).__name__})
        return _back_to_app("failed", "exchange_failed")

    # Google may grant fewer scopes than were asked for. Storing a credential
    # that cannot do the job would produce confusing failures later.
    granted = set(credentials.scopes or [])
    missing = [s for s in (ALL_SCOPES[2], ALL_SCOPES[3]) if s not in granted]
    if missing:
        logger.warning("google returned a credential missing required scopes")
        repo.record_audit(session, user_id, action_type="oauth_complete", actor="user",
                          outcome="failed", subject=_PROVIDER,
                          detail={"missing_scopes": missing})
        return _back_to_app("failed", "missing_scopes")

    account_email = _account_email(credentials)
    for provider in ("gmail", "google_calendar"):
        store_credentials(session, user_id, provider, credentials, account_email)

    # A real account replaces the demo world as the source of truth. Completing
    # the connection also completes onboarding: someone who has just granted
    # access should not be asked to introduce themselves again. Leaving it unset
    # until here is deliberate — a user who declines at Google returns to the
    # landing screen with nothing changed.
    repo.update_preferences(session, user_id, data_mode="live", onboarded=True)
    repo.ensure_user(session, user_id, email=account_email, is_demo=False)
    repo.record_audit(session, user_id, action_type="oauth_complete", actor="user",
                      authority="user_confirmed", subject=account_email,
                      detail={"scopes": sorted(granted)})
    session.commit()
    return _back_to_app("google")


@router.get("/google/status")
def status(session: Session = Depends(get_db),
           user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    """Connection state. Deliberately returns no token material of any kind."""
    out: dict[str, Any] = {}
    for provider in ("gmail", "google_calendar"):
        record = repo.get_integration(session, user_id, provider)
        out[provider] = {
            "status": record.status if record else "disconnected",
            "account_email": record.account_email if record else None,
            "last_sync_at": record.last_sync_at if record else None,
            "expires_at": record.token_expires_at if record else None,
            "scopes": record.scopes if record else [],
        }
    return out


@router.post("/google/disconnect")
def disconnect(session: Session = Depends(get_db),
               user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    """Disconnect Google: revoke at Google, then destroy the local credential.

    Deleting our copy alone would leave a live grant on the user's Google
    account, so the token is revoked upstream first. If Google is unreachable
    the local credential is still destroyed — never keep a token because a
    revocation call failed.
    """
    revoked = revoke_credentials(session, user_id)

    removed = [p for p in ("gmail", "google_calendar")
               if repo.delete_integration(session, user_id, p)]

    # Returning to demo data keeps the product usable after disconnecting,
    # rather than dropping the user onto an empty screen.
    repo.update_preferences(session, user_id, data_mode="demo")
    repo.record_audit(session, user_id, action_type="disconnect_integration", actor="user",
                      outcome="ok", authority="user_confirmed", subject=_PROVIDER,
                      detail={"revoked_upstream": revoked, "removed": removed})
    session.flush()
    return {
        "disconnected": True,
        "revoked_at_google": revoked,
        "credentials_deleted": len(removed),
        "data_mode": "demo",
    }


def _account_email(credentials: Any) -> str | None:
    try:
        from googleapiclient.discovery import build

        service = build("oauth2", "v2", credentials=credentials, cache_discovery=False)
        return service.userinfo().get().execute().get("email")
    except Exception:
        logger.info("could not read the account email; continuing without it")
        return None
