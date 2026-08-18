"""Multilingual behaviour.

Two separate promises are tested here:
  1. The catalogs are complete and consistent across all four languages.
  2. The language of an incoming message and the language NOVA answers in are
     independent — a Russian email produces an Uzbek answer for an Uzbek user.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nova.core.config import SUPPORTED_LANGUAGES
from nova.core.i18n import (
    CATALOG_DIR, available_languages, currency_format, language_directive,
    load_catalog, negotiate_language, normalize_language, plural_category, t, tp,
)


def flatten(node, prefix=""):  # noqa: ANN001
    out = {}
    for key, value in node.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            out.update(flatten(value, path))
        else:
            out[path] = value
    return out


ENGLISH_KEYS = set(flatten(load_catalog("en")))


class TestCatalogCompleteness:
    @pytest.mark.parametrize("lang", SUPPORTED_LANGUAGES)
    def test_catalog_loads(self, lang: str) -> None:
        catalog = load_catalog(lang)
        assert catalog["meta"]["code"] == lang

    @pytest.mark.parametrize("lang", [c for c in SUPPORTED_LANGUAGES if c != "en"])
    def test_no_missing_translations(self, lang: str) -> None:
        """A gap here means a user sees English inside their own language."""
        keys = set(flatten(load_catalog(lang)))
        missing = {
            key for key in ENGLISH_KEYS - keys
            # Russian has an extra `_few` plural form English does not need.
            if not key.endswith(("_one", "_few", "_other"))
        }
        assert not missing, f"{lang} is missing: {sorted(missing)[:12]}"

    @pytest.mark.parametrize("lang", SUPPORTED_LANGUAGES)
    def test_placeholders_match_english(self, lang: str) -> None:
        """A dropped {placeholder} would render a literal brace to the user."""
        english = flatten(load_catalog("en"))
        translated = flatten(load_catalog(lang))
        import re

        for key, value in translated.items():
            if key not in english or not isinstance(value, str):
                continue
            expected = set(re.findall(r"\{(\w+)\}", english[key]))
            actual = set(re.findall(r"\{(\w+)\}", value))
            assert actual == expected, f"{lang}:{key} expected {expected}, got {actual}"

    @pytest.mark.parametrize("lang", SUPPORTED_LANGUAGES)
    def test_no_untranslated_leftovers(self, lang: str) -> None:
        """Catch a catalog that was copied from English and never translated."""
        if lang == "en":
            return
        english = flatten(load_catalog("en"))
        translated = flatten(load_catalog(lang))
        prose = [k for k, v in translated.items()
                 if isinstance(v, str) and len(v) > 25 and v == english.get(k)]
        assert len(prose) < 5, f"{lang} looks largely untranslated: {prose[:5]}"

    def test_catalog_files_are_valid_json(self) -> None:
        for path in CATALOG_DIR.glob("*.json"):
            json.loads(Path(path).read_text(encoding="utf-8"))


class TestTranslation:
    def test_translates(self) -> None:
        assert t("home.quiet", "uz") == "Qolgan hammasi tinch."
        assert t("home.quiet", "ru") == "Всё остальное спокойно."

    def test_falls_back_to_english_then_to_the_key(self) -> None:
        assert t("brand.name", "zz") == "NOVA"
        assert t("no.such.key.exists", "en") == "no.such.key.exists"

    def test_interpolates(self) -> None:
        assert "5" in t("home.lastPulse", "en", time="5 minutes ago")

    def test_russian_plurals_follow_cldr(self) -> None:
        assert plural_category(1, "ru") == "one"
        assert plural_category(3, "ru") == "few"
        assert plural_category(11, "ru") == "other"
        assert plural_category(21, "ru") == "one"
        assert "1 вещь" in tp("home.needsAttention", 1, "ru")
        assert "3 вещи" in tp("home.needsAttention", 3, "ru")
        assert "5 вещей" in tp("home.needsAttention", 5, "ru")

    def test_simple_plurals(self) -> None:
        assert plural_category(1, "en") == "one"
        assert plural_category(2, "en") == "other"


class TestLanguageNegotiation:
    @pytest.mark.parametrize(
        "raw,expected",
        [("ru-RU", "ru"), ("UZ", "uz"), ("tr_TR", "tr"), ("en-GB", "en"),
         ("de", "en"), ("", "en"), (None, "en")],
    )
    def test_normalises(self, raw, expected) -> None:  # noqa: ANN001
        assert normalize_language(raw) == expected

    def test_stored_preference_beats_the_browser(self) -> None:
        assert negotiate_language("ru-RU,ru;q=0.9", stored="uz") == "uz"

    def test_browser_header_is_used_when_nothing_is_stored(self) -> None:
        assert negotiate_language("tr-TR,tr;q=0.9,en;q=0.8") == "tr"


class TestAgentDirective:
    @pytest.mark.parametrize("lang", SUPPORTED_LANGUAGES)
    def test_directive_names_the_language_and_the_code(self, lang: str) -> None:
        directive = language_directive(lang)
        assert f"(code: {lang})" in directive
        assert "OUTPUT LANGUAGE" in directive

    def test_directive_protects_proper_nouns(self) -> None:
        """'Adobe' and 'HY 273' must survive translation intact."""
        assert "Do NOT translate proper nouns" in language_directive("uz")


class TestCurrency:
    def test_symbol_leads_in_english(self) -> None:
        assert currency_format(59, "USD", "en") == "$59"

    def test_symbol_trails_in_russian(self) -> None:
        assert currency_format(59, "USD", "ru").endswith("$")


class TestCrossLanguageUnderstanding:
    """The real promise: source language and answer language are independent."""

    @pytest.mark.parametrize("lang", ["uz", "ru", "tr", "en"])
    def test_a_russian_email_answers_in_the_users_language(
            self, session, user_id, lang: str) -> None:
        from nova.demo.seed import seed_demo
        from nova.store import repo

        repo.update_preferences(session, user_id, language=lang)
        seed_demo(session, user_id, reset=True, language=lang)

        items = repo.list_attention_items(session, user_id, limit=50)
        assert items, "the demo should always produce something"
        assert all(i.language == lang for i in items)

        # The grant email is Russian; NOVA must not simply echo it back.
        deadline_items = [i for i in items if i.category == "deadline"]
        if deadline_items and lang != "ru":
            text = " ".join(i.what_happened + i.why_it_matters for i in deadline_items)
            cyrillic = sum(1 for ch in text if "Ѐ" <= ch <= "ӿ")
            assert cyrillic == 0, f"{lang} output leaked Russian source text"

    def test_plans_are_written_in_the_users_language(self, session, user_id) -> None:
        from nova.demo.seed import seed_demo
        from nova.store import repo

        seed_demo(session, user_id, reset=True, language="uz")
        plans = repo.list_plans(session, user_id, limit=20)
        assert plans
        assert all(p.language == "uz" for p in plans)
        travel = [p for p in plans if p.plan_type == "travel"]
        if travel:
            assert any(word in travel[0].summary.lower()
                       for word in ("uyg", "chiq", "jo"))

    def test_brand_names_survive_translation(self, session, user_id) -> None:
        from nova.demo.seed import seed_demo
        from nova.store import repo

        seed_demo(session, user_id, reset=True, language="ru")
        changes = repo.recent_changes(session, user_id)
        adobe = [c for c in changes if "adobe" in c.entity_key]
        assert adobe
        assert "Adobe" in adobe[0].headline


class TestAvailableLanguages:
    def test_lists_all_four_with_native_names(self) -> None:
        rows = available_languages()
        assert len(rows) == 4
        natives = {row["nativeName"] for row in rows}
        assert {"English", "O‘zbekcha", "Русский", "Türkçe"} == natives


class TestLanguageSwitchRegeneratesDemoInsights:
    """Switching language must not leave the screen half-translated."""

    def test_demo_insights_are_rewritten(self, client) -> None:
        client.put("/api/settings", json={"language": "en"})
        client.post("/api/demo/seed")

        before = client.get("/api/home", headers={"X-NOVA-Language": "en"}).json()
        assert before["needs_attention"]
        assert all(i["language"] == "en" for i in before["needs_attention"])

        client.put("/api/settings", json={"language": "uz"})
        after = client.get("/api/home", headers={"X-NOVA-Language": "uz"}).json()

        assert after["needs_attention"]
        assert all(i["language"] == "uz" for i in after["needs_attention"])
        assert any(word in after["greeting"] for word in ("Xayrli", "Hali"))
        client.put("/api/settings", json={"language": "en"})

    def test_switching_to_the_same_language_is_a_no_op(self, client) -> None:
        client.put("/api/settings", json={"language": "en"})
        client.post("/api/demo/seed")
        first = client.get("/api/home").json()["needs_attention"][0]["id"]
        client.put("/api/settings", json={"language": "en"})
        second = client.get("/api/home").json()["needs_attention"][0]["id"]
        assert first == second, "an unchanged language must not rebuild anything"
