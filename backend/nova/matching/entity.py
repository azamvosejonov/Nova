"""Entity resolution: deciding when two mentions are the same real-world thing.

The WOW moment ("your Adobe subscription went from $49 to $59") only works if
NOVA can tell that a renewal notice from `billing@adobe.com` in August refers to
the same subscription as an invoice from `no-reply@mail.adobe.com` in July.

This is deliberately *not* left to the model alone. A model is good at reading a
message; it is unreliable at maintaining a stable identity across months. So
identity is computed deterministically here — normalisation, vendor extraction,
alias accumulation and a scored similarity match — and the model is used for the
part it is genuinely good at: understanding and explaining.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Iterable, Sequence

# Words that carry no identity information and only add noise to matching.
_STOPWORDS = {
    "the", "your", "my", "our", "a", "an", "and", "for", "of", "to", "on", "in",
    "inc", "llc", "ltd", "gmbh", "co", "corp", "company", "plc", "sa", "bv",
    "subscription", "subscriptions", "plan", "plans", "membership", "billing",
    "invoice", "receipt", "payment", "renewal", "renew", "auto", "premium",
    "pro", "plus", "monthly", "yearly", "annual", "account", "service",
    "obuna", "hisob", "tolov", "toʻlov", "podpiska", "schet", "oplata",
    "abonelik", "fatura", "odeme", "ödeme", "подписка", "счет", "оплата",
}

# Sender-domain fragments that identify the *mailer*, not the vendor.
_MAIL_INFRA = {
    "mail", "email", "e", "no", "noreply", "no-reply", "notifications", "notify",
    "billing", "info", "support", "team", "news", "updates", "message", "messages",
    "send", "sendgrid", "mailgun", "mandrillapp", "sparkpostmail", "amazonses",
    "smtp", "bounce", "bounces", "reply", "mailer", "postmaster", "em",
}

_GENERIC_TLDS = {"com", "net", "org", "io", "co", "app", "cloud", "email", "uk",
                 "de", "fr", "ru", "tr", "uz", "us", "eu", "ai", "dev"}

#: Well-known vendors and the spellings NOVA has seen them under. This is a
#: bootstrap list — resolved aliases are learned per user and stored on the entity.
_VENDOR_ALIASES: dict[str, set[str]] = {
    "adobe": {"adobe", "adobe creative cloud", "creative cloud", "adobe systems", "adobe inc"},
    "netflix": {"netflix"},
    "spotify": {"spotify", "spotify premium", "spotify ab"},
    "google": {"google", "google one", "google workspace", "youtube premium", "google cloud"},
    "apple": {"apple", "icloud", "apple one", "itunes", "app store"},
    "microsoft": {"microsoft", "microsoft 365", "office 365", "onedrive", "azure", "github"},
    "amazon": {"amazon", "amazon prime", "prime video", "aws", "amazon web services"},
    "openai": {"openai", "chatgpt", "chatgpt plus"},
    "anthropic": {"anthropic", "claude", "claude pro"},
    "figma": {"figma"},
    "notion": {"notion", "notion labs"},
    "slack": {"slack"},
    "dropbox": {"dropbox"},
    "linkedin": {"linkedin", "linkedin premium"},
    "turkishairlines": {"turkish airlines", "turkishairlines", "thy"},
    "uzbekistanairways": {"uzbekistan airways", "uzairways", "hy"},
    "lufthansa": {"lufthansa"},
    "emirates": {"emirates"},
    "booking": {"booking", "booking.com"},
    "airbnb": {"airbnb"},
    "uber": {"uber"},
    "stripe": {"stripe"},
    "vercel": {"vercel"},
}

_ALIAS_TO_CANON: dict[str, str] = {
    alias: canon for canon, aliases in _VENDOR_ALIASES.items() for alias in aliases
}


def normalize(text: str | None) -> str:
    """Lowercase, strip accents and punctuation, collapse whitespace."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower()
    text = re.sub(r"[^\w\s]+", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def significant_tokens(text: str | None) -> list[str]:
    """Identity-bearing words only."""
    return [t for t in normalize(text).split() if t not in _STOPWORDS and len(t) > 1]


def vendor_from_email(address: str | None) -> str | None:
    """Pull the organisation out of a sender address, ignoring mail infrastructure."""
    if not address or "@" not in address:
        return None
    domain = address.rsplit("@", 1)[1].lower().strip(">").strip()
    labels = [p for p in domain.split(".") if p]
    if not labels:
        return None
    # Drop the TLD (and a country second-level like .co.uk), then drop mailer labels.
    while len(labels) > 1 and labels[-1] in _GENERIC_TLDS:
        labels.pop()
    candidates = [p for p in labels if p not in _MAIL_INFRA]
    if not candidates:
        candidates = labels
    return candidates[-1] or None


def canonical_vendor(*hints: str | None) -> str | None:
    """Resolve any mix of vendor names / addresses onto one canonical vendor id."""
    for hint in hints:
        if not hint:
            continue
        raw = hint.strip()
        candidate = vendor_from_email(raw) if "@" in raw else None
        pool = [candidate] if candidate else []
        norm = normalize(raw)
        pool.extend([norm, norm.replace(" ", "")])
        pool.extend(significant_tokens(raw))
        for probe in pool:
            if not probe:
                continue
            if probe in _ALIAS_TO_CANON:
                return _ALIAS_TO_CANON[probe]
            compact = probe.replace(" ", "")
            if compact in _ALIAS_TO_CANON:
                return _ALIAS_TO_CANON[compact]
    # Nothing well-known matched: fall back to the strongest available hint.
    for hint in hints:
        if not hint:
            continue
        if "@" in hint:
            v = vendor_from_email(hint)
            if v:
                return v
        tokens = significant_tokens(hint)
        if tokens:
            return tokens[0]
    return None


#: Kinds where a reference identifies the *thing itself* — a booking code names
#: one flight, one reservation. For a subscription or an invoice the reference
#: names a single document, so using it as identity would fragment the very
#: history NOVA needs: every monthly invoice would become a different Adobe.
_REFERENCE_IS_IDENTITY = {"flight", "hotel", "package", "appointment", "meeting"}


def entity_key(kind: str, name: str, vendor: str | None = None,
               reference: str | None = None) -> str:
    """The stable identity NOVA stores things under.

    Identity is vendor-scoped by default. A reference is only used when it names
    the thing rather than a document about the thing (see above).
    """
    kind = (kind or "other").lower()
    if kind in _REFERENCE_IS_IDENTITY and reference and len(reference.strip()) >= 4:
        ref = re.sub(r"[^A-Za-z0-9]", "", reference).upper()
        if ref:
            return f"{kind}:ref:{ref}"
    canon = canonical_vendor(vendor, name)
    if canon:
        return f"{kind}:{canon}"
    tokens = significant_tokens(name)[:3]
    return f"{kind}:{'-'.join(tokens) or 'unknown'}"


# --------------------------------------------------------------------------
# Similarity matching against remembered entities
# --------------------------------------------------------------------------


@dataclass
class MatchCandidate:
    entity_key: str
    name: str
    vendor: str | None
    aliases: Sequence[str] = ()
    kind: str = ""


@dataclass
class MatchResult:
    entity_key: str | None
    score: float
    reason: str

    @property
    def matched(self) -> bool:
        return self.entity_key is not None


#: Above this the two mentions are treated as the same thing.
MATCH_THRESHOLD = 0.72


def match_entity(
    kind: str,
    name: str,
    vendor: str | None,
    reference: str | None,
    candidates: Iterable[MatchCandidate],
) -> MatchResult:
    """Score `name`/`vendor` against remembered entities and pick the best."""
    target_key = entity_key(kind, name, vendor, reference)
    target_canon = canonical_vendor(vendor, name)
    target_tokens = set(significant_tokens(name)) | set(significant_tokens(vendor))
    target_norm = normalize(name)

    best: tuple[float, str, str] | None = None

    for cand in candidates:
        if cand.kind and kind and cand.kind != kind:
            # Different sorts of thing are never the same thing, except that an
            # invoice can describe a subscription — allow that one crossing.
            if {cand.kind, kind} != {"subscription", "invoice"}:
                continue

        if cand.entity_key == target_key:
            return MatchResult(cand.entity_key, 1.0, "exact identity key match")

        score = 0.0
        reasons: list[str] = []

        cand_canon = canonical_vendor(cand.vendor, cand.name)
        if target_canon and cand_canon and target_canon == cand_canon:
            score += 0.62
            reasons.append(f"same vendor ({cand_canon})")

        cand_tokens = set(significant_tokens(cand.name)) | set(significant_tokens(cand.vendor))
        for alias in cand.aliases or ():
            cand_tokens |= set(significant_tokens(alias))
        if target_tokens and cand_tokens:
            overlap = len(target_tokens & cand_tokens) / len(target_tokens | cand_tokens)
            if overlap:
                score += 0.28 * overlap
                shared = ", ".join(sorted(target_tokens & cand_tokens)[:3])
                if shared:
                    reasons.append(f"shared terms ({shared})")

        ratio = SequenceMatcher(None, target_norm, normalize(cand.name)).ratio()
        score += 0.22 * ratio
        if ratio > 0.85:
            reasons.append("near-identical name")

        if best is None or score > best[0]:
            best = (score, cand.entity_key, "; ".join(reasons) or "weak name similarity")

    if best and best[0] >= MATCH_THRESHOLD:
        return MatchResult(best[1], round(best[0], 3), best[2])
    if best:
        return MatchResult(None, round(best[0], 3), f"closest candidate too weak ({best[2]})")
    return MatchResult(None, 0.0, "no remembered entity of this kind")


def merge_aliases(existing: Sequence[str], *new: str | None) -> list[str]:
    """Grow an entity's alias set so future matches get easier, not harder."""
    out = {a for a in existing if a}
    for value in new:
        if value and value.strip():
            out.add(value.strip()[:120])
    return sorted(out)[:20]
