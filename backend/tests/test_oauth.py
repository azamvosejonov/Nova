"""Google OAuth: the handshake, and every way it can be abused.

The token exchange itself belongs to Google, so it is stubbed. Everything NOVA
is actually responsible for — state integrity, single use, user binding, scope
minimalism, credential encryption, and disconnection — is exercised for real.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from nova.core.security import issue_confirmation_token
from nova.integrations.google_source import ALL_SCOPES, SCOPE_EXPLANATIONS
from nova.store import repo


class TestScopes:
    """Least privilege, checked rather than asserted in a comment."""

    def test_only_gmail_read_and_calendar_are_requested(self) -> None:
        assert set(ALL_SCOPES) == {
            "openid",
            "https://www.googleapis.com/auth/userinfo.email",
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/calendar.readonly",
            "https://www.googleapis.com/auth/calendar.events",
        }

    @pytest.mark.parametrize("forbidden", ["drive", "contacts", "photos", "youtube",
                                            "gmail.send", "gmail.modify", "spreadsheets"])
    def test_nothing_unrelated_is_requested(self, forbidden: str) -> None:
        assert forbidden not in " ".join(ALL_SCOPES)

    def test_gmail_is_read_only(self) -> None:
        """NOVA must be unable to send or delete mail even if it wanted to."""
        gmail = [s for s in ALL_SCOPES if "gmail" in s]
        assert gmail == ["https://www.googleapis.com/auth/gmail.readonly"]

    def test_every_scope_is_explained_to_the_user(self) -> None:
        for scope in ALL_SCOPES:
            assert SCOPE_EXPLANATIONS[scope]["label"]
            assert SCOPE_EXPLANATIONS[scope]["detail"]


class TestStateIsSingleUse:
    """A signature proves origin. Only a server-side record prevents replay."""

    def test_a_state_can_be_consumed_exactly_once(self, session, user_id) -> None:
        repo.create_oauth_state(session, user_id, nonce="n1", provider="google",
                                 redirect_uri="http://x/cb", ttl_seconds=600)
        assert repo.consume_oauth_state(session, "n1", "google") is not None
        assert repo.consume_oauth_state(session, "n1", "google") is None

    def test_an_unknown_nonce_is_rejected(self, session, user_id) -> None:
        assert repo.consume_oauth_state(session, "never-issued", "google") is None

    def test_an_expired_state_is_rejected(self, session, user_id) -> None:
        repo.create_oauth_state(session, user_id, nonce="old", provider="google",
                                 redirect_uri="http://x/cb", ttl_seconds=600)
        state = repo.pending_oauth_state(session, "old")
        state.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        session.flush()
        assert repo.consume_oauth_state(session, "old", "google") is None

    def test_a_state_carries_the_user_who_started_it(self, session, user_id) -> None:
        """This is what stops a callback attaching an account to someone else."""
        repo.create_oauth_state(session, user_id, nonce="n2", provider="google",
                                 redirect_uri="http://x/cb", ttl_seconds=600)
        assert repo.consume_oauth_state(session, "n2", "google").user_id == user_id

    def test_a_state_for_another_provider_does_not_match(self, session, user_id) -> None:
        repo.create_oauth_state(session, user_id, nonce="n3", provider="google",
                                 redirect_uri="http://x/cb", ttl_seconds=600)
        assert repo.consume_oauth_state(session, "n3", "microsoft") is None


class TestConnectEndpoint:
    def test_returns_a_real_google_url(self, client) -> None:
        body = client.get("/api/integrations/google/connect").json()
        assert body["authorization_url"].startswith(
            "https://accounts.google.com/o/oauth2/auth")

    def test_requests_offline_access_for_a_refresh_token(self, client) -> None:
        from urllib.parse import parse_qs, urlparse

        url = client.get("/api/integrations/google/connect").json()["authorization_url"]
        query = parse_qs(urlparse(url).query)
        assert query["access_type"] == ["offline"]
        assert query["prompt"] == ["consent"]

    def test_the_redirect_uri_is_exactly_what_is_configured(self, client) -> None:
        """Google compares this character for character."""
        from urllib.parse import parse_qs, urlparse

        from nova.core.config import get_settings

        url = client.get("/api/integrations/google/connect").json()["authorization_url"]
        query = parse_qs(urlparse(url).query)
        assert query["redirect_uri"] == [get_settings().google_redirect_uri]

    def test_each_call_issues_a_fresh_state(self, client) -> None:
        from urllib.parse import parse_qs, urlparse

        states = set()
        for _ in range(3):
            url = client.get("/api/integrations/google/connect").json()["authorization_url"]
            states.add(parse_qs(urlparse(url).query)["state"][0])
        assert len(states) == 3

    def test_the_consent_request_is_explained(self, client) -> None:
        body = client.get("/api/integrations/google/connect").json()
        assert len(body["scopes"]) == len(ALL_SCOPES)
        assert all(s.get("label") for s in body["scopes"])

    def test_no_secret_is_ever_returned_to_the_browser(self, client) -> None:
        raw = client.get("/api/integrations/google/connect").text
        assert "client_secret" not in raw
        assert "GOCSPX" not in raw  # Google's client-secret prefix


class TestCallbackRejections:
    """Every rejection returns the user to the app, never a stack trace."""

    def _get(self, client, **params):  # noqa: ANN001
        return client.get("/api/integrations/google/callback", params=params,
                          follow_redirects=False)

    def test_declining_consent_is_handled_gently(self, client) -> None:
        response = self._get(client, error="access_denied")
        assert response.status_code == 303
        assert "connected=declined" in response.headers["location"]

    def test_a_missing_code_is_rejected(self, client) -> None:
        response = self._get(client, state="anything")
        assert response.status_code == 303
        assert "connected=failed" in response.headers["location"]

    def test_a_forged_state_is_rejected(self, client) -> None:
        """An attacker-authored state must not pass the signature check."""
        forged = '{"a":"oauth:google:evil","t":"oauth_connect","e":9999999999}.deadbeef'
        response = self._get(client, code="x", state=forged)
        assert "connected=failed" in response.headers["location"]
        assert "invalid_state" in response.headers["location"]

    def test_a_state_signed_for_another_purpose_is_rejected(self, client) -> None:
        """A confirmation token must not double as an OAuth state."""
        wrong = issue_confirmation_token("oauth:google:abc", "delete_email")
        response = self._get(client, code="x", state=wrong)
        assert "invalid_state" in response.headers["location"]

    def test_an_expired_state_is_rejected(self, client) -> None:
        expired = issue_confirmation_token("oauth:google:abc", "oauth_connect",
                                            ttl_seconds=-1)
        response = self._get(client, code="x", state=expired)
        assert "invalid_state" in response.headers["location"]

    def test_a_validly_signed_but_unissued_state_is_rejected(self, client) -> None:
        """Signature alone is not authorisation — there must be a stored row."""
        orphan = issue_confirmation_token("oauth:google:never-stored", "oauth_connect")
        response = self._get(client, code="x", state=orphan)
        assert "state_used" in response.headers["location"]

    def test_a_replayed_callback_is_rejected(self, client, monkeypatch) -> None:
        """The core attack: capture a successful callback URL and reuse it."""
        from urllib.parse import parse_qs, urlparse

        _stub_google(monkeypatch)
        url = client.get("/api/integrations/google/connect").json()["authorization_url"]
        state = parse_qs(urlparse(url).query)["state"][0]

        first = self._get(client, code="good", state=state)
        assert "connected=google" in first.headers["location"]

        second = self._get(client, code="good", state=state)
        assert "state_used" in second.headers["location"]


class TestCallbackSuccess:
    def test_a_credential_is_stored_encrypted(self, client, monkeypatch) -> None:
        from urllib.parse import parse_qs, urlparse

        from nova.store.db import session_scope

        _stub_google(monkeypatch)
        url = client.get("/api/integrations/google/connect").json()["authorization_url"]
        state = parse_qs(urlparse(url).query)["state"][0]
        client.get("/api/integrations/google/callback",
                   params={"code": "good", "state": state}, follow_redirects=False)

        with session_scope() as db:
            from nova.api.deps import current_user_id  # noqa: F401

            integration = repo.get_integration(db, repo.DEMO_USER_ID, "gmail")
            assert integration is not None
            assert integration.status == "connected"
            # The blob must not be readable as plaintext JSON.
            assert integration.token_blob
            with pytest.raises(Exception):
                json.loads(integration.token_blob)

    def test_the_callback_never_takes_a_user_from_the_query_string(
            self, client, monkeypatch) -> None:
        """Ownership comes from the stored handshake and from nowhere else.

        The route accepts no user, no email and no account parameter. Here the
        handshake belongs to somebody who is not the caller, and the credential
        must follow the stored row rather than whoever's browser arrived — which
        is what stops a callback from attaching a Google account to the wrong
        NOVA user, or from switching accounts under one.
        """
        from nova.store.db import session_scope

        other = f"stranger-{secrets.token_hex(4)}"
        with session_scope() as db:
            repo.ensure_user(db, other)
            repo.create_oauth_state(db, other, nonce="bound-to-a-stranger",
                                    provider="google", redirect_uri="", ttl_seconds=600)
        state = issue_confirmation_token("oauth:google:bound-to-a-stranger", "oauth_connect")

        _stub_google(monkeypatch)
        response = client.get(
            "/api/integrations/google/callback",
            # Every plausible way of naming a different victim, all ignored.
            params={"code": "good", "state": state, "user_id": repo.DEMO_USER_ID,
                    "email": "victim@example.com", "authuser": "1"},
            follow_redirects=False)
        assert "connected=google" in response.headers["location"]

        with session_scope() as db:
            assert repo.get_integration(db, other, "gmail") is not None
            caller = repo.get_integration(db, repo.DEMO_USER_ID, "gmail")
            assert caller is None or caller.id != repo.get_integration(db, other, "gmail").id

    def test_connecting_also_completes_onboarding(self, client, monkeypatch) -> None:
        """Somebody who has just granted Google access should not be asked to
        introduce themselves again. Onboarding is marked here and nowhere
        earlier, so declining at Google leaves the user exactly as they were."""
        from urllib.parse import parse_qs, urlparse

        from nova.store.db import session_scope

        _stub_google(monkeypatch)
        url = client.get("/api/integrations/google/connect").json()["authorization_url"]
        state = parse_qs(urlparse(url).query)["state"][0]
        client.get("/api/integrations/google/callback",
                   params={"code": "good", "state": state}, follow_redirects=False)

        with session_scope() as db:
            pref = repo.get_preferences(db, repo.DEMO_USER_ID)
            assert pref.onboarded is True
            assert pref.data_mode == "live"

    def test_declining_leaves_onboarding_untouched(self, client, monkeypatch) -> None:
        """Backing out at Google's consent screen must change nothing at all."""
        from nova.store.db import session_scope

        with session_scope() as db:
            repo.update_preferences(db, repo.DEMO_USER_ID, data_mode="demo", onboarded=False)

        _stub_google(monkeypatch)
        client.get("/api/integrations/google/connect")
        client.get("/api/integrations/google/callback",
                   params={"error": "access_denied"}, follow_redirects=False)

        with session_scope() as db:
            pref = repo.get_preferences(db, repo.DEMO_USER_ID)
            assert pref.data_mode == "demo"
            assert pref.onboarded is False

    def test_a_partial_grant_is_refused(self, client, monkeypatch) -> None:
        """Google can return fewer scopes than requested. A credential that
        cannot read mail is worse than none — it fails later, confusingly."""
        from urllib.parse import parse_qs, urlparse

        _stub_google(monkeypatch, scopes=["openid",
                                           "https://www.googleapis.com/auth/userinfo.email"])
        url = client.get("/api/integrations/google/connect").json()["authorization_url"]
        state = parse_qs(urlparse(url).query)["state"][0]
        response = client.get("/api/integrations/google/callback",
                              params={"code": "good", "state": state},
                              follow_redirects=False)
        assert "missing_scopes" in response.headers["location"]

    def test_a_failed_exchange_is_reported_calmly(self, client, monkeypatch) -> None:
        from urllib.parse import parse_qs, urlparse

        _stub_google(monkeypatch, fail=True)
        url = client.get("/api/integrations/google/connect").json()["authorization_url"]
        state = parse_qs(urlparse(url).query)["state"][0]
        response = client.get("/api/integrations/google/callback",
                              params={"code": "bad", "state": state},
                              follow_redirects=False)
        assert response.status_code == 303
        assert "exchange_failed" in response.headers["location"]


