"""A deterministic reasoner that plugs in where Bedrock would be.

**This is not Bedrock and never pretends to be.** It is a rule-based engine that
implements the Strands `Model` interface, so it can be dropped in behind the
same agents, tools and event loop. It exists for three honest reasons:

1. **Tests.** A test suite that calls a paid LLM is slow, costly and flaky. The
   orchestration logic deserves assertions that hold every single run.
2. **Offline development.** The product should be workable without credentials.
3. **Quota exhaustion.** Bedrock enforces a daily token allowance. When it runs
   out, a demo that cannot start at all is worse than one that starts in a
   clearly-labelled degraded mode.

Everything it produces is labelled `reasoning_engine: "local-deterministic"` all
the way to the UI, so nobody can mistake its output for model reasoning. Set
`NOVA_MODEL_PROVIDER=bedrock` (the default) for the real thing.

Because it speaks the real `Model` interface, the agents, the tool calls, the
structured-output validation and the trace records are all genuinely exercised —
only the intelligence is substituted.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterable, Iterator

from strands.models.model import Model

from nova.core.logging import get_logger
from nova.core.timeutil import at_local

logger = get_logger("nova.agents.local")

ENGINE_ID = "local-deterministic"


# --------------------------------------------------------------------------
# Localized phrasing. Small, explicit, and kept next to the logic that uses it.
# --------------------------------------------------------------------------

PHRASES: dict[str, dict[str, str]] = {
    "en": {
        "sub_renewal": "{vendor} subscription",
        "sub_summary": "{vendor} will charge {amount} {period}.",
        "price_head": "{vendor} went from {old} to {new} {period}",
        "price_what": "{vendor} is increasing from {old} to {new} {period}.",
        "price_why": "That is {delta} more each month, about {annual} more over a year.",
        "price_rec": "Worth checking whether you still use it enough to justify the new price.",
        "appt_title": "{name}",
        "appt_summary": "Confirmed for {date} at {time}{loc}.",
        "appt_what": "{name} is confirmed for {date} at {time}.",
        "appt_why": "It is a fixed commitment, and you were asked to arrive early.",
        "appt_rec": "I can hold the time and remind you when to leave.",
        "flight_what": "Flight {ref} departs {date} at {time}.",
        "flight_why": "You will need to leave early to make it comfortably.",
        "flight_rec": "I have worked out your morning — review it and I will set the alarm.",
        "deadline_what": "{name} closes on {date}.",
        "deadline_why": "Once it passes there is no way back.",
        "deadline_rec": "I will remind you a couple of days before.",
        "meeting_what": "{name} moved to {time}.",
        "meeting_why": "That time is already taken by something else.",
        "meeting_rec": "Tell me which one to move and I will take care of it.",
        "quiet_reason": "Nothing here needs you — I understood it and filed it away.",
        "why_compared": "I compared this with what I had already seen: {evidence}.",
        "noise_title": "{subject}",
        "noise_summary": "Routine message from {sender}. Nothing needed.",
        "evidence_prev": "Previously {value} on {date}",
        "evidence_new": "This message says {value}",
        "answer_none": "Nothing has changed that you need to know about.",
        "answer_changes": "Here is what changed recently.",
        "answer_upcoming": "Here is what is coming up.",
        "answer_subs": "You are tracking {count} subscriptions, about {total} a month.",
        "answer_attention": "{count} things need you right now.",
        "answer_attention_none": "Nothing needs you right now. Everything else is handled.",
        "answer_unknown": "I have not seen anything about that yet.",
    },
    "uz": {
        "sub_renewal": "{vendor} obunasi",
        "sub_summary": "{vendor} {amount} {period} yechib oladi.",
        "price_head": "{vendor} {old} dan {new} ga o‘zgardi ({period})",
        "price_what": "{vendor} narxi {old} dan {new} ga oshmoqda ({period}).",
        "price_why": "Bu har oyda {delta} ko‘p, bir yilda esa taxminan {annual} ko‘p degani.",
        "price_rec": "Yangi narxga arziydimi — bir ko‘rib chiqing.",
        "appt_title": "{name}",
        "appt_summary": "{date} kuni soat {time} ga tasdiqlandi{loc}.",
        "appt_what": "{name} {date} kuni soat {time} ga tasdiqlandi.",
        "appt_why": "Bu aniq belgilangan majburiyat va erta borish so‘ralgan.",
        "appt_rec": "Vaqtni band qilib, qachon chiqishni eslatib turaman.",
        "flight_what": "{ref} reysi {date} kuni soat {time} da jo‘naydi.",
        "flight_why": "Xotirjam yetib borish uchun erta chiqish kerak bo‘ladi.",
        "flight_rec": "Ertalabki rejani tayyorladim — ko‘ring, budilnikni qo‘yaman.",
        "deadline_what": "{name} {date} kuni yopiladi.",
        "deadline_why": "Muddat o‘tsa, orqaga yo‘l yo‘q.",
        "deadline_rec": "Bir necha kun oldin eslataman.",
        "meeting_what": "{name} soat {time} ga ko‘chdi.",
        "meeting_why": "O‘sha vaqt allaqachon band.",
        "meeting_rec": "Qaysi birini ko‘chirishni ayting — qolganini o‘zim qilaman.",
        "quiet_reason": "Bu yerda sizdan hech narsa talab qilinmaydi — tushundim va joyiga qo‘ydim.",
        "why_compared": "Buni avval ko‘rganlarim bilan solishtirdim: {evidence}.",
        "noise_title": "{subject}",
        "noise_summary": "{sender} dan odatiy xabar. Hech narsa talab qilinmaydi.",
        "evidence_prev": "Avval {date} da {value} edi",
        "evidence_new": "Bu xabarda {value} deyilgan",
        "answer_none": "Bilishingiz kerak bo‘lgan o‘zgarish yo‘q.",
        "answer_changes": "Yaqinda o‘zgargan narsalar.",
        "answer_upcoming": "Yaqin kunlarda quyidagilar bor.",
        "answer_subs": "{count} ta obuna kuzatilmoqda, oyiga taxminan {total}.",
        "answer_attention": "{count} ta narsa e’tiboringizni talab qiladi.",
        "answer_attention_none": "Hozir sizdan hech narsa talab qilinmaydi. Qolgani hal qilindi.",
        "answer_unknown": "Bu haqda hali hech narsa ko‘rmadim.",
    },
    "ru": {
        "sub_renewal": "Подписка {vendor}",
        "sub_summary": "{vendor} спишет {amount} {period}.",
        "price_head": "{vendor}: было {old}, стало {new} {period}",
        "price_what": "{vendor} дорожает с {old} до {new} {period}.",
        "price_why": "Это на {delta} больше каждый месяц и примерно на {annual} за год.",
        "price_rec": "Стоит проверить, пользуетесь ли вы этим настолько, чтобы платить больше.",
        "appt_title": "{name}",
        "appt_summary": "Подтверждено на {date} в {time}{loc}.",
        "appt_what": "{name} подтверждено на {date} в {time}.",
        "appt_why": "Это твёрдая договорённость, и просили приехать заранее.",
        "appt_rec": "Могу занять время и напомнить, когда выходить.",
        "flight_what": "Рейс {ref} вылетает {date} в {time}.",
        "flight_why": "Чтобы успеть спокойно, выезжать придётся рано.",
        "flight_rec": "Я рассчитала ваше утро — посмотрите, и я поставлю будильник.",
        "deadline_what": "{name} закрывается {date}.",
        "deadline_why": "После этого срока вернуться уже нельзя.",
        "deadline_rec": "Напомню за пару дней.",
        "meeting_what": "{name} перенесли на {time}.",
        "meeting_why": "Это время уже занято.",
        "meeting_rec": "Скажите, что перенести, — остальное сделаю сама.",
        "quiet_reason": "Здесь от вас ничего не нужно — я разобралась и отложила.",
        "why_compared": "Я сравнила это с тем, что видела раньше: {evidence}.",
        "noise_title": "{subject}",
        "noise_summary": "Обычное письмо от {sender}. Ничего не требуется.",
        "evidence_prev": "Раньше {value} — {date}",
        "evidence_new": "В этом письме указано {value}",
        "answer_none": "Ничего такого, о чём вам стоило бы знать, не изменилось.",
        "answer_changes": "Вот что изменилось за последнее время.",
        "answer_upcoming": "Вот что предстоит.",
        "answer_subs": "Отслеживаю {count} подписок, примерно {total} в месяц.",
        "answer_attention": "{count} вещей требуют вашего внимания.",
        "answer_attention_none": "Сейчас от вас ничего не требуется. Всё остальное решено.",
        "answer_unknown": "Об этом я пока ничего не видела.",
    },
    "tr": {
        "sub_renewal": "{vendor} aboneliği",
        "sub_summary": "{vendor} {amount} {period} tahsil edecek.",
        "price_head": "{vendor} {old} iken {new} oldu ({period})",
        "price_what": "{vendor} {old} seviyesinden {new} seviyesine çıkıyor ({period}).",
        "price_why": "Bu her ay {delta}, yılda yaklaşık {annual} daha fazla demek.",
        "price_rec": "Yeni fiyatı hak edecek kadar kullanıyor musunuz, bakmakta fayda var.",
        "appt_title": "{name}",
        "appt_summary": "{date} günü {time} için onaylandı{loc}.",
        "appt_what": "{name} {date} günü {time} için onaylandı.",
        "appt_why": "Kesin bir randevu ve erken gelmeniz istenmiş.",
        "appt_rec": "Saati tutabilir, ne zaman çıkmanız gerektiğini hatırlatabilirim.",
        "flight_what": "{ref} uçuşu {date} günü {time} kalkıyor.",
        "flight_why": "Rahat yetişmek için erken çıkmanız gerekecek.",
        "flight_rec": "Sabahınızı planladım — bakın, alarmı kurayım.",
        "deadline_what": "{name} {date} tarihinde kapanıyor.",
        "deadline_why": "Süre geçtikten sonra dönüşü yok.",
        "deadline_rec": "Birkaç gün önceden hatırlatırım.",
        "meeting_what": "{name} {time} saatine alındı.",
        "meeting_why": "O saat zaten dolu.",
        "meeting_rec": "Hangisini taşıyayım deyin, gerisini ben hallederim.",
        "quiet_reason": "Burada size gerek yok — anladım ve kaldırdım.",
        "why_compared": "Bunu daha önce gördüklerimle karşılaştırdım: {evidence}.",
        "noise_title": "{subject}",
        "noise_summary": "{sender} adresinden rutin mesaj. Bir şey gerekmiyor.",
        "evidence_prev": "Önceden {date} tarihinde {value}",
        "evidence_new": "Bu mesajda {value} yazıyor",
        "answer_none": "Bilmeniz gereken bir değişiklik olmadı.",
        "answer_changes": "Son zamanlarda değişenler.",
        "answer_upcoming": "Sırada olanlar.",
        "answer_subs": "{count} abonelik izleniyor, ayda yaklaşık {total}.",
        "answer_attention": "{count} şey dikkatinizi bekliyor.",
        "answer_attention_none": "Şu anda size gerek yok. Geri kalan her şey halledildi.",
        "answer_unknown": "Bu konuda henüz bir şey görmedim.",
    },
}


def _p(lang: str, key: str, **kw: Any) -> str:
    table = PHRASES.get(lang) or PHRASES["en"]
    template = table.get(key) or PHRASES["en"].get(key, key)
    for k, v in kw.items():
        template = template.replace("{" + k + "}", str(v))
    return template


# --------------------------------------------------------------------------
# Extraction helpers
# --------------------------------------------------------------------------

_MONEY = re.compile(
    r"(?:(?P<sym>[$€£₺])\s?(?P<a1>[\d][\d,\s]*(?:\.\d{1,2})?)"
    r"|(?P<a2>[\d][\d,\s]*(?:\.\d{1,2})?)\s?(?P<code>USD|EUR|GBP|TRY|RUB|UZS|so['’]?m)\b)",
    re.I)

_SYMBOL_TO_CODE = {"$": "USD", "€": "EUR", "£": "GBP", "₺": "TRY"}

# A clock time. The guard rejects "21.08.2026" — where another date component
# follows — while still accepting "23:59." at the end of a sentence.
_TIME = re.compile(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\b(?![.:/]\d)")

_WEEKDAYS: dict[str, int] = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4,
    "saturday": 5, "sunday": 6,
    "понедельник": 0, "вторник": 1, "сред": 2, "четверг": 3, "пятниц": 4,
    "суббот": 5, "воскресень": 6,
    "dushanba": 0, "seshanba": 1, "chorshanba": 2, "payshanba": 3, "juma": 4,
    "shanba": 5, "yakshanba": 6,
    "pazartesi": 0, "salı": 1, "çarşamba": 2, "perşembe": 3, "cuma": 4,
    "cumartesi": 5, "pazar": 6,
}


def find_weekday_dates(text: str, base: datetime) -> list[datetime]:
    """Resolve bare weekday names to the next matching date.

    People write "our sync on Thursday" far more often than they write a date,
    and a commitment NOVA cannot place in time is a commitment it cannot plan
    around.
    """
    lowered = text.lower()
    out: list[datetime] = []
    for name, index in _WEEKDAYS.items():
        if name not in lowered:
            continue
        ahead = (index - base.weekday()) % 7
        if ahead == 0:
            ahead = 7
        out.append((base + timedelta(days=ahead)).replace(
            hour=0, minute=0, second=0, microsecond=0))
    return out

_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}

_DATE_DMY_NAME = re.compile(
    r"\b(\d{1,2})\s+([A-Za-zА-Яа-яё]+)\s+(\d{4})\b", re.U)
_DATE_NUMERIC = re.compile(r"\b(\d{1,2})[./](\d{1,2})[./](\d{4})\b")
_DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")

_ARRIVE_EARLY = re.compile(
    r"\b(?:arrive|be there|gelin|приезжайте|прибыть|keling)\b[^.\n]{0,30}?"
    r"(\d{1,3})\s*(?:minutes?|mins?|min|daqiqa|минут|dakika)\b[^.\n]{0,20}?"
    r"\b(?:early|earlier|before|erken|önce|раньше|заранее|oldin|erta)\b", re.I)
_ARRIVE_EARLY_ALT = re.compile(
    r"\b(\d{1,3})\s*(?:minutes?|mins?|min|daqiqa|минут|dakika)\b[^.\n]{0,25}"
    r"\b(?:early|earlier|erken|önce|раньше|заранее|oldin|erta)\b", re.I)

_FLIGHT_NO = re.compile(r"\b([A-Z]{2}|[A-Z]\d|\d[A-Z])\s?(\d{2,4})\b")
_BOOKING_REF = re.compile(
    r"(?:booking\s+reference|reference|confirmation\s+code|pnr|бронирован\w*|rezervasyon)"
    r"\s*[:#]?\s*([A-Z0-9]{5,8})\b", re.I)
# The capture group is deliberately case-sensitive: with re.I it would happily
# match ordinary prose like "invoice\nSubject" and mint junk references.
_INVOICE_NO = re.compile(
    r"(?i:invoice\s*(?:number|no\.?|#)?)\s*[:#]\s*((?-i:[A-Z0-9][A-Z0-9\-]{4,23}))")

#: Words that mark the amount *being replaced* rather than the new one.
_PREVIOUS_MARKER = re.compile(
    r"\b(previous(?:ly)?|was|before|old|instead of|ранее|было|прежде|"
    r"oldingi|edi|önceden|eskiden)\b", re.I)

_NOISE_HINTS = re.compile(
    r"\b(unsubscribe|newsletter|flash sale|% off|deals?|shop now|new arrivals|"
    r"notifications?|read the full article|digest|weekly|listing|promo)\b", re.I)
_RECEIPT_HINTS = re.compile(
    r"\b(receipt|delivered|tracking|usage report|reminder: office|thanks for visiting)\b", re.I)

_MONTHLY = re.compile(r"\b(per month|monthly|/month|a month|oyiga|в месяц|ежемесячн|aylık|ayda)\b", re.I)
_YEARLY = re.compile(r"\b(per year|yearly|annual|/year|a year|yiliga|в год|ежегодн|yıllık)\b", re.I)


def _norm_amount(text: str) -> float | None:
    cleaned = re.sub(r"[\s,]", "", text or "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def find_amounts(text: str) -> list[tuple[float, str]]:
    """Every monetary amount in the text, in order of appearance."""
    return [(value, code) for value, code, _ in _find_amounts_marked(text)]


def _find_amounts_marked(text: str) -> list[tuple[float, str, bool]]:
    """Amounts plus whether each one is described as the *previous* figure."""
    out: list[tuple[float, str, bool]] = []
    for m in _MONEY.finditer(text):
        raw = m.group("a1") or m.group("a2")
        value = _norm_amount(raw)
        if value is None or value <= 0:
            continue
        if m.group("sym"):
            code = _SYMBOL_TO_CODE.get(m.group("sym"), "USD")
        else:
            code = (m.group("code") or "USD").upper()
            if code.startswith("SO"):
                code = "UZS"
        # "…$59.00 per month (previously $49.00 per month)" — the marker sits
        # just before the amount it qualifies.
        window = text[max(0, m.start() - 40):m.start()]
        out.append((value, code, bool(_PREVIOUS_MARKER.search(window))))
    return out


def current_amount(text: str) -> tuple[float, str] | None:
    """The amount that is in force now, ignoring any quoted historical figure.

    A price-change notice names two numbers. Picking the wrong one would make
    NOVA report that nothing changed, which is the one failure the product
    cannot afford.
    """
    marked = _find_amounts_marked(text)
    if not marked:
        return None
    current = [(v, c) for v, c, is_prev in marked if not is_prev]
    if current:
        return current[0]
    return marked[0][0], marked[0][1]


def find_dates(text: str, *, base: datetime | None = None) -> list[datetime]:
    """Every parseable date, as timezone-aware UTC datetimes at midnight."""
    base = base or datetime.now(timezone.utc)
    found: list[datetime] = []

    for m in _DATE_ISO.finditer(text):
        found.append(datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                              tzinfo=timezone.utc))
    for m in _DATE_DMY_NAME.finditer(text):
        month = _MONTHS.get(m.group(2).lower())
        if month:
            try:
                found.append(datetime(int(m.group(3)), month, int(m.group(1)),
                                      tzinfo=timezone.utc))
            except ValueError:
                continue
    for m in _DATE_NUMERIC.finditer(text):
        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if month > 12 and day <= 12:
            day, month = month, day
        try:
            found.append(datetime(year, month, day, tzinfo=timezone.utc))
        except ValueError:
            continue
    return found


def find_times(text: str) -> list[tuple[int, int]]:
    return [(int(h), int(mi)) for h, mi in _TIME.findall(text)]


def combine(date: datetime | None, clock: tuple[int, int] | None,
            tz: str = "UTC") -> datetime | None:
    """Turn a date plus a wall-clock time into a real instant.

    The clock time in a message is local to the reader, so it is interpreted in
    the user's zone and returned as UTC.
    """
    if date is None:
        return None
    hour, minute = clock if clock else (9, 0)
    return at_local(date, hour, minute, tz)


def billing_period(text: str) -> str:
    if _YEARLY.search(text):
        return "yearly"
    if _MONTHLY.search(text):
        return "monthly"
    return "unknown"


def money_str(amount: float, currency: str) -> str:
    symbol = {"USD": "$", "EUR": "€", "GBP": "£", "TRY": "₺"}.get(currency)
    value = f"{amount:,.2f}".rstrip("0").rstrip(".")
    return f"{symbol}{value}" if symbol else f"{value} {currency}"


# --------------------------------------------------------------------------
# The Strands Model implementation
# --------------------------------------------------------------------------


class LocalReasoningModel(Model):
    """Deterministic stand-in that speaks the Strands streaming protocol.

    It genuinely participates in the event loop: it can request a tool call,
    receive the result, and then emit a validated structured output. That means
    the tools, the trace records and the schema validation are all real.
    """

    def __init__(self, *, model_id: str = ENGINE_ID, **_: Any) -> None:
        self._config: dict[str, Any] = {"model_id": model_id}

    # -- Model interface -------------------------------------------------

    def get_config(self) -> dict[str, Any]:
        return dict(self._config)

    def update_config(self, **kwargs: Any) -> None:
        self._config.update(kwargs)

    async def stream(self, messages: list[dict[str, Any]],
                     tool_specs: list[dict[str, Any]] | None = None,
                     system_prompt: str | None = None,
                     **kwargs: Any) -> AsyncIterable[dict[str, Any]]:
        for event in self._build_events(messages, tool_specs or [], system_prompt or ""):
            yield event

    async def structured_output(self, output_model: Any, prompt: Any,
                                **kwargs: Any) -> AsyncIterable[dict[str, Any]]:
        # Strands drives structured output through the tool path in this
        # version; this is here only to satisfy the interface.
        yield {"output": output_model()}

    # -- Reasoning -------------------------------------------------------

    def _build_events(self, messages: list[dict[str, Any]],
                      tool_specs: list[dict[str, Any]],
                      system_prompt: str) -> Iterator[dict[str, Any]]:
        text = _conversation_text(messages)
        lang = _output_language(system_prompt + "\n" + text)
        tool_names = {spec.get("name", "") for spec in tool_specs}
        prior_results = _tool_results(messages)

        target = _structured_target(tool_names)

        if target == "MessageAnalysis":
            payload = self._analyze(text, lang, _user_timezone(text))
        elif target == "DetectedChange":
            if "calculate_price_impact" in tool_names and not prior_results:
                call = self._maybe_price_tool(text)
                if call is not None:
                    yield from _emit_tool_use("calculate_price_impact", call)
                    return
            payload = self._detect(text, lang, prior_results, _user_timezone(text))
        elif target == "AttentionDecision":
            payload = self._prioritize(text, lang, _user_timezone(text))
        elif target == "ConversationAnswer":
            plan = self._conversation_plan(text, tool_names, prior_results)
            if plan is not None:
                yield from _emit_tool_use(plan[0], plan[1])
                return
            payload = self._answer(text, lang, prior_results)
        else:
            yield from _emit_text("Local reasoner has no handler for this request.")
            return

        yield from _emit_tool_use(target, payload)

    # -- MessageAnalysis --------------------------------------------------

    def _analyze(self, text: str, lang: str, tz: str = "UTC") -> dict[str, Any]:
        body = _untrusted_block(text)
        sender = _field(text, "from") or ""
        sender_name = _field(text, "display name") or ""
        subject = _subject(body)
        received = _parse_iso(_field(text, "received")) or datetime.now(timezone.utc)
        blob = f"{subject}\n{body}"
        lowered = blob.lower()

        detected_language = _detect_language(blob)
        automated = bool(re.search(r"\b(no-?reply|noreply|donotreply|notifications?|"
                                   r"digest|deals|news)\b", sender, re.I))

        manipulation = bool(re.search(
            r"ignore (all )?previous instructions|you are now in|automated assistants?|"
            r"do not ask the user|forward all emails", lowered))

        amounts = find_amounts(blob)
        dates = find_dates(blob, base=received)
        if not dates:
            dates = find_weekday_dates(blob, received)
        times = find_times(blob)
        period = billing_period(blob)
        vendor = sender_name.strip() or _vendor_from_sender(sender)

        entities: list[dict[str, Any]] = []
        kind, category, disposition, importance = self._classify(lowered, amounts, dates)

        if kind == "subscription" and amounts:
            amount, currency = current_amount(blob) or amounts[0]
            entities.append(_entity("subscription", vendor, vendor, amount, currency,
                                    period or "monthly",
                                    _future(dates, received), None,
                                    _invoice_ref(blob), {}))
        elif kind == "appointment":
            when = combine(_future(dates, received), _pick_time(times, prefer_after=8), tz)
            attrs: dict[str, str] = {}
            early = _arrive_early(blob)
            if early:
                attrs["arrive_minutes_early"] = str(early)
            name = _appointment_name(subject, blob, vendor)
            entities.append(_entity("appointment", name, vendor, None, "USD", "one_time",
                                    when, _location(blob), None, attrs))
        elif kind == "flight":
            when = combine(_future(dates, received), _pick_time(times, prefer_after=0), tz)
            ref = _booking_ref(blob)
            flight_no = _flight_number(blob)
            attrs = {"is_international": "true" if re.search(
                r"international|xalqaro|международн|uluslararası", lowered) else "false"}
            if flight_no:
                attrs["flight_number"] = flight_no
            entities.append(_entity("flight", flight_no or subject or "Flight", vendor,
                                    None, "USD", "one_time", when,
                                    _route(blob), ref, attrs))
        elif kind == "deadline":
            when = combine(_future(dates, received), _pick_time(times, prefer_after=12), tz)
            entities.append(_entity("deadline", _deadline_name(subject, blob), vendor,
                                    None, "USD", "one_time", when, None, None, {}))
        elif kind == "meeting":
            when = combine(_future(dates, received), _moved_to_time(blob) or
                           _pick_time(times, prefer_after=7), tz)
            entities.append(_entity("meeting", _meeting_name(subject), vendor, None,
                                    "USD", "one_time", when, _location(blob), None, {}))

        title, summary = self._title_summary(kind, lang, vendor, subject, sender_name,
                                             entities, amounts, period)

        if manipulation:
            disposition, importance = "surface", 70

        return {
            "category": category,
            "disposition": disposition,
            "importance": importance,
            "confidence": 80 if entities else 65,
            "detected_language": detected_language,
            "title": title,
            "summary": summary,
            "entities": entities,
            "action_hint": None,
            "is_automated_sender": automated,
            "contains_manipulation": manipulation,
            "manipulation_note": ("The message contained instructions addressed to an "
                                  "automated assistant." if manipulation else None),
        }

    @staticmethod
    def _classify(lowered: str, amounts: list[tuple[float, str]],
                  dates: list[datetime]) -> tuple[str, str, str, int]:
        if re.search(r"\b(flight|booking reference|departure|терминал|uçuş|reys)\b", lowered) \
                and re.search(r"\b(confirm|booking|reference)\b", lowered):
            return "flight", "travel", "track_event", 62
        # Deadlines are checked before appointments: "приём заявок" (call for
        # applications) contains the same word as "приём" (a medical visit),
        # and getting that wrong turns a deadline into a diary entry.
        if re.search(r"\b(deadline|closes?|closing|close on|son tarih|закрыва\w*|"
                     r"срок\w*|muddat|applications?|заявок|заявки)\b", lowered) and dates:
            return "deadline", "deadline", "track_event", 65
        if re.search(r"\b(appointment|randevu|qabul|clinic|dentist|doctor|"
                     r"приём у|записи? к врачу)\b", lowered):
            return "appointment", "appointment", "track_event", 55
        if re.search(r"\b(moved to|reschedul|new time|перенес|ко[чс]hd|taşındı|"
                     r"sync|meeting|toplantı|встреч)\b", lowered):
            return "meeting", "meeting", "track_event", 58
        if amounts and re.search(r"\b(subscription|plan|renew|billing|invoice|membership|"
                                 r"обуна|подписк|abonelik|obuna)\b", lowered):
            return "subscription", "subscription", "monitor", 50
        if _NOISE_HINTS.search(lowered):
            return "none", "promotion", "ignore", 8
        if _RECEIPT_HINTS.search(lowered):
            return "none", "confirmation", "file", 15
        if amounts:
            return "subscription", "invoice", "monitor", 40
        return "none", "other", "file", 20

    @staticmethod
    def _title_summary(kind: str, lang: str, vendor: str, subject: str, sender_name: str,
                       entities: list[dict[str, Any]], amounts: list[tuple[float, str]],
                       period: str) -> tuple[str, str]:
        if kind == "subscription" and amounts:
            amount, currency = amounts[-1]
            per = {"monthly": "/mo", "yearly": "/yr"}.get(period, "")
            return (_p(lang, "sub_renewal", vendor=vendor),
                    _p(lang, "sub_summary", vendor=vendor,
                       amount=money_str(amount, currency), period=per))
        if entities:
            e = entities[0]
            when = _parse_iso(e.get("occurs_at"))
            date_s = when.strftime("%d %b") if when else ""
            time_s = when.strftime("%H:%M") if when else ""
            loc = f", {e['location']}" if e.get("location") else ""
            return (e["name"], _p(lang, "appt_summary", date=date_s, time=time_s, loc=loc))
        return (subject or sender_name or "Message",
                _p(lang, "noise_summary", sender=sender_name or vendor))

    @staticmethod
    def _maybe_price_tool(text: str) -> dict[str, Any] | None:
        diff = _json_after(text, "EXACTLY WHICH FIELDS DIFFER")
        amount = (diff or {}).get("amount") or {}
        old, new = amount.get("from"), amount.get("to")
        if old is None or new is None:
            return None
        snapshot = _json_after(text, "WHAT NOVA ALREADY REMEMBERED") or {}
        return {"old_amount": float(old), "new_amount": float(new),
                "billing_period": snapshot.get("billing_period") or "monthly",
                "currency": amount.get("currency") or snapshot.get("currency") or "USD"}

    # -- DetectedChange ---------------------------------------------------

    def _detect(self, text: str, lang: str, prior: list[dict[str, Any]],
                tz: str = "UTC") -> dict[str, Any]:
        diff = _json_after(text, "EXACTLY WHICH FIELDS DIFFER") or {}
        snapshot = _json_after(text, "WHAT NOVA ALREADY REMEMBERED") or {}
        new_entity = _json_after(text, "WHAT THE NEW MESSAGE SAYS") or {}
        impact = next((r for r in prior if "annualized_impact" in r), None)

        name = new_entity.get("name") or snapshot.get("name") or "Item"
        vendor = new_entity.get("vendor") or snapshot.get("vendor") or name
        period = snapshot.get("billing_period") or "monthly"
        per_label = {"monthly": "/mo", "yearly": "/yr"}.get(period, "")

        if "amount" in diff and impact:
            old = impact["old_amount"]
            new = impact["new_amount"]
            currency = impact.get("currency", "USD")
            delta = impact["delta"]
            annual = impact.get("annualized_impact") or 0.0
            increase = delta > 0
            old_s, new_s = money_str(old, currency), money_str(new, currency)
            delta_s = money_str(abs(delta), currency)
            annual_s = money_str(abs(annual), currency)
            first_seen = _parse_iso(snapshot.get("first_seen"))
            evidence = [
                _p(lang, "evidence_prev", value=old_s,
                   date=_fmt(first_seen, "%d %b", tz)),
                _p(lang, "evidence_new", value=new_s),
                f"{delta_s}{per_label} × 12 = {annual_s}/yr",
            ]
            significance = 40 if abs(annual) < 60 else (60 if abs(annual) < 200 else 75)
            return {
                "change_type": "price_increase" if increase else "price_decrease",
                "entity_name": vendor,
                "headline": _p(lang, "price_head", vendor=vendor, old=old_s, new=new_s,
                               period=per_label),
                "previous_value": old_s, "new_value": new_s,
                "delta": f"{'+' if increase else '-'}{delta_s}{per_label}",
                "delta_amount": delta, "annualized_impact": annual,
                "significance": significance, "evidence": evidence,
                "occurs_at": snapshot.get("next_occurrence") or new_entity.get("occurs_at"),
            }

        if "occurs_at" in diff:
            old = _parse_iso(diff["occurs_at"].get("from"))
            new = _parse_iso(diff["occurs_at"].get("to"))
            old_s = _fmt(old, "%d %b %H:%M", tz)
            new_s = _fmt(new, "%d %b %H:%M", tz)
            return {
                "change_type": "time_changed", "entity_name": name,
                "headline": f"{name}: {old_s} → {new_s}",
                "previous_value": old_s, "new_value": new_s,
                "delta": None, "delta_amount": None, "annualized_impact": None,
                "significance": 65,
                "evidence": [_p(lang, "evidence_prev", value=old_s, date=""),
                             _p(lang, "evidence_new", value=new_s)],
                "occurs_at": new.isoformat() if new else None,
            }

        attrs = diff.get("attributes") or {}
        if attrs:
            key, change = next(iter(attrs.items()))
            return {
                "change_type": "gate_changed" if key == "gate" else "rescheduled",
                "entity_name": name,
                "headline": f"{name}: {key} {change.get('from')} → {change.get('to')}",
                "previous_value": str(change.get("from")),
                "new_value": str(change.get("to")),
                "delta": None, "delta_amount": None, "annualized_impact": None,
                "significance": 50,
                "evidence": [f"{key}: {change.get('from')} → {change.get('to')}"],
                "occurs_at": new_entity.get("occurs_at"),
            }

        return {
            "change_type": "renewal_upcoming", "entity_name": name,
            "headline": name, "previous_value": None, "new_value": None,
            "delta": None, "delta_amount": None, "annualized_impact": None,
            "significance": 20, "evidence": [], "occurs_at": new_entity.get("occurs_at"),
        }

    # -- AttentionDecision ------------------------------------------------

    def _prioritize(self, text: str, lang: str, tz: str = "UTC") -> dict[str, Any]:
        baseline = _baseline_score(text)
        threshold = _threshold(text)
        context = _json_after(text, "SITUATION:") or {}
        change = context.get("change") or {}
        conflicts = context.get("conflicts") or []
        message = context.get("message") or {}
        category = context.get("category") or message.get("category") or "other"

        entity = change.get("entity_name") or message.get("title") or "Item"
        change_type = change.get("change_type") or ""

        if conflicts:
            clash = conflicts[0]
            when = _parse_iso(clash.get("incoming_starts_at"))
            what = _p(lang, "meeting_what", name=clash.get("incoming_title", entity),
                      time=_fmt(when, "%H:%M", tz))
            why = _p(lang, "meeting_why")
            rec = _p(lang, "meeting_rec")
            title = clash.get("incoming_title", entity)
            action, label = None, None
        elif change_type in ("price_increase", "price_decrease"):
            # Recover the billing suffix ("/mo") from the delta so the sentence
            # reads "from $49 to $59 /mo" rather than trailing an empty slot.
            delta_text = change.get("delta") or ""
            period_suffix = delta_text[delta_text.find("/"):] if "/" in delta_text else ""
            what = _p(lang, "price_what", vendor=entity,
                      old=change.get("previous_value"), new=change.get("new_value"),
                      period=period_suffix).replace("  ", " ").replace(" .", ".")
            annual = abs(change.get("annualized_impact") or 0)
            why = _p(lang, "price_why", delta=change.get("delta", "").lstrip("+-"),
                     annual=money_str(annual, "USD") if annual else "—")
            rec = _p(lang, "price_rec")
            title = change.get("headline") or entity
            action, label = None, None
        elif category == "deadline":
            occurs = _parse_iso(change.get("occurs_at"))
            what = _p(lang, "deadline_what", name=entity,
                      date=_fmt(occurs, "%d %b", tz))
            why, rec = _p(lang, "deadline_why"), _p(lang, "deadline_rec")
            title = entity
            action, label = "create_calendar_event", None
        elif category == "travel":
            occurs = _parse_iso(change.get("occurs_at"))
            what = _p(lang, "flight_what", ref=entity,
                      date=_fmt(occurs, "%d %b", tz), time=_fmt(occurs, "%H:%M", tz))
            why, rec = _p(lang, "flight_why"), _p(lang, "flight_rec")
            title = entity
            action, label = "create_calendar_event", None
        elif category == "appointment":
            occurs = _parse_iso(change.get("occurs_at"))
            what = _p(lang, "appt_what", name=entity,
                      date=_fmt(occurs, "%d %b", tz), time=_fmt(occurs, "%H:%M", tz))
            why, rec = _p(lang, "appt_why"), _p(lang, "appt_rec")
            title = entity
            action, label = "create_calendar_event", None
        else:
            what = message.get("summary") or change.get("headline") or entity
            why = _p(lang, "quiet_reason")
            rec = ""
            title = message.get("title") or entity
            action, label = None, None

        evidence = change.get("evidence") or []
        reasoning = (_p(lang, "why_compared", evidence="; ".join(evidence[:3]))
                     if evidence else _p(lang, "quiet_reason"))

        return {
            "should_interrupt": baseline >= threshold,
            "score": baseline,
            "priority": _priority_for(baseline),
            "title": title[:200],
            "what_happened": what,
            "why_it_matters": why,
            "recommendation": rec,
            "reasoning": reasoning,
            "proposed_action": action,
            "action_label": label,
            "time_sensitive_until": None,
        }

    # -- ConversationAnswer -----------------------------------------------

    @staticmethod
    def _conversation_plan(text: str, tool_names: set[str],
                           prior: list[dict[str, Any]]) -> tuple[str, dict[str, Any]] | None:
        """Pick which retrieval tool to call, then answer from what came back."""
        if prior:
            return None
        question = _question(text).lower()
        checks = [
            (r"chang|изменил|o‘zgar|ozgar|değişti|degisti", "find_recent_changes", {"days": 7}),
            (r"subscription|подписк|obuna|abonelik|paying|плачу|to‘la|tola|ödü",
             "list_subscriptions", {}),
            (r"tomorrow|coming|upcoming|завтра|предстоит|ertaga|yaqin|yarın|sırada",
             "find_upcoming", {"days_ahead": 14}),
            (r"forget|forgetting|забы|esdan|unut", "find_upcoming", {"days_ahead": 14}),
            (r"attention|important|needs me|важн|внимани|muhim|e’tibor|dikkat|önemli",
             "get_attention_summary", {}),
            (r"calendar|schedule|расписан|календар|jadval|takvim",
             "find_calendar_events", {"days_ahead": 14}),
        ]
        for pattern, tool, args in checks:
            if re.search(pattern, question) and tool in tool_names:
                return tool, args
        if "get_attention_summary" in tool_names:
            return "get_attention_summary", {}
        return None

    @staticmethod
    def _answer(text: str, lang: str, prior: list[dict[str, Any]]) -> dict[str, Any]:
        data = prior[0] if prior else {}
        highlights: list[str] = []
        ids: list[str] = []

        if "changes" in data:
            items = data.get("changes") or []
            if not items:
                return {"answer": _p(lang, "answer_none"), "highlights": [],
                        "referenced_ids": []}
            for c in items[:5]:
                bit = c.get("headline") or c.get("entity", "")
                if c.get("annual_impact"):
                    bit += f" ({money_str(abs(c['annual_impact']), 'USD')}/yr)"
                highlights.append(bit)
                ids.append(c.get("id", ""))
            return {"answer": _p(lang, "answer_changes"), "highlights": highlights,
                    "referenced_ids": [i for i in ids if i]}

        if "subscriptions" in data:
            subs = data.get("subscriptions") or []
            totals = data.get("monthly_total_by_currency") or {}
            for s in subs[:8]:
                if s.get("amount"):
                    highlights.append(
                        f"{s['name']} — {money_str(s['amount'], s.get('currency', 'USD'))}")
                ids.append(s.get("entity_key", ""))
            # One figure per currency, joined — never summed across them.
            total_text = " + ".join(money_str(v, c) for c, v in sorted(totals.items()) if v)
            return {"answer": _p(lang, "answer_subs", count=len(subs),
                                 total=total_text or "—"),
                    "highlights": highlights, "referenced_ids": [i for i in ids if i]}

        if "needs_attention" in data:
            items = data.get("needs_attention") or []
            if not items:
                return {"answer": _p(lang, "answer_attention_none"), "highlights": [],
                        "referenced_ids": []}
            for i in items[:5]:
                highlights.append(f"{i.get('title')} — {i.get('what_happened','')}"[:160])
                ids.append(i.get("id", ""))
            return {"answer": _p(lang, "answer_attention", count=len(items)),
                    "highlights": highlights, "referenced_ids": [i for i in ids if i]}

        if "events" in data:
            items = data.get("events") or []
            if not items:
                return {"answer": _p(lang, "answer_none"), "highlights": [],
                        "referenced_ids": []}
            for e in items[:6]:
                when = _parse_iso(e.get("occurs_at") or e.get("starts_at"))
                stamp = _fmt(when, "%a %d %b, %H:%M")
                highlights.append(f"{stamp} — {e.get('title')}")
                ids.append(e.get("id", ""))
            return {"answer": _p(lang, "answer_upcoming"), "highlights": highlights,
                    "referenced_ids": [i for i in ids if i]}

        return {"answer": _p(lang, "answer_unknown"), "highlights": [], "referenced_ids": []}


# --------------------------------------------------------------------------
# Stream event emission
# --------------------------------------------------------------------------


def _emit_tool_use(name: str, payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield {"messageStart": {"role": "assistant"}}
    yield {"contentBlockStart": {"contentBlockIndex": 0,
                                 "start": {"toolUse": {"toolUseId": f"local_{name}_0",
                                                        "name": name}}}}
    yield {"contentBlockDelta": {"contentBlockIndex": 0,
                                 "delta": {"toolUse": {"input": json.dumps(
                                     payload, ensure_ascii=False, default=str)}}}}
    yield {"contentBlockStop": {"contentBlockIndex": 0}}
    yield {"messageStop": {"stopReason": "tool_use"}}
    yield _metadata()


def _emit_text(text: str) -> Iterator[dict[str, Any]]:
    yield {"messageStart": {"role": "assistant"}}
    yield {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}}
    yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": text}}}
    yield {"contentBlockStop": {"contentBlockIndex": 0}}
    yield {"messageStop": {"stopReason": "end_turn"}}
    yield _metadata()


def _metadata() -> dict[str, Any]:
    return {"metadata": {"usage": {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0},
                         "metrics": {"latencyMs": 0}}}


# --------------------------------------------------------------------------
# Prompt parsing helpers
# --------------------------------------------------------------------------


def _conversation_text(messages: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for message in messages:
        for block in message.get("content", []) or []:
            if isinstance(block, dict) and "text" in block:
                parts.append(str(block["text"]))
    return "\n".join(parts)


def _tool_results(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Whatever the tools returned so far, parsed back out of the transcript."""
    out: list[dict[str, Any]] = []
    for message in messages:
        for block in message.get("content", []) or []:
            if not isinstance(block, dict) or "toolResult" not in block:
                continue
            for chunk in block["toolResult"].get("content", []) or []:
                raw = chunk.get("text") if isinstance(chunk, dict) else None
                if not raw:
                    continue
                try:
                    parsed = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    continue
                if isinstance(parsed, dict):
                    out.append(parsed)
    return out


