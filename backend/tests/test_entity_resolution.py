"""Entity resolution — the mechanism the whole product rests on.

If NOVA cannot tell that two mentions are the same subscription, it cannot
notice that anything changed, and it degrades into a summariser.
"""

from __future__ import annotations

import pytest

from nova.matching.entity import (
    MatchCandidate, canonical_vendor, entity_key, match_entity, normalize,
    significant_tokens, vendor_from_email,
)


class TestVendorExtraction:
    @pytest.mark.parametrize(
        "address,expected",
        [
            ("billing@mail.adobe.com", "adobe"),
            ("no-reply@adobe-mail.com", "adobe-mail"),
            ("notifications@spotify.com", "spotify"),
            ("info@fitzone.uz", "fitzone"),
            ("bounce@em.notifications.netflix.com", "netflix"),
            ("support@company.co.uk", "company"),
        ],
    )
    def test_ignores_mail_infrastructure(self, address: str, expected: str) -> None:
        assert vendor_from_email(address) == expected

    def test_handles_garbage(self) -> None:
        assert vendor_from_email("") is None
        assert vendor_from_email("not-an-address") is None


class TestCanonicalVendor:
    @pytest.mark.parametrize(
        "hint",
        [
            "Adobe",
            "adobe creative cloud",
            "Creative Cloud",
            "billing@mail.adobe.com",
            "Adobe Systems",
        ],
    )
    def test_all_spellings_of_adobe_collapse(self, hint: str) -> None:
        assert canonical_vendor(hint) == "adobe"

    def test_unknown_vendor_falls_back_to_its_own_name(self) -> None:
        assert canonical_vendor("Smile Clinic") == "smile"


class TestEntityKey:
    def test_same_subscription_across_different_senders(self) -> None:
        """The exact failure that would break the Adobe story."""
        old = entity_key("subscription", "Adobe Creative Cloud", "billing@mail.adobe.com")
        new = entity_key("subscription", "Creative Cloud All Apps", "no-reply@adobe-mail.com")
        assert old == new == "subscription:adobe"

    def test_invoice_number_does_not_fragment_a_subscription(self) -> None:
        """Each monthly invoice has its own number; identity must ignore it."""
        january = entity_key("subscription", "Adobe", "adobe.com", "ADB-2026-0001")
        february = entity_key("subscription", "Adobe", "adobe.com", "ADB-2026-0002")
        assert january == february == "subscription:adobe"

    def test_booking_reference_does_identify_a_flight(self) -> None:
        """A booking code names one specific flight, so it is the identity."""
        assert entity_key("flight", "HY 273", "uzairways", "QK4T7P") == "flight:ref:QK4T7P"

    def test_different_kinds_never_collide(self) -> None:
        assert entity_key("subscription", "Adobe") != entity_key("invoice", "Adobe")


class TestMatching:
    def test_matches_across_naming_variation(self) -> None:
        result = match_entity(
            "subscription", "Creative Cloud All Apps", "no-reply@adobe-mail.com", None,
            [MatchCandidate("subscription:adobe", "Adobe Creative Cloud", "adobe",
                            kind="subscription")],
        )
        assert result.matched
        assert result.entity_key == "subscription:adobe"

    def test_does_not_match_unrelated_vendors(self) -> None:
        result = match_entity(
            "subscription", "Netflix", "netflix.com", None,
            [MatchCandidate("subscription:adobe", "Adobe", "adobe", kind="subscription")],
        )
        assert not result.matched
        assert "too weak" in result.reason

    def test_reports_why_it_matched(self) -> None:
        """Explainability starts here: the match must carry a reason."""
        result = match_entity(
            "subscription", "Spotify Premium", "spotify.com", None,
            [MatchCandidate("subscription:spotify", "Spotify", "spotify",
                            kind="subscription")],
        )
        assert result.matched
        assert result.reason

    def test_no_memory_yet(self) -> None:
        result = match_entity("subscription", "Adobe", None, None, [])
        assert not result.matched
        assert result.score == 0.0


class TestNormalisation:
    def test_strips_accents_and_punctuation(self) -> None:
        assert normalize("Café — Naïve!") == "cafe naive"

    def test_drops_words_that_carry_no_identity(self) -> None:
        tokens = significant_tokens("Your Adobe monthly subscription invoice")
        assert "adobe" in tokens
        assert "subscription" not in tokens
        assert "monthly" not in tokens
