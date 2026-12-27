"""Extra detectors for contact details and identifiers, shared by redaction AND the privacy gate
(redact.py), for resumes and job descriptions alike.

These are PATTERNS. They catch common written forms; they do not guarantee anonymity. Known gaps
include unlabelled personal names, employer or school names, unusual spellings of contact
details, and other alphabets. Each reads one line; line_breaks.py handles details that a line break splits. See
docs/security-and-reliability.md.

Detectors run on `shadow(text)`: the same text, character for character, with typographic dashes,
spaces and full-width characters replaced by their plain forms. Offsets are unchanged, so what is
kept is always the original text.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Callable, List, Optional, Tuple

from app.services.resume_fields import SKILLS as RESUME_SKILLS, shorten_blanks

from .skills import CERTIFICATIONS, SKILLS

# ---- look-alike characters ---------------------------------------------------------------------------
_INVISIBLE = re.compile("[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")
_PLAIN = {c: "-" for c in (0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2043, 0x2212, 0xFE58, 0xFE63, 0xFF0D)}
_PLAIN.update({c: " " for c in (0x00A0, 0x1680, *range(0x2000, 0x200B), 0x202F, 0x205F, 0x3000)})
_PLAIN.update({c: chr(c - 0xFEE0) for c in range(0xFF01, 0xFF5F) if c != 0xFF0D})      # full-width ASCII


# Not basic Latin, so no "ª" and "µ"; and not the two ligatures that stand for whole phrases of up to 18 characters.
_LATER_LETTERS = re.compile("[^\\W\\d_\x00-\u02ff\ufdfa\ufdfb]+")


def same_letters(text: str) -> str:
    """One spelling for letters Unicode can write in several ways: "é" as one character or as "e" and an accent, "ﬁ"
    as a ligature or as "fi". Names must be compared in this form. Signs such as "™" stay what they are."""
    if text.isascii():
        return text
    text = _LATER_LETTERS.sub(lambda m: unicodedata.normalize("NFKC", m.group()), text)
    return unicodedata.normalize("NFC", text)


def drop_invisible(text: str) -> str:
    """The form of a text in which personal details are looked for, and which engines get: without zero-width and
    text-direction characters, which can split a number, a name or an address; letters in one spelling; and very
    long blank runs shortened."""
    return shorten_blanks(same_letters(_INVISIBLE.sub("", text)))


def shadow(text: str) -> str:
    """`text` with look-alike characters made plain. Always the same length as `text`."""
    return text.translate(_PLAIN)


# ---- names, however they are typed -------------------------------------------------------------------
# Letters of other alphabets that look like a Latin one, and Latin letters whose stroke is not an accent. Lower case only.
_LOOKS_LIKE = dict(zip("авекмнорстухіјѕԁһӏԛԝ" "αβεζηικμνορτυχϲ" "øłđðħıŧſɑɡ",
                       "abekmhopctyxijsdhlqw" "abezhikmnoptyxc" "olddhitsag", strict=True))


class _Simple(dict):
    """Character code -> its simple form, worked out when first needed."""

    def __missing__(self, code: int) -> str:
        char = chr(code).lower()[0]
        base, *marks = unicodedata.normalize("NFD", char)
        if marks and base < "\u0530" and all(map(unicodedata.combining, marks)):      # Latin, Greek and Cyrillic accents
            char = base
        self[code] = char = {"ς": "σ", "µ": "m"}.get(char) or _LOOKS_LIKE.get(char, char)
        return char


_SIMPLE = _Simple(_PLAIN)


def simple_letters(text: str) -> str:
    """`text` in lower case, without accents, and with look-alike letters as Latin ones, so "Núñez", "NUNEZ" and a
    "Nunez" with a Cyrillic "e" are equal. Always the same length as `text`. Only for finding names, never kept."""
    return text.translate(_SIMPLE)


# Letters that are also written as two, and two that may stand for such a letter: "Müller" and "Mueller". Digits in place of
# letters: "J0rdan". Only in names of five letters or more, where nothing else looks the same.
_TWO_LETTERS = {"ä": "ae", "ö": "oe", "ü": "ue", "å": "aa", "ø": "oe", "æ": "ae", "œ": "oe", "ß": "ss"}
_IN_NAMES = {"ae": "(?:ae|a|æ)", "oe": "(?:oe|o|œ)", "ue": "(?:ue|u)", "aa": "(?:aa|a)", "ss": "(?:ss|s|ß)", "o": "[o0]", "i": "[i1]",
             "l": "[l1]", "e": "[e3]", "a": "[a4]", "s": "[s5]", "t": "[t7]", "b": "[b8]"}
_NAME_LETTER = re.compile("ae|oe|ue|aa|ss|.")


def _letters(word: str) -> List[str]:
    """A pattern for each letter of a word, in simple_letters(text): as it is, or for a longer name also in its other spellings."""
    simple = simple_letters(word)
    if not set(word) & set(_TWO_LETTERS) and not (len(word) >= 5 and simple.isalpha() and simple.isascii()):
        return [re.escape(c) for c in simple]
    written = simple_letters("".join(_TWO_LETTERS.get(c, c) for c in word))
    return [_IN_NAMES.get(m, re.escape(m)) for m in _NAME_LETTER.findall(written)]


def value_pattern(value: str) -> str:
    """Finds a name or another identity value in simple_letters(text): as whole words, and also joined or
    letter-spaced ("jordansynth", "Jordan_Synth", "J o r d a n"). The gate and redaction share it."""
    words = drop_invisible(value).lower().split()
    letters = [_letters(w) for w in words]
    if words and all(c > "\u2e80" for w in words for c in w):                       # no blanks between Chinese or Japanese words
        return r"\s*".join(map("".join, letters))
    forms = [r"(?<!\w)" + r"\s+".join(map("".join, letters)) + r"(?!\w)"]
    parts = [part for part in ([p for p in word if re.search(r"[^\W\d_]", p)] for word in letters) if len(part) >= 2]
    if len(parts) >= 2 and sum(map(len, parts)) >= 6:
        forms.append(r"(?<![^\W\d_])" + r"[\W_]{0,10}".join(r"[\W_]{0,2}".join(p) for p in parts) + r"(?![^\W\d_])")
        # What follows may be joined to the name where a file lost a line break: "Jordan SynthEngineer", "JordanSynthCV".
        forms.append(r"(?<![^\W\d_])" + r"[\W_]{1,10}".join(r"[\W_]{0,2}".join(p) for p in parts))
        if sum(map(len, parts)) >= 8:
            forms.append("".join(map("".join, parts)))
    elif len(words) == 1 and len(words[0]) >= 4 and words[0].isalpha():
        forms.append(r"(?<![^\W\d_])" + r"[\W_]".join(letters[0]) + r"(?![^\W\d_])")
    return "|".join(forms)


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
TLDS = (r"com|org|net|io|dev|me|app|co|ai|info|biz|xyz|tech|site|online|page|example|test|edu|gov|uk|"
        r"de|fr|ca|au|nl|se|ch|es|it|jp|br|nz|za|ie|pl|pt|ro|dk|fi|cz|gr|hu|tr|ua|cn|hk|tw|sg|ph|kr|ae|"
        r"ng|ke|gh|mx|ar|cl|pk|lk|eu|tv|gg|ly")
# Endings that are also English words. "teams.In addition" is a missing space, so these count only in lower case.
_WORD_TLDS = ("in|no|be|at|is|us|cloud|blog|studio|design|digital|agency|codes|software|engineer|work|world|link|"
              "live|pro|space|website")
_SECOND_LEVEL = r"(?:co|com|org|net|ac|edu|gov|gen|ltd|plc|web|nom|or|ne|go|me|firm|ind|info|biz)\.[a-z]{2}"   # .co.nz
BARE_DOMAIN_RE = re.compile(
    rf"(?<![\w@.-])(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:{_SECOND_LEVEL}|{TLDS}|(?P<word>{_WORD_TLDS}))"
    r"(?![\w-]|\.\w)(?:/[^\s,;)\]]*)?", re.I)
# Products, employers and public reference sites that are real job requirements. Matched as the EXACT host only:
# a path or a subdomain ("salesforce.com/jo", "jo.web.dev") is still removed.
PUBLIC_DOTTED = {"asp.net", "ado.net", "vb.net", "ml.net", "entity.net", "java.net", "java.io", "system.io",
                 "system.net", "socket.io", "draw.io", "fly.io",
                 "salesforce.com", "force.com", "booking.com", "web.dev", "react.dev", "angular.dev", "go.dev",
                 "monday.com", "amazon.com", "hotels.com", "wordpress.com", "wordpress.org", "schema.org",
                 "kubernetes.io", "data.gov", "code.org", "h2o.ai", "c3.ai", "fast.ai"}


def domain_exempt(match: "re.Match") -> bool:
    word = match.group("word")
    return match.group().lower() in PUBLIC_DOTTED or bool(word and not word.islower()) or is_brand(match.group())


def is_brand(domain: str) -> bool:
    """True for "Shopify.com": written like the name of a company, as people don't write the address of their own site. One
    that holds the candidate's name is found by the name."""
    return bool(re.fullmatch(r"[A-Z][a-z]{2,}\.(?:com|org|net|io|ai)", domain))