class TestDisconnect:
    def test_disconnect_destroys_the_credential(self, client, monkeypatch) -> None:
        from urllib.parse import parse_qs, urlparse

        from nova.store.db import session_scope

        _stub_google(monkeypatch)
        monkeypatch.setattr("httpx.post", lambda *a, **k: SimpleNamespace(status_code=200))

        url = client.get("/api/integrations/google/connect").json()["authorization_url"]
        state = parse_qs(urlparse(url).query)["state"][0]
        client.get("/api/integrations/google/callback",
                   params={"code": "good", "state": state}, follow_redirects=False)

        body = client.post("/api/integrations/google/disconnect").json()
        assert body["disconnected"] is True
        assert body["credentials_deleted"] == 2

        with session_scope() as db:
            assert repo.get_integration(db, repo.DEMO_USER_ID, "gmail") is None
            assert repo.get_integration(db, repo.DEMO_USER_ID, "google_calendar") is None

    def test_disconnect_still_deletes_when_google_is_unreachable(
            self, client, monkeypatch) -> None:
        """Never keep a token because a revocation call failed."""
        from urllib.parse import parse_qs, urlparse

        from nova.store.db import session_scope

        _stub_google(monkeypatch)

        def boom(*args, **kwargs):
            raise RuntimeError("network down")

        monkeypatch.setattr("httpx.post", boom)

        url = client.get("/api/integrations/google/connect").json()["authorization_url"]
        state = parse_qs(urlparse(url).query)["state"][0]
        client.get("/api/integrations/google/callback",
                   params={"code": "good", "state": state}, follow_redirects=False)

        body = client.post("/api/integrations/google/disconnect").json()
        assert body["disconnected"] is True
        assert body["revoked_at_google"] is False
        with session_scope() as db:
            assert repo.get_integration(db, repo.DEMO_USER_ID, "gmail") is None

    def test_disconnect_returns_the_user_to_demo_data(self, client, monkeypatch) -> None:
        """Otherwise disconnecting drops them onto an empty screen."""
        _stub_google(monkeypatch)
        monkeypatch.setattr("httpx.post", lambda *a, **k: SimpleNamespace(status_code=200))
        body = client.post("/api/integrations/google/disconnect").json()
        assert body["data_mode"] == "demo"
        assert client.get("/api/settings").json()["data_mode"] == "demo"


