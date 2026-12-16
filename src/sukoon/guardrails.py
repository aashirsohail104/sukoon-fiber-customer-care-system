"""Deterministic guardrails, safe messages, and PII redaction helpers.

The off-topic matcher is intentionally a small, documented pattern list — a
limited first layer that protects the common cases without spending a model
call. It is NOT a complete natural-language classifier; ambiguous messages
continue to LLM triage, which may still choose the ``refuse`` route.
"""

from __future__ import annotations

import re
from typing import Any

# ---------------------------------------------------------------------------
# Fixed, customer-safe messages
# ---------------------------------------------------------------------------

FIXED_REFUSAL = (
    "I can help only with Sukoon Fiber service, complaints, tickets, and billing. "
    "I can't help with that request. If you have an internet or billing issue, "
    "please tell me what's happening."
)
FIXED_REFUSAL_ROMAN_URDU = (
    "Main sirf Sukoon Fiber service, complaints, tickets aur billing mein madad kar sakta hoon. "
    "Is request mein madad nahi kar sakta. Agar internet ya billing ka masla hai to bataen."
)
SAFE_BUSY = "Our system is busy. Please try again in a minute."
SAFE_TOOL_ERROR = SAFE_BUSY
SAFE_MODEL_ERROR = SAFE_BUSY


# Strong Roman Urdu markers (words that are not ordinary English service terms).
# Used only to choose reply language; never used to weaken safety or DB rules.
ROMAN_URDU_STRONG_REGEX = re.compile(
    r"\b(?:"
    r"mera|meri|mere|mujhe|mujhay|hamara|hamari|"
    r"nahi|nahin|nai|hai|hain|tha|thi|hoon|hun|"
    r"kya|kyaa|kaise|kaisay|kab|kahan|kyun|kyon|"
    r"karo|karna|karen|kar|karain|batao|bataen|bata|"
    r"shukriya|salam|assalam|assalamualaikum|"
    r"chal|chala|raha|rahi|rahe|band|gaya|gayi|"
    r"kitna|kitne|kitni|paisa|paise|mahina|mahine|"
    r"jaldi|madad|theek|thik|acha|achha|lekin|magar|"
    r"aaj|kal|shaam|sham|subah|dopahar|raat|"
    r"bijli|barish|yaar|bhai|please\s+mera|mera\s+bill|"
    r"internet\s+nahi|net\s+nahi|bill\s+nahi|ticket\s+nahi"
    r")\b",
    re.IGNORECASE,
)


def is_roman_urdu(text: str) -> bool:
    """Return True when the message contains clear Roman Urdu markers."""

    if not isinstance(text, str):
        return False
    cleaned = text.strip()
    if not cleaned:
        return False
    return bool(ROMAN_URDU_STRONG_REGEX.search(cleaned))

def customer_safe_text(text: str) -> str:
    """Replace internal middleware/limit diagnostics with the fixed safe message.

    ``ModelCallLimitMiddleware(exit_behavior='end')`` injects an internal
    diagnostic message ("Model call limits exceeded: run limit (6/6)") when a
    specialist exhausts its call budget. That text is not customer-facing, so
    every display/history boundary maps it to ``SAFE_MODEL_ERROR``.
    """

    cleaned = text.strip() if isinstance(text, str) else ""
    if cleaned.lower().startswith("model call limits exceeded"):
        return SAFE_MODEL_ERROR
    return cleaned


OUTAGE_CHECK_UNAVAILABLE_FACT = (
    "Outage check is temporarily unavailable. Do not invent outage facts; "
    "tell the customer our system is busy and to try again in a minute."
)
TICKETS_CHECK_UNAVAILABLE_FACT = (
    "Ticket check is temporarily unavailable. Do not invent ticket facts; "
    "tell the customer our system is busy and to try again in a minute."
)

# ---------------------------------------------------------------------------
# PII patterns (synthetic format)
# ---------------------------------------------------------------------------