# ---- social and messaging usernames ------------------------------------------------------------------
_SKILL_WORDS = {w.lower() for d in (SKILLS, RESUME_SKILLS, CERTIFICATIONS) for k, v in d.items() for w in (k, *v)}
_TERMS_WITH = {}                                                       # "power" -> {"power bi", ...}
for _term in _SKILL_WORDS:
    for _word in re.findall(r"\w+", _term):
        _TERMS_WITH.setdefault(_word, set()).add(_term)
_TERMS_WITH["go"] = {"go"}                                              # not in the skill lists: too common a word to search for
# Next to a skill in a list, but not in the skill lists themselves, where they would count in the score.
_BESIDE_SKILLS = {"go", "ios", "ipados", "macos", "watchos", "tvos", "swiftui", "uikit", "xcode", "objective-c"}
_TITLE = r"mr|mrs|ms|miss|mx|dr|prof"


# What shows that a word which is a name as well as a skill is meant as the skill: "Ruby 3.2", "Ruby (5 years)", "in Ruby".
_SKILL_NEXT = re.compile(r"[ \t]*(?:v?\d{1,2}(?:\.\d+)*(?![\w-])|[(:–-]+[ \t]*\d{1,2}\+?[ \t]*(?:years?|yrs?)\b)", re.I)
_NEXT_WORD = re.compile(r"[ \t]+([^\W\d_]+)")
_SKILL_NOUNS = set("""programmer programming language code codebase script scripts scripting gem gems framework frameworks application
applications app apps microservice microservices library libraries module modules package packages backend backends api apis test tests
job jobs pipeline pipelines expert administration expertise skill projects tooling stack certified certification certificate""".split())
_SKILL_LABEL = (r"(?:skills?|languages?|technolog(?:y|ies)|tools?|stack|frameworks?|environments?|competenc(?:y|ies)|"
                r"expertise|proficienc(?:y|ies))")
