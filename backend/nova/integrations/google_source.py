"""Real Gmail and Google Calendar access.

Production-shaped, and honest about it: this code path is fully implemented but
cannot be exercised without a Google Cloud OAuth client, which is a human step
(see the README). When credentials are absent NOVA runs the demo sources through
the identical interface rather than pretending this is connected.

Security posture:
* Read-only scopes by default. Write scopes are requested only for the calendar,
  and only because moving an event is an action the user explicitly confirms.
* Refresh tokens are encrypted at rest (`store.db.encrypt_secret`) and are never
  returned by any API route or written to a log.
* NOVA fetches metadata and body text, extracts what it needs, and by default
  never persists the body.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from nova.core.config import get_settings
from nova.core.logging import get_logger
from nova.domain.schemas import RawCalendarEvent, RawMessage
from nova.integrations.base import CalendarSource, IntegrationError, MailSource, SourceStatus
from nova.store import repo
from nova.store.db import decrypt_secret, encrypt_secret

logger = get_logger("nova.integrations.google")

GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
CALENDAR_SCOPES = [
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/calendar.events",
]
USERINFO_SCOPES = ["openid", "https://www.googleapis.com/auth/userinfo.email"]
ALL_SCOPES = USERINFO_SCOPES + GMAIL_SCOPES + CALENDAR_SCOPES

#: Least privilege, stated in words the user can check against the consent
#: screen. Gmail is read-only: NOVA never asks for permission to send or delete.
#: Calendar write access is requested only because moving an event is an action
#: the user explicitly confirms, one event at a time.
SCOPE_EXPLANATIONS: dict[str, dict[str, str]] = {
    "openid": {
        "label": "Sign in", "detail": "Confirms which Google account this is."},
    "https://www.googleapis.com/auth/userinfo.email": {
        "label": "Your email address", "detail": "Shown so you know which account is connected."},
    "https://www.googleapis.com/auth/gmail.readonly": {
        "label": "Read your email",
        "detail": "To spot changes that matter. NOVA cannot send, delete or archive."},
    "https://www.googleapis.com/auth/calendar.readonly": {
        "label": "Read your calendar",
        "detail": "To connect events to your messages and notice clashes."},
    "https://www.googleapis.com/auth/calendar.events": {
        "label": "Change calendar events",
        "detail": "Only for a specific event, and only after you confirm it."},
}

GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"


def revoke_credentials(session: Session, user_id: str) -> bool:
    """Revoke the grant at Google before deleting the local copy.

    Deleting our token alone would leave a live grant on the user's Google
    account, which is not what "disconnect" means to anybody. Returns whether
    Google confirmed the revocation; the caller deletes locally either way.
    """
    import httpx

    for provider in ("gmail", "google_calendar"):
        integration = repo.get_integration(session, user_id, provider)
        if integration is None or not integration.token_blob:
            continue
        raw = decrypt_secret(integration.token_blob)
        if raw is None:
            continue
        data = json.loads(raw)
        # The refresh token revokes the whole grant; the access token only
        # revokes itself.
        token = data.get("refresh_token") or data.get("token")
        if not token:
            continue
        try:
            response = httpx.post(GOOGLE_REVOKE_URL, data={"token": token},
                                   timeout=10.0)
            # 400 means Google already considers it invalid, which is the state
            # we wanted anyway.
            if response.status_code in (200, 400):
                logger.info("google grant revoked upstream")
                return True
            logger.warning("google revocation returned %s", response.status_code)
        except Exception as exc:
            logger.warning("could not reach Google to revoke: %s", type(exc).__name__)
        return False
    return False


def oauth_client_config() -> dict[str, Any]:
    """The OAuth client, from a file, Secrets Manager, or the environment.

    Whichever source is used, the secret is read at runtime and never logged,
    returned by an API route, or written into an image layer.
    """
    settings = get_settings()

    if settings.google_client_file:
        path = Path(settings.google_client_file)
        if not path.is_file():
            raise IntegrationError(f"OAuth client file not found: {path}",
                                    provider="google", kind="not_configured",
                                    recoverable=False)
        raw = json.loads(path.read_text(encoding="utf-8"))
        # Google emits either a "web" or an "installed" wrapper.
        client = raw.get("web") or raw.get("installed")
        if not client:
            raise IntegrationError("OAuth client file has no 'web' or 'installed' block",
                                    provider="google", kind="not_configured",
                                    recoverable=False)
        # The redirect URI must match what is registered in Google Cloud
        # Console exactly, so honour the file's list when ours is absent.
        client.setdefault("redirect_uris", [settings.google_redirect_uri])
        return {"web": client}

    if settings.google_oauth_secret_id:
        try:
            import boto3

            client = boto3.client("secretsmanager", region_name=settings.aws_region)
            secret = client.get_secret_value(SecretId=settings.google_oauth_secret_id)
            return json.loads(secret["SecretString"])
        except Exception as exc:
            logger.error("could not read Google OAuth client from Secrets Manager: %s",
                         type(exc).__name__)
            raise IntegrationError("OAuth client unavailable", provider="google",
                                    kind="not_configured", recoverable=False) from exc

    if not settings.google_oauth_configured:
        raise IntegrationError("Google OAuth is not configured", provider="google",
                                kind="not_configured", recoverable=False)

    return {
        "web": {
            "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [settings.google_redirect_uri],
        }
    }


def store_credentials(session: Session, user_id: str, provider: str,
                      credentials: Any, account_email: str | None) -> None:
    """Persist a credential, encrypted, never in plaintext."""
    blob = encrypt_secret(json.dumps({
        "token": credentials.token,
        "refresh_token": credentials.refresh_token,
        "token_uri": credentials.token_uri,
        "scopes": list(credentials.scopes or []),
    }))
    repo.upsert_integration(
        session, user_id, provider,
        status="connected", account_email=account_email,
        scopes=list(credentials.scopes or []), token_blob=blob,
        token_expires_at=credentials.expiry.replace(tzinfo=timezone.utc)
        if credentials.expiry else None,
        last_error=None,
    )


def load_credentials(session: Session, user_id: str, integration: Any) -> Any:
    """Rebuild a Google credential, refreshing it if it has expired."""
    from google.auth.transport.requests import Request as GoogleRequest
    from google.oauth2.credentials import Credentials

    if not integration.token_blob:
        raise IntegrationError("No stored credential", provider=integration.provider,
                                kind="auth_expired")
    raw = decrypt_secret(integration.token_blob)
    if raw is None:
        repo.upsert_integration(session, user_id, integration.provider,
                                 status="expired", last_error="credential_unreadable")
        raise IntegrationError("Stored credential could not be read",
                                provider=integration.provider, kind="auth_expired")

    data = json.loads(raw)
    config = oauth_client_config()["web"]
    credentials = Credentials(
        token=data.get("token"),
        refresh_token=data.get("refresh_token"),
        token_uri=data.get("token_uri", "https://oauth2.googleapis.com/token"),
        client_id=config["client_id"],
        client_secret=config["client_secret"],
        scopes=data.get("scopes"),
    )

    if not credentials.valid:
        if not credentials.refresh_token:
            repo.upsert_integration(session, user_id, integration.provider,
                                     status="expired", last_error="no_refresh_token")
            raise IntegrationError("Access expired and cannot be refreshed",
                                    provider=integration.provider, kind="auth_expired")
        try:
            credentials.refresh(GoogleRequest())
            store_credentials(session, user_id, integration.provider, credentials,
                              integration.account_email)
        except Exception as exc:
            repo.upsert_integration(session, user_id, integration.provider,
                                     status="expired", last_error=type(exc).__name__)
            raise IntegrationError("Could not refresh access",
                                    provider=integration.provider,
                                    kind="auth_expired") from exc
    return credentials


def _build(service: str, version: str, credentials: Any) -> Any:
    from googleapiclient.discovery import build

    return build(service, version, credentials=credentials, cache_discovery=False)


# --------------------------------------------------------------------------
# Gmail
# --------------------------------------------------------------------------


class GmailSource(MailSource):
    provider = "gmail"

    def __init__(self, *, session: Session, user_id: str, integration: Any) -> None:
        self.session = session
        self.user_id = user_id
        self.integration = integration

    def _service(self) -> Any:
        credentials = load_credentials(self.session, self.user_id, self.integration)
        return _build("gmail", "v1", credentials)

    def fetch_messages(self, *, since: datetime | None = None,
                       limit: int = 25) -> list[RawMessage]:
        from googleapiclient.errors import HttpError

        service = self._service()
        query_parts = ["-in:chats"]
        if since:
            query_parts.append(f"after:{int(since.timestamp())}")
        query = " ".join(query_parts)

        try:
            listing = service.users().messages().list(
                userId="me", q=query, maxResults=min(limit, 100)).execute()
        except HttpError as exc:
            raise self._translate(exc) from exc

        out: list[RawMessage] = []
        for stub in listing.get("messages", [])[:limit]:
            try:
                detail = service.users().messages().get(
                    userId="me", id=stub["id"], format="full").execute()
            except HttpError as exc:
                logger.warning("skipping message that failed to load: %s", exc.status_code)
                continue
            parsed = self._parse(detail)
            if parsed is not None:
                out.append(parsed)

        repo.upsert_integration(self.session, self.user_id, "gmail",
                                 last_sync_at=datetime.now(timezone.utc), last_error=None)
        return out

    @staticmethod
    def _parse(payload: dict[str, Any]) -> RawMessage | None:
        headers = {h["name"].lower(): h["value"]
                   for h in payload.get("payload", {}).get("headers", [])}
        sender_raw = headers.get("from", "")
        sender_name, _, address = sender_raw.rpartition("<")
        address = address.rstrip(">") or sender_raw

        received_ms = payload.get("internalDate")
        received = (datetime.fromtimestamp(int(received_ms) / 1000, tz=timezone.utc)
                    if received_ms else datetime.now(timezone.utc))

        return RawMessage(
            id=payload.get("id", ""),
            thread_id=payload.get("threadId"),
            sender=address.strip(),
            sender_name=sender_name.strip().strip('"') or None,
            recipient=headers.get("to"),
            subject=headers.get("subject", ""),
            body=GmailSource._extract_body(payload.get("payload", {})),
            received_at=received,
            labels=payload.get("labelIds", []),
            provider="gmail",
        )

    @staticmethod
    def _extract_body(part: dict[str, Any], depth: int = 0) -> str:
        """Prefer text/plain; fall back to stripped HTML."""
        if depth > 8:
            return ""
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")

        if data and mime == "text/plain":
            return GmailSource._decode(data)
        if data and mime == "text/html":
            import re

            html = GmailSource._decode(data)
            text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html,
                          flags=re.S | re.I)
            text = re.sub(r"<[^>]+>", " ", text)
            return re.sub(r"\s+", " ", text).strip()

        for child in part.get("parts", []) or []:
            found = GmailSource._extract_body(child, depth + 1)
            if found:
                return found
        return ""

    @staticmethod
    def _decode(data: str) -> str:
        try:
            return base64.urlsafe_b64decode(data + "==").decode("utf-8", "replace")
        except Exception:
            return ""

    def archive(self, message_id: str) -> None:
        """Remove INBOX. Reversible, and only ever after user confirmation."""
        from googleapiclient.errors import HttpError

        try:
            self._service().users().messages().modify(
                userId="me", id=message_id,
                body={"removeLabelIds": ["INBOX"]}).execute()
        except HttpError as exc:
            raise self._translate(exc) from exc

    def status(self) -> SourceStatus:
        return SourceStatus(provider="gmail",
                            connected=self.integration.status == "connected",
                            status=self.integration.status,
                            account_email=self.integration.account_email,
                            scopes=self.integration.scopes or [],
                            last_sync_at=self.integration.last_sync_at,
                            error=self.integration.last_error)

    def _translate(self, exc: Any) -> IntegrationError:
        status = getattr(exc, "status_code", None) or getattr(exc.resp, "status", 0)
        if status in (401, 403):
            repo.upsert_integration(self.session, self.user_id, "gmail",
                                     status="expired", last_error=f"http_{status}")
            return IntegrationError("Gmail access rejected", provider="gmail",
                                     kind="auth_expired")
        if status == 429:
            return IntegrationError("Gmail rate limited", provider="gmail",
                                     kind="rate_limited")
        return IntegrationError("Gmail unavailable", provider="gmail", kind="unavailable")


# --------------------------------------------------------------------------
# Google Calendar
# --------------------------------------------------------------------------


class GoogleCalendarSource(CalendarSource):
    provider = "google_calendar"

    def __init__(self, *, session: Session, user_id: str, integration: Any) -> None:
        self.session = session
        self.user_id = user_id
        self.integration = integration

    def _service(self) -> Any:
        credentials = load_credentials(self.session, self.user_id, self.integration)
        return _build("calendar", "v3", credentials)

    def fetch_events(self, *, start: datetime, end: datetime,
                     limit: int = 100) -> list[RawCalendarEvent]:
        from googleapiclient.errors import HttpError

        try:
            response = self._service().events().list(
                calendarId="primary",
                timeMin=start.isoformat(),
                timeMax=end.isoformat(),
                singleEvents=True,
                orderBy="startTime",
                maxResults=min(limit, 250),
            ).execute()
        except HttpError as exc:
            raise self._translate(exc) from exc

        out: list[RawCalendarEvent] = []
        for item in response.get("items", []):
            starts = _google_dt(item.get("start"))
            if starts is None:
                continue
            out.append(RawCalendarEvent(
                id=item.get("id", ""),
                title=item.get("summary", "(no title)"),
                description=item.get("description", "") or "",
                location=item.get("location"),
                starts_at=starts,
                ends_at=_google_dt(item.get("end")),
                attendees=[a.get("email", "") for a in item.get("attendees", [])
                           if a.get("email")],
                organizer=(item.get("organizer") or {}).get("email"),
                status=item.get("status", "confirmed"),
                provider="google",
            ))

        repo.upsert_integration(self.session, self.user_id, "google_calendar",
                                 last_sync_at=datetime.now(timezone.utc), last_error=None)
        return out

    def create_event(self, event: RawCalendarEvent) -> str:
        from googleapiclient.errors import HttpError

        body = {
            "summary": event.title,
            "description": event.description or "Added by NOVA.",
            "location": event.location,
            "start": {"dateTime": event.starts_at.isoformat()},
            "end": {"dateTime": (event.ends_at or
                                 event.starts_at + timedelta(hours=1)).isoformat()},
        }
        try:
            created = self._service().events().insert(
                calendarId="primary", body=body).execute()
        except HttpError as exc:
            raise self._translate(exc) from exc
        return created.get("id", "")

    def move_event(self, event_id: str, new_start: datetime,
                   new_end: datetime | None = None) -> None:
        from googleapiclient.errors import HttpError

        service = self._service()
        try:
            existing = service.events().get(calendarId="primary",
                                             eventId=event_id).execute()
            old_start = _google_dt(existing.get("start"))
            old_end = _google_dt(existing.get("end"))
            duration = (old_end - old_start) if old_start and old_end else timedelta(hours=1)
            service.events().patch(calendarId="primary", eventId=event_id, body={
                "start": {"dateTime": new_start.isoformat()},
                "end": {"dateTime": (new_end or new_start + duration).isoformat()},
            }).execute()
        except HttpError as exc:
            raise self._translate(exc) from exc

    def status(self) -> SourceStatus:
        return SourceStatus(provider="google_calendar",
                            connected=self.integration.status == "connected",
                            status=self.integration.status,
                            account_email=self.integration.account_email,
                            scopes=self.integration.scopes or [],
                            last_sync_at=self.integration.last_sync_at,
                            error=self.integration.last_error)

    def _translate(self, exc: Any) -> IntegrationError:
        status = getattr(exc, "status_code", None) or getattr(exc.resp, "status", 0)
        if status in (401, 403):
            repo.upsert_integration(self.session, self.user_id, "google_calendar",
                                     status="expired", last_error=f"http_{status}")
            return IntegrationError("Calendar access rejected",
                                     provider="google_calendar", kind="auth_expired")
        if status == 429:
            return IntegrationError("Calendar rate limited",
                                     provider="google_calendar", kind="rate_limited")
        return IntegrationError("Calendar unavailable", provider="google_calendar",
                                 kind="unavailable")


def _google_dt(node: dict[str, Any] | None) -> datetime | None:
    if not node:
        return None
    raw = node.get("dateTime") or node.get("date")
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