class TestStatusEndpoint:
    def test_status_never_leaks_token_material(self, client) -> None:
        raw = client.get("/api/integrations/google/status").text
        for leak in ("token_blob", "refresh_token", "client_secret", "access_token"):
            assert leak not in raw


# --------------------------------------------------------------------------


def _stub_google(monkeypatch, *, scopes: list[str] | None = None, fail: bool = False):
    """Stand in for Google's token endpoint. Everything else stays real."""
    granted = scopes if scopes is not None else ALL_SCOPES

    class StubFlow:
        def __init__(self, *args, **kwargs):
            self.credentials = SimpleNamespace(
                token="access-token-value",
                refresh_token="refresh-token-value",
                token_uri="https://oauth2.googleapis.com/token",
                scopes=granted,
                expiry=datetime.now() + timedelta(hours=1),
            )

        @classmethod
        def from_client_config(cls, *args, **kwargs):
            return cls()

        def authorization_url(self, **kwargs):
            return ("https://accounts.google.com/o/oauth2/auth?"
                    f"state={kwargs.get('state', '')}", kwargs.get("state", ""))

        def fetch_token(self, code: str | None = None, **kwargs):
            if fail:
                raise RuntimeError("invalid_grant")

    import google_auth_oauthlib.flow as flow_module

    monkeypatch.setattr(flow_module, "Flow", StubFlow)
    monkeypatch.setattr("nova.api.oauth_routes._account_email",
                        lambda credentials: "judge@example.com")