_SKILL_BEFORE = re.compile(
    r"\b(?:in|of|using|via|with|write|writes|wrote|writing|code|codes|coded|coding|know|knows|learn|learned|learnt|learning|use|uses|"
    r"used|certified|senior|junior|lead|regional|national|vp)[ \t]+\Z"
    rf"|^\W*(?:\w+[ \t]+){{0,2}}{_SKILL_LABEL}\b[^\n:]{{0,30}}:[^\n]*\Z", re.I | re.M)
_SKILL_HEADING = re.compile(rf"(?:.*\W)?{_SKILL_LABEL}\W*", re.I)
_LIST_ITEMS = re.compile(r"[,;/|•·&+()]|\.(?=\s|\Z)|\b(?:and|or)\b|[ \t][-–—][ \t]")


def _items(line: str) -> List[str]:
    return [item.strip(" \t.*-–—•·").lower() for item in _LIST_ITEMS.split(line)]


def _starts_with_skill(item: str) -> bool:
    words = item.rsplit(":", 1)[-1].split()                            # "Backend: Python"
    return " ".join(words[:1]) in _BESIDE_SKILLS or any(" ".join(words[:n]) in _SKILL_WORDS for n in range(1, min(len(words), 3) + 1))


def _meant_as_skill(text: str, start: int, end: int) -> bool:
    """True if the words around text[start:end], a word that is a name as well as a skill, show that the skill is meant. In a
    list, or in a line below or above others, it is if a known skill stands beside it."""
    line, stop = text.rfind("\n", 0, start) + 1, text.find("\n", end)
    stop = len(text) if stop < 0 else stop
    before, after = text[max(line, start - 200):start], text[end:min(stop, end + 200)]
    word = _NEXT_WORD.match(after)
    if (_SKILL_NEXT.match(after) or _SKILL_BEFORE.search(before)
            or word and word.group(1).lower() in _NOT_A_NAME | _SKILL_NOUNS):                 # "Ruby developer", "Sales Manager"
        return True
    left, right = _items(before), _items(after)
    others = left[:-1] + right[1:]
    if others:
        left[-1] = left[-1].rsplit(":", 1)[-1]                         # "Backend: Ruby, Rails"
    if (left[-1] + right[0]).strip():
        return False
    if not others:
        above = text[max(0, line - 200):line].rstrip().rsplit("\n", 1)[-1]
        others = [*_items(above), *_items(text[stop:stop + 200].lstrip().split("\n", 1)[0])]
        if _SKILL_HEADING.fullmatch(above.strip()):
            return True
    return any(map(_starts_with_skill, others))


def skill_exempt(value: str, values: List[str], text: str) -> Optional[Callable[["re.Match"], bool]]:
    """For matches of value_pattern(value) in simple_letters(text): which of them are a skill, not the name? Someone called
    "Ruby" or "Scála" can know Ruby or Scala. The skill has to be written as in the skill lists, and not next to a title or
    an initial from `values` ("Z. Scala"); full names are values of their own. A name spelled exactly like the skill, or after
    its own initial ("S. Scala"), is taken for the name unless the words around it say otherwise. None if nothing can be exempt."""
    word = drop_invisible(value).strip().lower()
    simple = simple_letters(word)
    if simple not in _TERMS_WITH:
        return None
    terms = "|".join(map(re.escape, sorted(_TERMS_WITH[simple], key=len, reverse=True)))
    in_skill = {i: len(m.group()) for m in re.finditer(rf"(?<!\w)(?:{terms})(?!\w)", text, re.I) for i in range(*m.span())}
    full = [re.findall(r"[^\W\d_]+", simple_letters(drop_invisible(v))) for v in values if len(v.split()) > 1]
    initials = {w[0] for words in full if simple in words for w in words if w != simple}
    # Over a line break only with its "." or ",": "R" above "Scala" is a list of skills, and "MS" a degree.
    before = re.compile(rf"(?<!\w)(?:{'|'.join([_TITLE, *sorted(initials)])})(?:\.?[ \t]*|\.[ \t]*\n[ \t]*)\Z")
    own = re.compile(rf"(?<!\w){simple[0]}\.[ \t]*(?:\n[ \t]*)?\Z")
    after = re.compile(rf"(?:,?|,[ \t]*\n)[ \t]*(?:{'|'.join(sorted(initials))})\.") if initials else None

    def exempt(match: "re.Match") -> bool:
        start, end = match.span()
        return (start in in_skill and end - 1 in in_skill
                and not before.search(match.string, max(0, start - 24), start)
                and not (after and after.match(match.string, end))
                and (simple != word and not own.search(match.string, max(0, start - 24), start) or in_skill[start] > end - start or _meant_as_skill(text, start, end)))     # "Ruby on Rails"
    return exempt


