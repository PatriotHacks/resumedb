"""Extra detectors for contact details and identifiers, shared by redaction AND the privacy gate
(redact.py), for resumes and job descriptions alike.

These are PATTERNS. They catch common written forms; they do not guarantee anonymity. Known gaps
include unlabelled personal names, employer or school names, unusual spellings of contact
details, other alphabets and anything split across lines. See docs/matcher-integration.md.
"""
from __future__ import annotations

import re
from typing import Callable, List, Tuple

# ---- email written to dodge scrapers -----------------------------------------------------------------
_AT = r"\s*(?:\[\s*at\s*\]|\(\s*at\s*\)|\{\s*at\s*\}|<\s*at\s*>)\s*"
_DOT = r"(?:\s*(?:\[\s*dot\s*\]|\(\s*dot\s*\)|\{\s*dot\s*\}|<\s*dot\s*>)\s*|\s+dot\s+|\.)"
OBFUSCATED_EMAIL_RE = re.compile(
    rf"(?<![\w.+-])[\w.+-]+(?:"                                        # one start per word run
    rf"{_AT}[\w-]+(?:{_DOT}[\w-]+)+"                                  # jo [at] x [dot] org
    r"|\s+at\s+[\w-]+(?:\s+dot\s+[\w-]+)+"                            # jo at x dot org
    r"|\s*@\s*[\w-]+(?:\s*\.\s*[\w-]+)*\s*\.\s*(?:com|org|net|io|dev|me|co|edu|uk|example)\b)",
    re.I)

# ---- bare domains and personal sites (no http://, no www.) -------------------------------------------
_TLDS = (r"(?:com|org|net|io|dev|me|app|co|ai|info|biz|xyz|tech|site|online|page|example|test|edu|gov|uk|"
         r"de|fr|ca|au|nl|se|ch|es|it|jp|br)")
BARE_DOMAIN_RE = re.compile(
    rf"(?<![\w@.-])(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+{_TLDS}(?![\w-]|\.\w)(?:/[^\s,;)\]]*)?", re.I)
# Product and library names that look like domains and are real job requirements.
TECH_DOTTED = {"asp.net", "ado.net", "vb.net", "ml.net", "entity.net", "java.net", "java.io", "system.io",
               "system.net", "socket.io", "draw.io", "fly.io"}
# "GitHub: jsmith", "Telegram - @jsmith"
HANDLE_RE = re.compile(
    r"\b(?:linkedin|github|gitlab|twitter|instagram|telegram|skype|discord|whatsapp|wechat|handle)"
    r"\s*(?:[:=]|\s[-–]\s)\s*@?[\w.#-]{2,}", re.I)

# ---- phone numbers the basic pattern misses ----------------------------------------------------------
INTL_PHONE_RE = re.compile(r"(?<![\w+])\+\s?\d{1,3}(?:[ \t().\-]{0,2}\d){6,13}(?!\d)"    # +44 20 7946 0958
                           r"|(?<![\w.,-])00[1-9]\d{0,2}(?:[ .\-]?\d{2,5}){2,4}(?!\w)")  # 0044 20 ...
NATIONAL_PHONE_RE = re.compile(r"(?<![\w.,-])\(?0\d{2,4}\)?[ .\-]\d{3,4}[ .\-]?\d{3,4}(?![\w])"   # 020 7946 0958
                               r"|(?<![\w.,-])0\d(?:[ .\-]\d{2}){4}(?![\w])")                     # 06 12 34 56 78
UNFORMATTED_PHONE_RE = re.compile(r"(?<![\w.,$£€#/=-])\d{10,13}(?![\w%]|[.,]\d)")                 # 5552014477

# ---- identification numbers --------------------------------------------------------------------------
SSN_RE = re.compile(r"(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])")
UK_NI_RE = re.compile(r"\b[A-CEGHJ-PR-TW-Z]{2}\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D]\b")
LABELLED_ID_RE = re.compile(
    r"\b(?:ssn|social\s+security|national\s+insurance|national\s+id(?:entity)?|passport|tax\s+id|"
    r"driver'?s?\s+licen[cs]e|aadhaar|nino?)\b\s*(?:card\s*)?(?:no\.?|number|num\.?|#|id)?\s*[:#=]?\s*"
    r"(?=[A-Z0-9 -]{0,6}\d)[A-Z0-9](?:[A-Z0-9-]| (?=\d)){4,}", re.I)

