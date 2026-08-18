"""The HTTP surface, including the confirmation boundary as the client sees it."""

from __future__ import annotations

import pytest


@pytest.fixture(scope="module")
def seeded_client():
    """One app instance with the demo world already lived through."""
    from fastapi.testclient import TestClient

    from nova.api.app import create_app

    with TestClient(create_app()) as client:
        client.post("/api/demo/seed")
        yield client


class TestHealth:
    def test_reports_which_reasoner_is_running(self, seeded_client) -> None:
        """The engine is never hidden from the user."""
        body = seeded_client.get("/api/health").json()
        assert body["status"] == "ok"
        assert body["reasoning"]["engine"] in ("bedrock", "local")
        assert body["reasoning"]["model_id"]

    def test_openapi_is_served(self, seeded_client) -> None:
        assert seeded_client.get("/openapi.json").status_code == 200


class TestHome:
    def test_returns_everything_the_home_screen_needs(self, seeded_client) -> None:
        body = seeded_client.get("/api/home").json()
        for key in ("greeting", "needs_attention", "today", "plans", "changes",
                    "handled", "watching_count", "attention", "reasoning"):
            assert key in body

    def test_surfaces_only_a_handful(self, seeded_client) -> None:
        """A home screen that lists everything is the failure mode."""
        body = seeded_client.get("/api/home").json()
        assert len(body["needs_attention"]) <= 6
        assert body["attention"]["reviewed_this_week"] > len(body["needs_attention"])

    def test_greets_in_the_requested_language(self, seeded_client) -> None:
        uz = seeded_client.get("/api/home", headers={"X-NOVA-Language": "uz"}).json()
        assert uz["language"] == "uz"
        assert any(word in uz["greeting"] for word in ("Xayrli", "Hali"))


class TestAttentionAndExplain:
    def test_lists_and_opens_an_item(self, seeded_client) -> None:
        items = seeded_client.get("/api/attention").json()["items"]
        assert items
        detail = seeded_client.get(f"/api/attention/{items[0]['id']}").json()
        assert detail["id"] == items[0]["id"]
        assert "agent_runs" in detail

    def test_explain_returns_evidence_not_monologue(self, seeded_client) -> None:
        items = seeded_client.get("/api/attention").json()["items"]
        body = seeded_client.get(f"/api/explain/{items[0]['id']}").json()
        assert body["steps"]
        assert any(s["kind"] == "decision" for s in body["steps"])
        # Explainability must never expose the model's inner reasoning.
        text = " ".join(s["text"] for s in body["steps"]).lower()
        assert "system prompt" not in text
        assert "<thinking>" not in text

    def test_explain_includes_real_agent_mechanics(self, seeded_client) -> None:
        items = seeded_client.get("/api/attention").json()["items"]
        body = seeded_client.get(f"/api/explain/{items[0]['id']}").json()
        assert body["agent_runs"]
        run = body["agent_runs"][0]
        assert run["agent"] and run["model_id"] and run["duration_ms"] >= 0

    def test_missing_item_is_a_clean_404(self, seeded_client) -> None:
        assert seeded_client.get("/api/attention/nope").status_code == 404

    def test_status_can_be_changed(self, seeded_client) -> None:
        items = seeded_client.get("/api/attention").json()["items"]
        target = items[-1]["id"]
        assert seeded_client.post(f"/api/attention/{target}/status",
                                   json={"status": "dismissed"}).status_code == 200
        assert seeded_client.post(f"/api/attention/{target}/status",
                                   json={"status": "needs_attention"}).status_code == 200