def is_known_skill(name: str) -> bool:
    return name.strip().lower() in _SKILL_WORDS


def can_be_a_name(word: str) -> bool:
    """False for job words and the like. Skills can be names: people are called Ruby."""
    return not is_ordinary_word(word) or (is_known_skill(word) and word.lower() not in _NOT_A_NAME)


# Words that follow a platform name when the platform is the SKILL ("GitHub: Actions"), and Java, Python,
# TypeScript and CSS "@words". Closed lists: anything else after the label is treated as a username.
_PLATFORM_WORDS = set("""actions copilot enterprise pages workflows administration recruiter ads advertising marketing
campaigns analytics api apis integration integrations management experience required preferred processing integrity
analysis conditioning optional profile account navigator learning development engagement strategy content provisioning
pipelines pull merge ci runner repositories and or for with of to the is issues discussions projects packages codespaces wiki
branches branching commits review reviews code version source sourcing outreach messaging posts stories channels automation security
insights groups company basic intermediate advanced beginner bonus mandatory must essential desired desirable nice plus""".split())
_AT_WORDS = set("""component autowired override transactional entity service repository controller restcontroller bean
configuration springbootapplication test mock mockbean inject injectable ngmodule input output viewchild media import
keyframes supports include mixin extend property dataclass staticmethod classmethod value table column id query
getmapping postmapping requestmapping requestbody pathvariable async scheduled state published mainactor objc
deprecated nullable scale home work least lru_cache login_required composable beforeeach aftereach data builder
binding mentions""".split())
_PLATFORM = (r"linked[ ]?in|github|gitlab|bitbucket|twitter|instagram|insta|ig|telegram|skype|discord|whats[ ]?app|"
             r"we[ ]?chat|weixin|signal|viber|snapchat|tik[ ]?tok|facebook|mastodon|bluesky|reddit|behance|dribbble|"
             r"kaggle|stack[ ]?overflow|leetcode|hackerrank|codepen|keybase|xing|youtube|twitch")
_AMBIGUOUS_PLATFORM = r"medium|slack|line|threads|messenger|matrix|fb|x|zoom|teams"      # need "ID"/"handle" as well
_QUALIFIER = r"(?:user[ ]?name|handle|user[ ]?id|user|id|nick(?:name)?|account|profile|name|contact)"
_USERNAME = r"@?(?:live:)?(?P<user>[^\W_][\w.#-]+|_[\w.#-]+)"
HANDLE_RE = re.compile(
    rf"\b(?:(?:{_PLATFORM})(?:/x)?(?:[ \t]+{_QUALIFIER})?|(?:{_AMBIGUOUS_PLATFORM})[ \t]+{_QUALIFIER}|"
    r"user[ ]?name|screen[ ]?name|nick[ ]?name|handle(?=\s*[:=-]\s*@?[\w.#-]+[ \t]*(?:$|[|,;])))"
    rf"(?:\s*[:=]\s*|\s+-\s+){_USERNAME}(?:/[\w.#-]+)*", re.I | re.M)                                     # Skype ID: live:jo
HANDLE_SPACED_RE = re.compile(
    rf"\b(?:{_PLATFORM}|{_AMBIGUOUS_PLATFORM})[ \t]+(?:handle|user[ ]?name|user[ ]?id|id|nick(?:name)?)"
    rf"(?:[ \t]+is)?[ \t]+{_USERNAME}", re.I)                                        # Telegram handle jo
AT_HANDLE_RE = re.compile(r"(?<![\w@./+-])@(?P<user>\w[\w.]{1,38}\w)(?![\w/@-])")      # follow me @jo
PROFILE_PATH_RE = re.compile(r"(?<!\w)/in/[\w-]{3,}|\blinkedin[ :]{1,3}in/[\w-]{3,}", re.I)      # /in/jo-synth


def handle_exempt(match: "re.Match") -> bool:
    user = match.group("user").rstrip(".")
    if "@" in match.group():
        return False
    if user.lower() in _PLATFORM_WORDS or user.lower() in _SKILL_WORDS:
        return True
    # "GitHub: Reviews of code": a sentence goes on, where a username would end the item or be followed by "and".
    return bool(re.fullmatch(r"[A-Z][a-z]+", user) and re.match(r"[ \t]+(?!and\b|or\b)[a-z]", match.string[match.end():match.end() + 9]))