# A requisition or posting number is not a phone number.
_REQUISITION_LABEL = re.compile(
    r"(?:\b(?:requisition|req)\b\.?\s*(?:id|no\.?|number|code|#)?|\b(?:job|posting|position|vacancy)\s*"
    r"(?:id|no\.?|number|code|#))\s*[:#=]?\s*$", re.I)


def is_requisition_number(match: "re.Match") -> bool:
    if match.group().lstrip().startswith("+"):
        return False
    return bool(_REQUISITION_LABEL.search(match.string[max(0, match.start() - 40):match.start()]))


def is_big_number(match: "re.Match") -> bool:
    """"100 000 000 requests" and "5000000000" are quantities, not phone numbers."""
    value = match.group().strip()
    return bool(re.fullmatch(r"[1-9]\d{0,2}(?: \d{3}){2,}", value) or re.fullmatch(r"[1-9]\d*0{6,}", value))


def phone_exempt(match: "re.Match") -> bool:
    return is_requisition_number(match) or is_big_number(match)


def domain_exempt(match: "re.Match") -> bool:
    return match.group().lower().rstrip("/") in TECH_DOTTED


# ---- other people's names, only where the text says it is a person -----------------------------------
_NAME_WORD = r"[A-Z][a-z]+(?:['’-][A-Z]?[a-z]+)*"
_LABELLED_PERSON = re.compile(
    r"(?i:\b(?:hiring\s+manager|recruiter|point\s+of\s+contact|contact\s+person|contact|reports?\s+to|"
    r"reporting\s+to|posted\s+by|interviewer|supervisor|referees?|references?|attn\.?|attention|reach\s+out\s+to|"
    r"(?:send|email)\s+(?:your\s+)?(?:cv|resume|application)\s+to))"
    rf"[ \t]*(?:[:\-–]|is\b)?[ \t]*(?P<name>{_NAME_WORD}(?:[ \t]+[A-Z]\.)?(?:[ \t]+{_NAME_WORD}){{1,2}})")
_TITLED_PERSON = re.compile(rf"\b(?:Mr|Mrs|Ms|Mx|Dr|Prof)\.?[ \t]+(?P<name>{_NAME_WORD}(?:[ \t]+{_NAME_WORD})?)")
# If a captured "name" contains one of these it is a job title, team or product, not a person.
_NOT_A_NAME = set("""the our a an and or of for to with manager director head lead chief officer president vice senior
junior principal staff engineer engineering developer development data product platform design designer marketing
sales finance financial operations technology technical software hardware security cloud team teams department
division group office human resources people talent hr executive founder partner analyst analytics science
research quality assurance support customer success services service infrastructure program project scrum master
architect information systems network business growth legal it office excel word sql server windows azure access
teams cto ceo coo cfo vp""".split())


def _is_name(value: str) -> bool:
    return not any(w.strip(".").lower() in _NOT_A_NAME for w in re.split(r"[ \t-]+", value))


def redact_named_people(text: str, replacement: str) -> str:
    def sub(m):
        if not _is_name(m.group("name")):
            return m.group()
        return m.group()[:m.start("name") - m.start()] + replacement
    return _TITLED_PERSON.sub(sub, _LABELLED_PERSON.sub(sub, text))


def has_named_person(text: str) -> bool:
    return any(_is_name(m.group("name")) for rx in (_LABELLED_PERSON, _TITLED_PERSON) for m in rx.finditer(text))


# (label, pattern, exempt(match) or None), applied in this order.
EXTRA_DETECTORS: List[Tuple[str, "re.Pattern", Callable]] = [
    ("email", OBFUSCATED_EMAIL_RE, None),
    ("social handle", HANDLE_RE, None),
    ("web address", BARE_DOMAIN_RE, domain_exempt),
    ("identification number", LABELLED_ID_RE, None),
    ("identification number", SSN_RE, None),
    ("identification number", UK_NI_RE, None),
    ("phone number", INTL_PHONE_RE, phone_exempt),
    ("phone number", NATIONAL_PHONE_RE, phone_exempt),
    ("phone number", UNFORMATTED_PHONE_RE, phone_exempt),
]