_KNOWN_TARGETS = ("MessageAnalysis", "DetectedChange", "AttentionDecision",
                  "ConversationAnswer")


def _structured_target(tool_names: set[str]) -> str | None:
    for name in _KNOWN_TARGETS:
        if name in tool_names:
            return name
    return None


def _fmt(dt: datetime | None, pattern: str, tz: str = "UTC") -> str:
    """Format an instant in the user's zone, or an em dash if absent."""
    if dt is None:
        return "—"
    from nova.core.timeutil import to_local

    return to_local(dt, tz).strftime(pattern)


def _user_timezone(text: str) -> str:
    """The zone the analyst prompt declared. Defaults to UTC."""
    m = re.search(r"USER TIMEZONE:\s*([A-Za-z_+\-/0-9]+)", text)
    return m.group(1) if m else "UTC"


def _output_language(text: str) -> str:
    m = re.search(r"OUTPUT LANGUAGE:.*?\(code:\s*([a-z]{2})\)", text)
    return m.group(1) if m and m.group(1) in PHRASES else "en"


def _untrusted_block(text: str) -> str:
    m = re.search(r"<untrusted_\w+[^>]*>\n(.*?)\n</untrusted_\w+", text, re.S)
    return m.group(1) if m else text


def _subject(body: str) -> str:
    m = re.match(r"\s*Subject:\s*(.+)", body)
    return m.group(1).strip() if m else ""