def at_handle_exempt(match: "re.Match") -> bool:
    user = match.group("user").lower()
    return user in _AT_WORDS or user in _SKILL_WORDS


# ---- phone numbers the basic pattern misses ----------------------------------------------------------
# These shapes are recognisable phone numbers wherever they appear, so a "Job ID" label does not excuse them.
INTL_PHONE_RE = re.compile(r"(?<![\w+])\+\s?\d{1,3}(?:[ \t().\-]{0,3}\d){6,13}(?!\d)"    # +44 20 7946 0958
                           r"|(?<![\w.,-])00[1-9]\d{0,2}(?:[ .\-]?\d{2,5}){2,4}(?!\w)")  # 0044 20 ...
NATIONAL_PHONE_RE = re.compile(r"(?<![\w.,-])\(?0\d{2,4}\)?[ .\-]\d{3,4}[ .\-]?\d{3,4}(?![\w])"   # 020 7946 0958
                               r"|(?<![\w.,-])0\d(?:[ .\-]\d{2}){4}(?![\w])")                     # 06 12 34 56 78
NANP_PHONE_RE = re.compile(r"(?<!\d)(?:\(\d{3}\)[ .\-]?|\d{3}[ .\-])\d{3}[ .\-]?\d{4}(?!\d)")     # 555-010-4477
FIVE_FIVE_PHONE_RE = re.compile(r"(?<![\w.,$£€#/=-])(?:\d{1,3}[ .\-])?\d{5}[ .\-]\d{5}(?![\w%]|[.,\-]\d)")  # 98765 43210
FOUR_FOUR_PHONE_RE = re.compile(                                                                 # 20 7946 0958
    r"(?<![\w.,$£€#/=-])(?:\d{1,3}[ .\-])?\d{2,4}[ .\-]\d{4}[ .\-]\d{4}(?![\w%]|[.,\-]\d)")
LABELLED_PHONE_RE = re.compile(
    r"\b(?:telephone|tel|phone|ph|mobile|mob|cell|call|ring|fax|sms|text|whats[ ]?app)\b\.?"
    r"(?:[ \t]+(?:me|us|on|at|no|number|or|now))*\.?[ \t]*[:#\-]?[ \t]*"
    r"(?!(?:19|20)\d\d[ \-])[(+]{0,2}(?P<number>\d(?:[ \t().\-]{0,3}\d){6,14})(?![\w%])", re.I)      # Mobile: 7946 0958
UNFORMATTED_PHONE_RE = re.compile(r"(?<![\w.,$£€#/=-])\d{10,13}(?![\w%]|[.,]\d)")                 # 5552014477

# ---- identification and bank numbers -----------------------------------------------------------------
SSN_RE = re.compile(r"(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])")
UK_NI_RE = re.compile(r"\b[A-CEGHJ-PR-TW-Z]{2}\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D]\b")
LABELLED_ID_RE = re.compile(
    r"\b(?:ssn|social\s+security|national\s+insurance|national\s+id(?:entity)?|passport|tax\s+id|"
    r"driv(?:er'?s?|ing)\s+licen[cs]e|aadhaar|nino?|nric|emirates\s+id|identity\s+card|id\s+card|"
    r"residence\s+permit|nhs|bank\s+account|account\s+n(?:o|umber)|sort\s+code|routing\s+n(?:o|umber)|"
    r"pan\s+(?:card|n(?:o|umber)))\b[ \t]*(?:card[ \t]*)?(?:no\.?|number|num\.?|#|id)?[ \t]*[:#=]?[ \t]*"
    r"(?P<value>(?=[A-Z0-9 -]{0,6}\d)[A-Z0-9](?:[A-Z0-9-]| (?=\d)){4,})", re.I)
# Country code -> IBAN length.
_IBAN_LENGTHS = {
    "AD": 24, "AE": 23, "AL": 28, "AT": 20, "AZ": 28, "BA": 20, "BE": 16, "BG": 22, "BH": 22, "BR": 29, "BY": 28,
    "CH": 21, "CR": 22, "CY": 28, "CZ": 24, "DE": 22, "DK": 18, "DO": 28, "EE": 20, "EG": 29, "ES": 24, "FI": 18,
    "FO": 18, "FR": 27, "GB": 22, "GE": 22, "GI": 23, "GL": 18, "GR": 27, "GT": 28, "HR": 21, "HU": 28, "IE": 22,
    "IL": 23, "IQ": 23, "IS": 26, "IT": 27, "JO": 30, "KW": 30, "KZ": 20, "LB": 28, "LC": 32, "LI": 21, "LT": 20,
    "LU": 20, "LV": 21, "LY": 25, "MC": 27, "MD": 24, "ME": 22, "MK": 19, "MR": 27, "MT": 31, "MU": 30, "NL": 18,
    "NO": 15, "PK": 24, "PL": 28, "PS": 29, "PT": 25, "QA": 29, "RO": 24, "RS": 22, "SA": 24, "SC": 31, "SE": 24,
    "SI": 19, "SK": 24, "SM": 27, "ST": 25, "SV": 28, "TL": 23, "TN": 24, "TR": 26, "UA": 29, "VA": 22, "VG": 24,
    "XK": 20}