# CNIC: five digits, hyphen, seven digits, hyphen, one digit, e.g. 12345-1234567-1.
CNIC_PATTERN = r"\b\d{5}-\d{7}-\d\b"
CNIC_REGEX = re.compile(CNIC_PATTERN)

# Pragmatic email matcher for model-input redaction. PIIMiddleware also ships
# its own built-in email detector.
EMAIL_PATTERN = r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
EMAIL_REGEX = re.compile(EMAIL_PATTERN)

REDACTED_CNIC = "[REDACTED_CNIC]"
REDACTED_EMAIL = "[REDACTED_EMAIL]"


def redact_pii(text: str) -> str:
    """Mask email addresses and CNIC numbers with stable placeholders.

    Used at graph ingress before any message enters state/checkpoints. The
    same placeholders match LangChain's ``PIIMiddleware`` redaction output.
    """

    if not isinstance(text, str):
        text = str(text)
    masked = EMAIL_REGEX.sub(REDACTED_EMAIL, text)
    masked = CNIC_REGEX.sub(REDACTED_CNIC, masked)
    return masked


def detect_cnic(text: str) -> list[dict[str, Any]]:
    """Custom detector for LangChain PIIMiddleware matching CNIC numbers."""

    if not isinstance(text, str):
        return []
    return [
        {
            "type": "cnic",
            "value": match.group(0),
            "start": match.start(),
            "end": match.end(),
        }
        for match in CNIC_REGEX.finditer(text)
    ]


# ---------------------------------------------------------------------------
# Deterministic off-topic first layer
# ---------------------------------------------------------------------------

# Broad service vocabulary: if any of these appear, the message is never
# refused deterministically; it proceeds to triage (which may still refuse).
SERVICE_DOMAIN_REGEX = re.compile(
    r"\b(?:"
    r"internet|wi-?fi|broadband|fib(?:er|re)|connection|disconnect(?:ed|ion)?|reconnect|"
    r"slow|speed|speeds|mbps|ping|latency|buffering|stream(?:ing)?|"
    r"outage|down|offline|online|signal|network|router|modem|onu|"
    r"ticket|tickets|complaint|complaints|complain|status|update|resolution|resolve[ds]?|restore[ds]?|"
    r"bill|billing|invoice|payment|pay|paid|charge[sd]?|overcharg(?:e|ed|ing)|"
    r"credit|refund|adjustment|reimburse(?:ment)?|"
    r"plan|plans|package|subscription|monthly|fee|fees|price|pricing|cost|charges|"
    r"visit|technician|technicians|engineer|installation|installed|relocat(?:e|ion)|shift|"
    r"upgrade|downgrade|cancel|suspend(?:ed|ension)?|"
    r"sukoon|service|account|data|gb|usage|password|"
    r"gulshan|clifton|dha|johar|f-?11|g-?11|karachi|lahore|islamabad|"
    r"area|address|problem|issue|broken|not working|fix|help|support|"
    r"hello|hi|salam|assalam|thanks|thank you"
    r")\b",
    re.IGNORECASE,
)

# Clearly unrelated topics: jokes, cricket scores, essays/homework, trivia,
# recipes, coding help, entertainment, travel, general knowledge.
OFF_TOPIC_REGEX = re.compile(
    r"\b(?:"
    r"jokes?|funny|riddles?|memes?|"
    r"essays?|homework|assignments?|thesis|dissertation|"
    r"recipes?|cook(?:ing)?|bake|baking|"
    r"cricket|football|soccer|fifa|tennis|match\s+score|score\s+of|scores?|who\s+won|"
    r"capital\s+of|president\s+of|prime\s+minister|history\s+of|population\s+of|"
    r"weather|forecast|horoscope|astrology|"
    r"movies?|films?|songs?|lyrics?|poems?|novel|"
    r"translate|translation|"
    r"coding|code|python|javascript|java|html|sql|programming|debug(?:ging)?|algorithm|"
    r"stocks?|bitcoin|crypto(?:currency)?|share\s+market|"
    r"algebra|geometry|calculus|equation|multiplication|"
    r"video\s+games?|gaming|chess|"
    r"flights?|hotels?|holiday|vacation|travel|tourist|visa|"
    r"doctors?|medicines?|medicine|symptoms?|diagnosis|diet|gym|"
    r"lyrics?"
    r")\b",
    re.IGNORECASE,
)