class TestConfirmationBoundaryOverHttp:
    """The permission model as an attacker would meet it."""

    def _find_action(self, client, predicate):  # noqa: ANN001
        for item in client.get("/api/attention").json()["items"]:
            for action in item["actions"]:
                if predicate(action):
                    return action
        return None

    def test_execute_without_a_token_is_forbidden(self, seeded_client) -> None:
        action = self._find_action(seeded_client, lambda a: a["requires_confirmation"])
        assert action, "expected at least one confirmation-gated action"
        response = seeded_client.post(f"/api/actions/{action['id']}/execute", json={})
        assert response.status_code == 403
        assert "confirmation_required" in response.json()["detail"]

    def test_a_forged_token_is_forbidden(self, seeded_client) -> None:
        action = self._find_action(seeded_client, lambda a: a["requires_confirmation"])
        response = seeded_client.post(
            f"/api/actions/{action['id']}/execute",
            json={"confirmation_token": '{"a":"x","t":"y","e":9999999999}.deadbeef'})
        assert response.status_code == 403

    def test_a_token_for_one_action_cannot_run_another(self, seeded_client) -> None:
        """Token substitution is the obvious attack; it must fail."""
        actions = [a for item in seeded_client.get("/api/attention").json()["items"]
                   for a in item["actions"] if a["requires_confirmation"]]
        if len(actions) < 2:
            pytest.skip("needs two gated actions")
        token = seeded_client.post(
            f"/api/actions/{actions[0]['id']}/prepare").json()["confirmation_token"]
        response = seeded_client.post(f"/api/actions/{actions[1]['id']}/execute",
                                       json={"confirmation_token": token})
        assert response.status_code == 403

    def test_prepare_then_execute_succeeds(self, seeded_client) -> None:
        action = self._find_action(
            seeded_client,
            lambda a: a["action_type"] == "review_manually" and a["status"] == "proposed")
        assert action
        prepared = seeded_client.post(f"/api/actions/{action['id']}/prepare").json()
        assert prepared["confirmation_token"]
        response = seeded_client.post(
            f"/api/actions/{action['id']}/execute",
            json={"confirmation_token": prepared["confirmation_token"]})
        assert response.status_code == 200
        assert response.json()["status"] == "completed"

    def test_prepare_surfaces_the_consequences(self, seeded_client) -> None:
        action = self._find_action(seeded_client, lambda a: a["is_externally_visible"])
        if not action:
            pytest.skip("no externally visible action in this run")
        warning = seeded_client.post(
            f"/api/actions/{action['id']}/prepare").json()["warning"]
        assert warning["externally_visible"] is True
        assert warning["text"]

    def test_rejecting_records_the_decision(self, seeded_client) -> None:
        action = self._find_action(seeded_client, lambda a: a["status"] in
                                    ("proposed", "awaiting_confirmation"))
        if not action:
            pytest.skip("nothing left to reject")
        assert seeded_client.post(
            f"/api/actions/{action['id']}/reject").json()["status"] == "rejected"


class TestTimelineAndPlans:
    def test_timeline_returns_events_and_plans(self, seeded_client) -> None:
        body = seeded_client.get("/api/timeline").json()
        assert body["events"]
        assert body["plans"]

    def test_a_plan_can_be_accepted_and_arms_its_reminders(self, seeded_client) -> None:
        plans = seeded_client.get("/api/plans").json()["plans"]
        target = next(p for p in plans if p["status"] == "proposed")
        body = seeded_client.post(f"/api/plans/{target['id']}/decision",
                                   json={"accept": True, "set_reminders": True}).json()
        assert body["status"] == "accepted"
        reminders = seeded_client.get("/api/reminders").json()["reminders"]
        assert any(r["plan_id"] == target["id"] and r["status"] == "scheduled"
                   for r in reminders)

    def test_reminders_are_honest_about_delivery(self, seeded_client) -> None:
        """A browser cannot own a device alarm clock, and NOVA says so."""
        delivery = seeded_client.get("/api/reminders").json()["delivery"]
        assert delivery["native_alarm_supported"] is False
        assert delivery["channel"] == "browser"

    def test_changes_and_watching(self, seeded_client) -> None:
        assert seeded_client.get("/api/changes").json()["changes"]
        watching = seeded_client.get("/api/watching").json()
        assert watching["subscription_count"] >= 2


class TestAsk:
    def test_answers_from_stored_state(self, seeded_client) -> None:
        body = seeded_client.post("/api/ask",
                                   json={"question": "What changed this week?"}).json()
        assert body["answer"]
        assert body["agent_run"]["agent"] == "conversation"

    def test_uses_tools_rather_than_guessing(self, seeded_client) -> None:
        body = seeded_client.post("/api/ask",
                                   json={"question": "What changed this week?"}).json()
        assert body["agent_run"]["tool_calls"], "the answer must come from a real lookup"

    def test_subscription_question_reaches_the_ledger(self, seeded_client) -> None:
        body = seeded_client.post(
            "/api/ask", json={"question": "How much am I paying for subscriptions?"}).json()
        names = [c["name"] for c in body["agent_run"]["tool_calls"]]
        assert "list_subscriptions" in names

    def test_rejects_an_empty_question(self, seeded_client) -> None:
        assert seeded_client.post("/api/ask", json={"question": ""}).status_code == 422