IBAN_RE = re.compile(r"\b(?=[A-Z]{2}[ -]?\d{2})(?:" + "|".join(
    rf"{cc}[ -]?\d{{2}}(?:[ .-]?[A-Z0-9]){{{n - 4}}}" for cc, n in _IBAN_LENGTHS.items()) + r")(?![A-Z0-9])", re.I)
# After the word IBAN the length isn't checked, so a mistyped or shortened one goes too.
LABELLED_IBAN_RE = re.compile(r"\b(?i:iban)\b[ \t]*(?i:no\.?|number|code)?[ \t]*[:#=-]?[ \t]*"
                              r"[A-Za-z]{2}[ -]?\d{2}(?:[ .-]?[A-Z0-9]{1,30}\b){1,9}")
CARD_RE = re.compile(r"(?<![\w-])\d{4}([ -]?)\d{4}\1\d{4}\1\d{4}(?![\w-])")


def id_exempt(match: "re.Match") -> bool:
    """"NHS 2018-2019" and "NHS May 2020" are a job, not a number."""
    return bool(re.match(rf"(?:[a-z]{{3,9}} )?{_YEAR}(?!\d)", match.group("value"), re.I))


def iban_exempt(match: "re.Match") -> bool:
    return sum(c.isdigit() for c in match.group()) < 8                # prose that happens to fit the shape


def card_exempt(match: "re.Match") -> bool:
    digits = [int(c) for c in reversed(match.group()) if c.isdigit()]
    return sum(d if i % 2 == 0 else sum(divmod(d * 2, 10)) for i, d in enumerate(digits)) % 10 != 0


# ---- numbers that are not phone numbers --------------------------------------------------------------
_REQUISITION_LABEL = re.compile(
    r"(?:\b(?:requisition|req)\b\.?\s*(?:id|no\.?|number|code|#)?|\b(?:job|posting|position|vacancy)\s*"
    r"(?:id|no\.?|number|code|#))\s*[:#=]?\s*$", re.I)
_STANDARD_LABEL = re.compile(r"\b(?:ISO|IEC|EN|IEEE|ANSI|RFC)[\s/:,&\d-]*$")
_YEAR = r"(?:19|20)\d\d"


def _before(match: "re.Match") -> str:
    return match.string[max(0, match.start() - 40):match.start()]


def is_requisition_number(match: "re.Match") -> bool:
    """A number right after a "Req #" or "Job ID" label, in a shape that is NOT a recognisable phone number:
    unseparated digits, a year-prefixed id ("2024-555-1234") or a short one. Anything with a country code,
    a leading trunk 0, brackets or phone-style grouping is treated as a phone number despite the label."""
    value = match.group().strip()
    if not _REQUISITION_LABEL.search(_before(match)):
        return False
    if value.startswith("+") or "(" in value or re.match(r"0{1,2}[1-9]", value):
        return False
    groups = re.findall(r"\d+", value)
    if len(groups) == 1:
        return True
    return len(groups) <= 3 and bool(re.fullmatch(_YEAR, groups[0]) or sum(map(len, groups)) <= 9)


def is_big_number(match: "re.Match") -> bool:
    """"100 000 000 requests" and "5000000000" are quantities, not phone numbers."""
    value = match.group().strip()
    return bool(re.fullmatch(r"[1-9]\d{0,2}(?: \d{3}){2,}", value) or re.fullmatch(r"[1-9]\d*0{6,}", value))


def is_number_column(match: "re.Match") -> bool:
    """Numbers that only stand below each other: a round one, or one above a year."""
    first, *below = match.group().split("\n")
    return bool(below) and (first.rstrip().endswith("000") or any(re.match(rf"\s*{_YEAR}(?!\d)", line) for line in below))


def phone_exempt(match: "re.Match") -> bool:
    return is_requisition_number(match) or is_big_number(match) or is_number_column(match)


def labelled_phone_exempt(match: "re.Match") -> bool:
    number = match.group("number")
    return bool(re.fullmatch(r"[1-9]\d*0{5,}|[1-9]\d{0,2}(?: 000){2,}", number))


def grouped_phone_exempt(match: "re.Match") -> bool:
    """Ranges ("50000-75000"), years ("06 2019-2021") and lists of standards ("ISO 13485 14971")."""
    groups = re.findall(r"\d+", match.group())[-2:]
    return (all(g.endswith("00") for g in groups) or all(re.fullmatch(_YEAR, g) for g in groups)
            or (len(groups[0]) == 5 and bool(_STANDARD_LABEL.search(_before(match)))))