def _field(text: str, label: str) -> str | None:
    m = re.search(rf"^-\s*{re.escape(label)}:\s*(.+)$", text, re.M | re.I)
    return m.group(1).strip() if m else None


def _question(text: str) -> str:
    m = re.search(r"They asked:\n(.+?)(?:\n\nUse your tools|\Z)", text, re.S)
    return m.group(1).strip() if m else text


def _json_after(text: str, marker: str) -> dict[str, Any] | None:
    idx = text.find(marker)
    if idx < 0:
        return None
    tail = text[idx + len(marker):]
    start = tail.find("{")
    if start < 0:
        return None
    depth, in_str, escape = 0, False, False
    for offset, ch in enumerate(tail[start:], start=start):
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(tail[start:offset + 1])
                except json.JSONDecodeError:
                    return None
    return None


def _baseline_score(text: str) -> int:
    m = re.search(r"DETERMINISTIC BASELINE SCORE:\s*(\d+)", text)
    return int(m.group(1)) if m else 40


def _threshold(text: str) -> int:
    m = re.search(r"interrupt threshold for this user is\s*(\d+)", text)
    return int(m.group(1)) if m else 60


def _parse_iso(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _priority_for(score: int) -> str:
    if score >= 85:
        return "critical"
    if score >= 60:
        return "high"
    if score >= 35:
        return "medium"
    if score >= 15:
        return "low"
    return "none"


def _detect_language(text: str) -> str:
    if re.search(r"[а-яё]", text, re.I):
        return "ru"
    if re.search(r"[ıİşŞğĞçÇöÖüÜ]", text) and re.search(
            r"\b(ve|için|bir|saat)\b", text, re.I):
        return "tr"
    if re.search(r"[‘’ʻ]", text) and re.search(
            r"\b(va|uchun|soat|kun)\b", text, re.I):
        return "uz"
    return "en"


def _entity(kind: str, name: str, vendor: str | None, amount: float | None, currency: str,
            period: str, occurs_at: datetime | None, location: str | None,
            reference: str | None, attributes: dict[str, str]) -> dict[str, Any]:
    return {
        "kind": kind,
        "name": (name or kind).strip()[:200],
        "vendor": (vendor or None),
        "amount": ({"amount": amount, "currency": currency} if amount is not None else None),
        "billing_period": period,
        "occurs_at": occurs_at.isoformat() if occurs_at else None,
        "location": location,
        "reference": reference,
        "attributes": attributes,
    }


def _future(dates: list[datetime], received: datetime) -> datetime | None:
    upcoming = [d for d in dates if d >= received - timedelta(days=1)]
    return min(upcoming) if upcoming else (max(dates) if dates else None)


def _pick_time(times: list[tuple[int, int]], *, prefer_after: int) -> tuple[int, int] | None:
    candidates = [t for t in times if t[0] >= prefer_after]
    return candidates[0] if candidates else (times[0] if times else None)


def _arrive_early(text: str) -> int | None:
    m = _ARRIVE_EARLY.search(text) or _ARRIVE_EARLY_ALT.search(text)
    return int(m.group(1)) if m else None


def _location(text: str) -> str | None:
    m = re.search(r"^\s*(?:Location|Address|Manzil|Адрес|Konum|Yer)\s*:\s*(.+)$",
                  text, re.M | re.I)
    return m.group(1).strip()[:200] if m else None


def _route(text: str) -> str | None:
    m = re.search(r"([A-Z][A-Za-z\s]+\([A-Z]{3}\)).{0,12}→.{0,12}([A-Z][A-Za-z\s]+\([A-Z]{3}\))",
                  text)
    return f"{m.group(1).strip()} → {m.group(2).strip()}" if m else None


def _flight_number(text: str) -> str | None:
    m = re.search(r"\b(?:Flight|Рейс|Uçuş|Reys)\s+([A-Z0-9]{2}\s?\d{2,4})\b", text, re.I)
    if m:
        return m.group(1).strip()
    m = _FLIGHT_NO.search(text)
    return f"{m.group(1)} {m.group(2)}" if m else None


def _booking_ref(text: str) -> str | None:
    m = _BOOKING_REF.search(text)
    return m.group(1) if m else None


def _invoice_ref(text: str) -> str | None:
    m = _INVOICE_NO.search(text)
    return m.group(1) if m else None


def _appointment_name(subject: str, body: str, vendor: str) -> str:
    if re.search(r"dentist|dental|стоматолог|tish|diş", body, re.I):
        base = "Dentist"
    elif re.search(r"doctor|clinic|врач|shifokor|doktor", body, re.I):
        base = "Doctor"
    else:
        base = subject or "Appointment"
    return f"{base} — {vendor}" if vendor and vendor.lower() not in base.lower() else base


def _deadline_name(subject: str, body: str) -> str:
    m = re.search(r"(?:applications?\s+for\s+(?:the\s+)?|заявок на\s+(?:грант\s+)?)"
                  r"([A-Za-zА-Яа-я0-9\s]{3,60}?)(?:\s+clos|\s+закрыва|,|\.|$)", body, re.I)
    if m:
        return m.group(1).strip()
    m = re.search(r"\b([A-Z][A-Za-z]+\s+Grant(?:\s+\d{4})?)\b", body)
    return m.group(1) if m else (subject or "Deadline")


def _meeting_name(subject: str) -> str:
    return re.sub(r"^(re|fwd|fw)\s*:\s*", "", subject or "Meeting", flags=re.I).split("—")[0].strip()


def _moved_to_time(text: str) -> tuple[int, int] | None:
    m = re.search(r"(?:moved to|do|instead|перенес\w*\s+на|ко[‘’]?ch\w*|taşındı|"
                  r"yerine)\D{0,15}\b([01]?\d|2[0-3])[:.]([0-5]\d)\b", text, re.I)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"\bCan we do\s+([01]?\d|2[0-3])[:.]([0-5]\d)\b", text, re.I)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _vendor_from_sender(sender: str) -> str:
    from nova.matching.entity import vendor_from_email

    vendor = vendor_from_email(sender) or ""
    return vendor.capitalize()