class TestSettingsAndPrivacy:
    def test_settings_round_trip(self, seeded_client) -> None:
        updated = seeded_client.put("/api/settings",
                                     json={"sensitivity": "low", "language": "ru"}).json()
        assert updated["sensitivity"] == "low"
        assert updated["language"] == "ru"
        seeded_client.put("/api/settings", json={"sensitivity": "balanced",
                                                  "language": "en"})

    def test_rejects_an_invalid_setting(self, seeded_client) -> None:
        assert seeded_client.put("/api/settings",
                                 json={"sensitivity": "extreme"}).status_code == 422

    def test_integrations_are_listed_without_leaking_tokens(self, seeded_client) -> None:
        body = seeded_client.get("/api/integrations").json()
        assert len(body["integrations"]) == 2
        assert "token_blob" not in str(body)

    def test_export_contains_no_credentials(self, seeded_client) -> None:
        body = seeded_client.get("/api/privacy/export").json()
        assert "entities" in body
        assert "token_blob" not in str(body)

    def test_audit_log_records_what_was_done(self, seeded_client) -> None:
        events = seeded_client.get("/api/privacy/audit").json()["events"]
        assert events
        assert all("action_type" in e and "authority" in e for e in events)

    def test_delete_requires_the_literal_word(self, seeded_client) -> None:
        assert seeded_client.post("/api/privacy/delete",
                                  json={"confirm": "yes"}).status_code == 422


class TestI18nEndpoints:
    def test_lists_four_languages(self, seeded_client) -> None:
        codes = {row["code"] for row in seeded_client.get("/api/i18n/languages").json()}
        assert codes == {"en", "uz", "ru", "tr"}

    @pytest.mark.parametrize("code", ["en", "uz", "ru", "tr"])
    def test_each_catalog_is_served(self, seeded_client, code: str) -> None:
        catalog = seeded_client.get(f"/api/i18n/{code}").json()
        assert catalog["meta"]["code"] == code
        assert catalog["home"]["quiet"]


class TestErrorHandling:
    def test_unknown_route_is_404(self, seeded_client) -> None:
        assert seeded_client.get("/api/nope").status_code == 404

    def test_every_response_carries_a_trace_id(self, seeded_client) -> None:
        """So a user report can be tied to server logs without guessing."""
        assert seeded_client.get("/api/home").headers.get("X-NOVA-Trace")

    def test_unknown_provider_disconnect_is_rejected(self, seeded_client) -> None:
        assert seeded_client.delete("/api/integrations/facebook").status_code == 400


class TestFilteredEndpoint:
    """The product claims it filters. That claim must be inspectable."""

    def test_returns_what_was_read_but_not_surfaced(self, seeded_client) -> None:
        body = seeded_client.get("/api/filtered").json()
        assert body["count"] > 0
        assert body["items"]
        assert set(body["by_disposition"]) & {"ignore", "file", "monitor", "track_event"}

    def test_excludes_anything_actually_surfaced(self, seeded_client) -> None:
        surfaced = {
            i["title"] for i in seeded_client.get("/api/attention").json()["items"]
        }
        filtered = {row["title"] for row in seeded_client.get("/api/filtered").json()["items"]}
        assert not (surfaced & filtered), "a surfaced item must not also count as filtered"

    def test_each_row_carries_a_reason(self, seeded_client) -> None:
        """Without a disposition the list is just a second inbox."""
        for row in seeded_client.get("/api/filtered").json()["items"]:
            assert row["disposition"]
            assert row["title"]

    def test_window_is_bounded(self, seeded_client) -> None:
        assert seeded_client.get("/api/filtered?days=500").status_code == 422
        assert seeded_client.get("/api/filtered?days=1").status_code == 200
