"""Localization runtime for NOVA.

Catalogs live in `shared/i18n/*.json` and are the single source of truth for
both the backend and the frontend, so the two can never drift apart.

Beyond UI strings, this module tells the agents which language to *write* in.
NOVA reads messages in any language and always answers in the user's chosen one.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from nova.core.config import SUPPORTED_LANGUAGES, PROJECT_ROOT, Language

CATALOG_DIR = PROJECT_ROOT / "shared" / "i18n"

DEFAULT_LANGUAGE: Language = "en"


@lru_cache(maxsize=8)
def load_catalog(lang: str) -> dict[str, Any]:
    """Load one language catalog, falling back to English for missing files."""
    code = normalize_language(lang)
    path = CATALOG_DIR / f"{code}.json"
    if not path.exists():
        path = CATALOG_DIR / f"{DEFAULT_LANGUAGE}.json"
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def normalize_language(lang: str | None) -> Language:
    """Map anything the client sends (e.g. `ru-RU`, `UZ`) onto a supported code."""
    if not lang:
        return DEFAULT_LANGUAGE
    base = lang.strip().lower().replace("_", "-").split("-")[0]
    aliases = {"uz": "uz", "oz": "uz", "ru": "ru", "tr": "tr", "en": "en"}
    code = aliases.get(base, base)
    return code if code in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE  # type: ignore[return-value]


def negotiate_language(accept_language: str | None, stored: str | None = None) -> Language:
    """Stored preference always wins; otherwise parse the Accept-Language header."""
    if stored:
        return normalize_language(stored)
    if not accept_language:
        return DEFAULT_LANGUAGE
    for part in accept_language.split(","):
        code = normalize_language(part.split(";")[0])
        if code != DEFAULT_LANGUAGE or part.strip().lower().startswith("en"):
            return code
    return DEFAULT_LANGUAGE


def t(key: str, lang: str = DEFAULT_LANGUAGE, /, **params: Any) -> str:
    """Translate a dotted key, interpolating `{placeholders}`.

    Falls back to English, then to the key itself, so a missing translation
    degrades into something readable rather than an exception.
    """
    for candidate in (normalize_language(lang), DEFAULT_LANGUAGE):
        value = _lookup(load_catalog(candidate), key)
        if isinstance(value, str):
            return _interpolate(value, params)
    return key


def tp(key: str, count: int, lang: str = DEFAULT_LANGUAGE, /, **params: Any) -> str:
    """Plural-aware translation using CLDR-style `_one` / `_few` / `_other` keys."""
    category = plural_category(count, normalize_language(lang))
    for suffix in (f"_{category}", "_other", ""):
        for candidate in (normalize_language(lang), DEFAULT_LANGUAGE):
            value = _lookup(load_catalog(candidate), key + suffix)
            if isinstance(value, str):
                return _interpolate(value, {"count": count, **params})
    return key


def plural_category(n: int, lang: Language) -> str:
    """Minimal CLDR plural rules for the languages NOVA supports."""
    if lang == "ru":
        mod10, mod100 = n % 10, n % 100
        if mod10 == 1 and mod100 != 11:
            return "one"
        if 2 <= mod10 <= 4 and not 12 <= mod100 <= 14:
            return "few"
        return "other"
    # en / tr / uz: simple one-vs-other (tr and uz have no plural agreement,
    # so their catalogs deliberately use identical forms).
    return "one" if n == 1 else "other"


def _lookup(catalog: dict[str, Any], key: str) -> Any:
    node: Any = catalog
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _interpolate(template: str, params: dict[str, Any]) -> str:
    out = template
    for k, v in params.items():
        out = out.replace("{" + k + "}", str(v))
    return out


# --------------------------------------------------------------------------
# Agent-facing language directives
# --------------------------------------------------------------------------

_LANGUAGE_NAMES: dict[Language, str] = {
    "en": "English",
    "uz": "Uzbek (O‘zbekcha, Latin script)",
    "ru": "Russian (Русский)",
    "tr": "Turkish (Türkçe)",
}

_STYLE_NOTES: dict[Language, str] = {
    "en": "Write plainly and warmly, like a trusted assistant. No corporate filler.",
    "uz": (
        "Foydalanuvchiga hurmat bilan, sodda va tabiiy o‘zbek tilida yozing. "
        "Lotin alifbosidan foydalaning. Ortiqcha rasmiyatchilikdan saqlaning."
    ),
    "ru": (
        "Пишите просто, тепло и по делу, как надёжный ассистент. "
        "Обращайтесь на «вы». Избегайте канцелярита."
    ),
    "tr": (
        "Sade, samimi ve doğrudan bir Türkçe kullanın. Kullanıcıya «siz» diye hitap edin. "
        "Gereksiz resmiyetten kaçının."
    ),
}


def language_directive(lang: str) -> str:
    """The instruction block appended to every agent prompt."""
    code = normalize_language(lang)
    return (
        f"OUTPUT LANGUAGE: {_LANGUAGE_NAMES[code]} (code: {code}).\n"
        f"Every field a human will read — titles, summaries, explanations, "
        f"recommendations — MUST be written in {_LANGUAGE_NAMES[code]}, regardless "
        f"of the language of the source message. Source messages may be in any "
        f"language; understand them natively and answer in {_LANGUAGE_NAMES[code]}.\n"
        f"Do NOT translate proper nouns: brand names, company names, people's names, "
        f"airport codes and flight numbers stay as written.\n"
        f"Style: {_STYLE_NOTES[code]}"
    )


def currency_format(amount: float, currency: str, lang: str = DEFAULT_LANGUAGE) -> str:
    """Locale-aware money formatting used in server-generated summaries."""
    code = normalize_language(lang)
    symbol = {"USD": "$", "EUR": "€", "GBP": "£", "TRY": "₺", "RUB": "₽", "UZS": "so‘m"}.get(
        currency.upper(), currency.upper()
    )
    whole = f"{amount:,.2f}".rstrip("0").rstrip(".")
    if code in ("ru", "tr", "uz"):
        sep = " " if code == "ru" else " "
        whole = whole.replace(",", sep)
        if code == "ru":
            whole = whole.replace(".", ",")
        return f"{whole} {symbol}"
    return f"{symbol}{whole}"


def available_languages() -> list[dict[str, str]]:
    """Language picker payload for the frontend."""
    out = []
    for code in SUPPORTED_LANGUAGES:
        meta = load_catalog(code).get("meta", {})
        out.append({
            "code": code,
            "name": meta.get("name", code),
            "nativeName": meta.get("nativeName", code),
            "dir": meta.get("dir", "ltr"),
            "locale": meta.get("locale", code),
        })
    return out