def is_obviously_off_topic(text: str) -> bool:
    """Return True only for clear off-topic requests with no service wording.

    Limited pattern layer; ambiguous messages return False and go to triage.
    """

    if not isinstance(text, str):
        return False
    cleaned = text.strip()
    if not cleaned:
        return False
    if SERVICE_DOMAIN_REGEX.search(cleaned):
        return False
    return bool(OFF_TOPIC_REGEX.search(cleaned))


# Clear ticket-status inquiries can be answered by the plain Python status
# node with zero model calls. This stays narrow: any fault/billing wording
# sends the message through LLM triage instead, so mixed messages are not
# misrouted. It is a convenience shortcut, not a general intent classifier.
STATUS_INTENT_REGEX = re.compile(
    r"\b(?:status|updates?|updated|track(?:ing)?|progress|latest|"
    r"any\s+news|what(?:'s|\s+is)\s+happening)\b",
    re.IGNORECASE,
)
TICKET_WORD_REGEX = re.compile(r"\b(?:tickets?|complaints?)\b", re.IGNORECASE)
FAULT_OR_BILLING_WORD_REGEX = re.compile(
    r"\b(?:"
    r"internet|wi-?fi|broadband|fib(?:er|re)|connection|disconnect(?:ed|ion)?|"
    r"slow|speed|speeds|down|outage|offline|router|modem|onu|technician|visit|"
    r"bill|billing|invoice|payment|pay|paid|charge[sd]?|overcharg(?:e|ed|ing)|"
    r"credit|refund|adjustment|reimburse(?:ment)?|open\s+a\s+ticket|"
    r"create\s+a\s+ticket|new\s+ticket|lodge\s+a\s+complaint"
    r")\b",
    re.IGNORECASE,
)


# "billing complaint" / "billing ticket" names the ticket type in a status
# question; it is not a new billing request. Strip only that noun phrase when
# deciding whether the message is purely a status inquiry.
_STATUS_TOPIC_PHRASE_REGEX = re.compile(
    r"\b(?:billing|service|internet)\s+(?:complaints?|tickets?)\b",
    re.IGNORECASE,
)


EXPLICIT_TICKET_ID_REGEX = re.compile(
    r"(?:\b(?:tickets?|complaints?)\s*#?\s*(\d{3,})\b)|(?:#\s*(\d{3,})\b)",
    re.IGNORECASE,
)


def extract_explicit_ticket_id(text: str) -> int | None:
    """Return an explicit ticket number named in a message, if any."""

    if not isinstance(text, str):
        return None
    match = EXPLICIT_TICKET_ID_REGEX.search(text)
    if not match:
        return None
    raw = match.group(1) or match.group(2)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def is_clear_status_request(text: str) -> bool:
    """Return True for unambiguous ticket/complaint status questions only.

    Example: "Any update on my billing complaint?" is a pure status question
    and is answered by the deterministic ``status`` node (ticket 1003 for
    customer 7). Real billing actions ("I was charged twice", "please credit
    one month") still contain billing words and go through LLM triage.
    """

    if not isinstance(text, str):
        return False
    cleaned = text.strip()
    if not cleaned:
        return False
    if not TICKET_WORD_REGEX.search(cleaned):
        return False
    if not STATUS_INTENT_REGEX.search(cleaned):
        return False
    remainder = _STATUS_TOPIC_PHRASE_REGEX.sub(" ", cleaned)
    if FAULT_OR_BILLING_WORD_REGEX.search(remainder):
        return False
    return True