def postal_exempt(match: "re.Match") -> bool:
    """"Job ID 62704" is not Idaho, and "to 10000 users" is not a postcode."""
    value = match.group()
    return bool((re.match(r"id\s", value, re.I) and re.search(
                    r"\b(?:job|requisition|req|posting|position|vacancy)\s+$", _before(match), re.I))
                or re.fullmatch(r"(?:to|of|in|or|at|by|is|up|on|as)\s+\d{3}00", value))


# ---- other people's names, only where the text says it is a person -----------------------------------
_LETTERS = [chr(c) for c in range(0x41, 0x530) if chr(c).isalpha()]
_UPPER = "".join(c for c in _LETTERS if c.isupper())
_ANY = "".join(_LETTERS)
_NAME_WORD = rf"[{_UPPER}][{_ANY}'’-]{{1,30}}"                          # Jordan, JORDAN, O'Synth, Núñez
_PARTICLE = r"(?:(?:de|van|von|der|den|la|el|al|bin|ibn|da|di|dos|du|del|ten)[ \t]+){0,2}"
_FULL_NAME = rf"{_NAME_WORD}(?:[ \t]+[{_UPPER}]\.)?(?:[ \t]+{_PARTICLE}{_NAME_WORD}){{1,3}}"
_LABELLED_PERSON = re.compile(
    r"(?P<label>(?i:\b(?:hiring\s+manager|recruiter|point\s+of\s+contact|contact\s+person|contact|reports?\s+to|"
    r"reporting\s+to|posted\s+by|referred\s+by|interviewer|supervisor|referees?|references?|attn\.?|attention|"
    r"next\s+of\s+kin|signed\s+by|signed(?=[ \t]*:)|reach\s+out\s+to|"
    r"(?:send|email)\s+(?:your\s+)?(?:cv|resume|application)\s+to|"
    # These also start ordinary sentences, so they need a ":"; "Project Manager: ..." is a job title.
    r"(?:candidate|applicant|line\s+manager|talent\s+partner|(?<!\w[ \t])manager)(?=[ \t]*:))))"
    rf"(?P<sep>[ \t]*(?:[:\-–—]|is\b)?)[ \t]*(?P<name>{_FULL_NAME})")
# "Hiring manager: Synth, Jordan" or "...: jordan synth": exactly two words that end the item.
_NAMED_CONTACT = re.compile(
    r"\b(?i:(?:hiring|line)[ \t]+manager|contact[ \t]+person|point[ \t]+of[ \t]+contact|"
    rf"(?:recruiter|talent[ \t]+partner)(?=[ \t]*:[ \t]*(?-i:[{_UPPER}])))[ \t]*:"
    rf"[ \t]*(?P<name>[{_ANY}][{_ANY}'’-]{{1,30}},?[ \t]+[{_ANY}][{_ANY}'’-]{{1,30}})(?=[ \t]*(?:$|[|;(]))", re.M)
_TITLED_PERSON = re.compile(
    rf"\b(?:(?:Mr|Mrs|Ms|Mx|Dr|Prof)\.?|MRS\.?|(?:MR|DR|PROF)\.)[ \t]+(?P<name>{_NAME_WORD}(?:[ \t]+{_NAME_WORD})?)")
# "Name: JORDAN SYNTH", in any letter case. A bare "Name" must start the line or a column ("Company name:" doesn't).
_LABELLED_NAME = re.compile(
    r"(?:(?:^[ \t]*|[|;•][ \t]*|\t *)(?i:name)|\b(?i:(?:full|first|last|middle|family|given|legal|preferred|candidate|applicant|"
    r"employee|recruiter|manager|father'?s|mother'?s|spouse'?s|maiden)[ \t]+name|surname|forename))"
    rf"[ \t]*(?:[:=]|[ \t][-–—][ \t])[ \t]*(?:\n[ \t]*)?(?P<name>[{_ANY}][{_ANY}.'’-]{{0,40}}(?:[ \t]+[{_ANY}][{_ANY}.'’-]{{0,40}}){{0,4}})",
    re.M)
# If a captured "name" contains one of these it is a job title, team or product, not a person.
_NOT_A_NAME = set("""manager director head lead chief officer president vice senior
junior principal staff engineer engineering developer development data product platform design designer marketing
sales finance financial operations technology technical software hardware security cloud team teams department
division group office human resources people talent hr executive founder partner analyst analytics science
research quality assurance support customer success services service infrastructure program project scrum master
architect information systems network business growth legal it office excel word sql server windows azure access
teams cto ceo coo cfo vp supervisor coordinator administrator superintendent nurse clinical regional national
assistant associate deputy general plant committee board manufacturing experience required preferred skills training
customers clients management materials details available request industry models specialist consultant technician
stakeholders accountant scientist owner""".split())
_FUNCTION_WORDS = set("the our a an and or of for to with in at on by from is are as if upon only us no via".split())
# Noun phrases that begin with a label word. Checked only with NO ":" after the label, on the very next word.
_PHRASES = {"contact": set("lens lenses center centers centre centres tracing us information".split()),
            "attention": set("based mechanism mechanisms model models layer layers deficit span".split()),
            "reference": set("data architecture architectures implementation implementations letters checks".split())}
_SKILLS_NOT_NAMES = _SKILL_WORDS - {"ruby", "jenkins"}                # people have these names too
_COLON_LABELS = ("candidate", "applicant", "line", "talent", "manager")
_PERSON_LABELS = ("hiring", "recruiter", "point", "contact", "posted", "referred", "interviewer", "next", "signed")


def _person(match: "re.Match") -> Optional[str]:
    """The part of a labelled match that is a person's name, or None if it is a title, team or phrase."""
    name = match.group("name")
    label = re.split(r"\s", (match.groupdict().get("label") or "").lower())[0].rstrip(".")
    separated = bool((match.groupdict().get("sep") or "").strip())
    words = list(re.finditer(r"[^ \t]+", name))
    lower = [w.group().strip(".").lower() for w in words]
    if label and not separated:
        if lower[0] in _PHRASES.get(label[:-1] if label == "references" else label, ()):
            return None
        # "Contact SAP FICO": capitals without a ":" are often acronyms, so no known skills and no short words.
        if any(w.group().isupper() and (len(w.group()) < 3 or l in _SKILLS_NOT_NAMES)
               for w, l in zip(words, lower) if not w.group().endswith(".")):
            return None
    if label in _COLON_LABELS and set(lower) & _SKILLS_NOT_NAMES:            # "Candidate: Strong Communication"
        return None
    for i, word in enumerate(lower):
        parts = set(word.split("-")) | {word}
        if parts & (_NOT_A_NAME | _FUNCTION_WORDS):
            # "Jordan Synth And ..." is a name then prose. "Jordan Synth Director" is one only after a label
            # that always names a person; "Reports to: Clinical Lab Manager" is a title.
            if i >= 2 and (word in _FUNCTION_WORDS or label.startswith("contact")
                           or (separated and label.startswith(_PERSON_LABELS))):
                return name[:words[i - 1].end()]
            return None
    return name


def _labelled_name(match: "re.Match") -> Optional[str]:
    words = set(re.sub(r"[.,]", "", match.group("name").lower()).split())
    return None if words & (_NOT_A_NAME | _SKILLS_NOT_NAMES) else match.group("name")


PEOPLE = ((_LABELLED_NAME, _labelled_name), (_NAMED_CONTACT, _labelled_name), (_LABELLED_PERSON, _person), (_TITLED_PERSON, _person))


def named_people(text: str) -> List[str]:
    """Names the text itself labels as a person's."""
    return [n for rx, judge in PEOPLE for n in map(judge, rx.finditer(text)) if n]


def redact_named_people(text: str, replacement: str) -> str:
    for rx, judge in PEOPLE:
        def sub(m):
            name = judge(m)
            if not name:
                return m.group()
            start = m.start("name") - m.start()
            return m.group()[:start] + replacement + m.group()[start + len(name):]
        text = rx.sub(sub, text)
    return text


def has_named_person(text: str) -> bool:
    return bool(named_people(text))


def is_ordinary_word(value: str) -> bool:
    """True for skills, job words and mailbox names: never treated as somebody's personal username."""
    value = value.lower()
    return value in _SKILL_WORDS or value in _NOT_A_NAME or value in _FUNCTION_WORDS or value in _PLATFORM_WORDS \
        or value in {"hello", "info", "contact", "admin", "mail", "email", "resume", "jobs", "careers", "office", "work",
                     "portfolio", "website"}


# Bank and card numbers go first, before the postcode and phone patterns can take a piece out of them.
FIRST_DETECTORS: List[Tuple[str, "re.Pattern", Callable]] = [
    ("bank account number", LABELLED_IBAN_RE, None),
    ("bank account number", IBAN_RE, iban_exempt),
    ("card number", CARD_RE, card_exempt),
]
# (label, pattern, exempt(match) or None), applied in this order.
EXTRA_DETECTORS: List[Tuple[str, "re.Pattern", Callable]] = [
    ("email", OBFUSCATED_EMAIL_RE, None),
    ("social handle", HANDLE_RE, handle_exempt),
    ("social handle", HANDLE_SPACED_RE, handle_exempt),
    ("social handle", AT_HANDLE_RE, at_handle_exempt),
    ("social handle", PROFILE_PATH_RE, None),
    ("web address", BARE_DOMAIN_RE, domain_exempt),
    ("identification number", LABELLED_ID_RE, id_exempt),
    ("identification number", SSN_RE, None),
    ("identification number", UK_NI_RE, None),
    ("phone number", INTL_PHONE_RE, None),
    ("phone number", LABELLED_PHONE_RE, labelled_phone_exempt),
    ("phone number", NATIONAL_PHONE_RE, None),
    ("phone number", NANP_PHONE_RE, is_big_number),
    ("phone number", FIVE_FIVE_PHONE_RE, grouped_phone_exempt),
    ("phone number", FOUR_FOUR_PHONE_RE, grouped_phone_exempt),
    ("phone number", UNFORMATTED_PHONE_RE, phone_exempt),
]
