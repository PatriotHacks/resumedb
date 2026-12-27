"""Remove personal identifiers from resume text before scoring or AI calls.

Matching must ignore who the candidate is. Everything that scores a
candidate (rules or AI) works from a `CandidateProfile`, which is built only
from redacted text plus non-identifying fields (headline, skills, years).
`Resume.candidate_name / email / phone / location` are used here solely to
know what to remove; they are never passed on.

Photos: resumes are stored as extracted plain text (see
app/services/parsing.py), and text extraction drops images, so photos never
reach matching at all.
"""
from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from app.data.models import Resume

from .contacts import contact_values, header_names, phone_pattern
from .line_breaks import split_details
from .sensitive import (EXTRA_DETECTORS, FIRST_DETECTORS, drop_invisible, glued_name, has_named_person, lost_break,
                        phone_exempt, postal_exempt, redact_named_people, shadow, simple_letters, skill_exempt, value_pattern)
from .text import find_any, skill_aliases

REDACTED = "[redacted]"
MAX_MATCH_CHARS = 100_000        # of a resume, some 30 full pages: what is matched, so that one resume takes about a second at most

# Patterns here run on untrusted text of up to 200,000 characters, so none may blow up on it: a match may
# only START at the beginning of a word run (the lookbehinds), and line rules never skip across lines.
EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Phone numbers: 7+ digits with common separators, optional +country code.
PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)\s?|\d{2,4}[\s.-])\d{3}[\s.-]?\d{3,4}(?!\w)")
URL_RE = re.compile(
    r"(?:https?://|www\.)\S+"
    r"|\b(?:linkedin\.com|github\.com|gitlab\.com|twitter\.com|x\.com|facebook\.com|instagram\.com)/\S*",
    re.I)
# ---- Addresses --------------------------------------------------------------
# Words that are never part of a street name, so "10 years on the way" isn't an address.
_NOT_STREET = (r"(?:years?|yrs?|months?|weeks?|days?|hours?|of|on|the|and|or|to|for|in|a|an|with|as|at|by|"
               r"from|is|are|was|were|i|we|my|our|your|their|using|used|built|led|managed|across|over|per|"
               r"people|users|customers|clients|projects?|teams?|engineers?|services?|systems?)")
_STREET_WORD = rf"(?!(?i:{_NOT_STREET})\b)[A-Za-z0-9][\w'.-]{{0,40}}"
_SUFFIX = (r"(?:St|Street|Rd|Road|Ave|Avenue|Blvd|Boulevard|Ln|Lane|Dr|Drive|Ct|Court|Way|Pl|Place|Sq|Square|"
           r"Path|Terrace|Ter|Hwy|Highway|Pkwy|Parkway|Cres|Crescent|Close|Row|Alley|Plaza|Circle|Cir|Trail|"
           r"Loop|Walk|Mews|Gardens|Grove|Hill|Rise|View|Park|Green|Lodge|Pike|Turnpike|Broadway)")
_DIRECTION = r"(?:[ \t]+(?:N|S|E|W|NE|NW|SE|SW|North|South|East|West)\b\.?)?"
_UNIT = r"(?:[, \t]+(?i:Apt|Apartment|Suite|Ste|Unit|Flat|Floor|Fl|Room|Rm|#)\.?[ \t]*#?[ \t]*[\w-]+)?"
# A street address: number, up to five name words, a street suffix, then optional
# direction, unit, ", City" and ", ST 12345". Names may be lowercase or ordinals ("5th").
STREET_RE = re.compile(
    rf"\b\d{{1,6}}[A-Za-z]?(?:-\d{{1,6}})?[ \t]+(?:{_STREET_WORD}[ \t]+){{0,4}}(?i:{_SUFFIX})\b\.?{_DIRECTION}{_UNIT}"
    r"(?:,[ \t]*[A-Z][a-z][\w'.-]*(?:[ \t]+[A-Z][a-z][\w'.-]*){0,2})?(?:,?[ \t]+[A-Z]{2}\.?[ \t]+\d{5}(?:-\d{4})?)?")
# Name before number ("Baker Street 221B"), PO boxes, and loose unit lines ("Flat 3B,").
STREET_FIRST_RE = re.compile(rf"(?<![\w'.-])(?:{_STREET_WORD}\s+){{1,3}}(?i:{_SUFFIX})\s+\d{{1,5}}[A-Za-z]?\b")
PO_BOX_RE = re.compile(r"\bP\.?\s?O\.?\s*(?:Box|Drawer)\s+\w+", re.I)
UNIT_RE = re.compile(r"\b(?:Apt|Apartment|Suite|Ste|Unit|Flat|Room)\.?\s*#?\s*\d[\w-]*,?", re.I)
# Postal codes, where they can't be mistaken for other numbers: "IL 62704", "ZIP 62704",
# UK "SW1A 1AA", Canada "K1A 0B1".
POSTAL_RE = re.compile(
    r"\b[A-Z]{2}\.?,?\s+\d{5}(?:-\d{4})?\b|\b(?:zip|postal\s*code|post\s*code|postcode)\s*[:#]?\s*[\w -]{3,8}\b"
    r"|\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b|\b[A-Z]\d[A-Z]\s?\d[A-Z]\d\b"
    r"|\b(?:NSW|VIC|QLD|SA|WA|TAS|ACT|NT)\s+\d{4}\b", re.I)
# After a line label: ":" or a spaced dash. "Contact-lens", "Home-based" and "Mobile-first" are ordinary words.
_LABEL_END = r"(?:[^\S\n]*:|[^\S\n]+[-–—]|[-–—][^\S\n])"
# Lines like "Address: ..." or "Location: ..." are dropped entirely.
LOCATION_LINE_RE = re.compile(r"^[^\S\n]*(?:address|location|home|residence|mailing\s+address|city|based\s+in)" + _LABEL_END + r".*$",
                              re.I | re.M)
# In a JOB description "Location:", "City:" and "Based in:" describe the job, so only these are dropped.
HOME_LINE_RE = re.compile(r"^[^\S\n]*(?:address|home|residence|mailing\s+address)" + _LABEL_END + r".*$", re.I | re.M)
# Personal characteristics that must never reach scoring (and are irrelevant to it):
# date of birth, age, gender, marital status, nationality, religion, photo, ID numbers...
PROTECTED_LINE_RE = re.compile(
    r"^[^\S\n]*(?:date\s+of\s+birth|d\.?o\.?b\.?|birth\s*date|birthday|born|age|gender|sex|pronouns|"
    r"marital\s+status|nationality|citizenship|religion|race|ethnicity|national\s+id|ssn|"
    r"social\s+security(?:\s+(?:no|number))?|passport(?:\s+(?:no|number))?|driver'?s?\s+licen[cs]e|"
    r"visa\s+status|disabilit\w*|health|photo|picture|headshot)\b(?:[ \t]*[:#]|[ \t]+[-–][ \t]).*$"
    r"|^[^\S\n]*(?:born|d\.?o\.?b\.?|birth\s*date)\b[ \t]*(?:on|in)?[ \t]*\d[\d/.\- ]*.*$"
    r"|^[^\S\n]*born[ \t]+(?:on[ \t]+)?\d{1,2}[ \t]+\w+[ \t]+\d{4}.*$", re.I | re.M)
# A birth date wherever the line has it, also without a colon.
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_DAY = r"\d{1,2}(?:st|nd|rd|th)?"
BIRTH_DATE_RE = re.compile(
    r"\b(?:date\s+of\s+birth|d\.?o\.?b\.?|birth\s*date|birthday|born)\b[ \t]*[:#-]?[ \t]*(?:on[ \t]+)?"
    rf"(?:{_DAY}[ \t./-]+(?:\d{{1,2}}|{_MONTH}),?[ \t./-]+\d{{2,4}}|{_MONTH}[ \t]+(?:{_DAY},?[ \t]+)?\d{{4}}"
    r"|\d{4}[ \t./-]+\d{1,2}[ \t./-]+\d{1,2})\b", re.I)
# Header bullets such as "Phone: ...", "Email: ..." that survived as labels only.
# "Mobile: Swift, Kotlin" is a skills line, so "mobile" and "cell" lines go only if they hold a digit or an "@".
CONTACT_LABEL_RE = re.compile(
    r"^[^\S\n]*(?:(?:phone|tel|telephone|email|e-mail|contact)" + _LABEL_END + r"|(?:mobile|cell)" + _LABEL_END
    + r"(?=[^\n]*[\d@])).*$", re.I | re.M)


def _redact_literal(text: str, value: str, values: List[str]) -> str:
    """Remove a value (in any case, whole-word, see value_pattern) if present, but not a skill that is spelled almost like
    it (see skill_exempt). `values` are all of the candidate's. `text` is a result of drop_invisible()."""
    value = drop_invisible(value or "").strip()
    if len(value) < 2:
        return text
    skill = skill_exempt(value, values, text)
    # Right after a marker it is the rest of a longer name.
    exempt = skill and (lambda m: skill(m) and not m.string.endswith(REDACTED + " ", 0, m.start()))
    text = _replace(re.compile(value_pattern(value)), exempt, text, simple_letters)
    glued = glued_name(value)
    return _replace(glued, lambda m: not lost_break(text, m), text, simple_letters) if glued else text


def _replace(rx, exempt, text: str, view=shadow) -> str:
    """Redact what `rx` finds in the plain-character shadow of `text`, keeping everything else as it was."""
    out, last = [], 0
    for m in rx.finditer(view(text)):
        if not (exempt and exempt(m)):
            out += [text[last:m.start()], REDACTED]
            last = m.end()
    return "".join(out) + text[last:]


def _redact_split(text: str, values: List[str], job: bool) -> str:
    """Redact both parts of what a line break cuts in two, and keep the break. Whatever else such a part belongs to goes with
    it, because the rest would no longer be recognised."""
    spans = _merged(span[1:] for span in split_details(text, _detectors(job), values))
    if not spans:
        return text
    detectors = [(rx, shadow) for _label, rx, _exempt in _detectors(job) + FIRST_DETECTORS + EXTRA_DETECTORS]
    detectors += [(re.compile(value_pattern(value)), simple_letters) for value in values if len(value) >= 4]
    starts, whole = [start for start, _ in spans], list(spans)
    for first, last in _merged((max(0, start - 200), end + 200) for start, end in spans):
        first, last = text.rfind("\n", 0, first) + 1, text.find("\n", last)                               # whole lines
        around = text[first:last if last >= 0 else len(text)]
        for rx, view in detectors:
            for m in rx.finditer(view(around)):
                i = bisect_left(starts, first + m.end()) - 1                 # the last part that starts before its end
                if i >= 0 and spans[i][1] > first + m.start():
                    whole.append((first + m.start(), first + m.end()))
    out, last = [], 0
    for start, end in _merged(whole):
        out += [text[last:start], REDACTED, ("\n" + REDACTED) * text.count("\n", start, end)]
        last = end
    return "".join(out) + text[last:]


def _merged(spans) -> List[Tuple[int, int]]:
    """The spans in order, with overlapping ones as one."""
    out: List[Tuple[int, int]] = []
    for start, end in sorted(spans):
        if out and start < out[-1][1]:
            out[-1] = (out[-1][0], max(end, out[-1][1]))
        else:
            out.append((start, end))
    return out


def _name_parts(name: Optional[str]) -> List[str]:
    """Each part of a name on its own (e.g. a surname used later in the text), and both halves of a hyphenated one."""
    return [sub for part in re.split(r"[\s,]+", name or "") for sub in dict.fromkeys([part, *part.split("-")])]


def redact_text(text: str, names: Optional[List[str]] = None, literals: Optional[List[str]] = None, job: bool = False,
                phones: Optional["re.Pattern"] = None) -> str:
    """Generic redaction: emails, URLs, phones, street addresses and postal codes,
    lines about personal characteristics (birth date, age, gender, nationality...),
    identification and bank numbers, usernames, labelled names of other people, plus the given names (each part removed
    as a whole word) and literal values. Pattern-based: it reduces what identifies a person but
    does not guarantee anonymity. `job=True` for job descriptions, `phones` for the candidate's own numbers."""
    text = drop_invisible(text or "")
    values = [v for v in [*(names or []), *(literals or [])] if v]
    parts = {name: [part for part in _name_parts(name) if len(part) >= 2] for name in names or []}
    # First, while a detail that goes on in the next line still has both its parts.
    text = _redact_split(text, [*values, *(sub for subs in parts.values() for sub in subs)], job)
    text = _replace(EMAIL_RE, None, text)
    text = _replace(URL_RE, None, text)
    for _label, rx, exempt in FIRST_DETECTORS:
        text = _replace(rx, exempt, text)
    if phones is not None:
        text = _replace(phones, None, text)
    text = (HOME_LINE_RE if job else LOCATION_LINE_RE).sub(REDACTED, text)
    text = PROTECTED_LINE_RE.sub(REDACTED, text)
    text = CONTACT_LABEL_RE.sub(REDACTED, text)
    text = _replace(BIRTH_DATE_RE, None, text)
    for value in literals or []:
        text = _redact_literal(text, value, values)
    for rx in (STREET_RE, STREET_FIRST_RE, PO_BOX_RE, UNIT_RE):
        text = rx.sub(REDACTED, text)
    text = _replace(POSTAL_RE, postal_exempt, text)
    for _label, rx, exempt in EXTRA_DETECTORS:
        text = _replace(rx, exempt, text)
    text = _replace(PHONE_RE, phone_exempt, text)
    text = redact_named_people(text, REDACTED)
    for name in names or []:
        for value in [name, *parts[name]]:                         # full name first
            text = _redact_literal(text, value, values)
    return text


# Any exact day: in a list it can only be a birth date or something nobody needs there.
_ISO_DAY_RE = re.compile(r"(?<![\w-])(?:19|20)\d{2}([-/.])\d{1,2}\1\d{1,2}(?![\w-])")


# "555-01-23" and "555-0123" have too few digits to be redacted for matching, where they could be a quantity.
_SHORT_PHONE_RE = re.compile(r"(?<![\w-])\d{3}(?:[-. ]\d{2}[-. ]\d{2}|-\d{4})(?![\w-])")


# Where a label can begin inside a line: "Welding, Location: Leeds", "Welding (Nationality: ...".
_WITHIN_LINE_RE = re.compile(r"(?:[,;|/(•·▪◦●■*]|[.\-–—](?=\s)|(?<!\s)(?:\t|[^\S\n]{2}))[^\S\n]*(?=[A-Za-z])")


def hide_personal_lines(text: str) -> str:
    """`text` with each line that is about where someone lives, how to reach them or what they are ("Location: Leeds",
    "Nationality: …") as "…", or the rest of the line from such a label on; for lists, together with hide_contact_details().
    What follows a contact on the same line, after "|" or another separator, stays."""
    def own_line(m: "re.Match") -> str:
        label = text[m.end():m.end() + 80].partition("\n")[0]
        return m[0] + "\n" if any(rx.match(label) for rx in (LOCATION_LINE_RE, PROTECTED_LINE_RE, CONTACT_LABEL_RE)) else m[0]
    text = _WITHIN_LINE_RE.sub(own_line, text)
    for rx in (LOCATION_LINE_RE, PROTECTED_LINE_RE):
        text = rx.sub("…", text)
    return CONTACT_LABEL_RE.sub(lambda m: re.sub(r"^[^|•·;]*", "… ", m[0]), text)


def hide_contact_details(text: str) -> str:
    """`text`, a few words of a resume, with emails, links, phone and ID numbers, street addresses and birth dates as "…".
    For pages that list many people, where these are not needed. Best effort, like redact_text()."""
    in_lists = [("unit", UNIT_RE, None), ("day", _ISO_DAY_RE, None), ("phone number", _SHORT_PHONE_RE, None)]
    for label, rx, exempt in [*FIRST_DETECTORS, *_detectors(False), *in_lists, *EXTRA_DETECTORS]:
        if label not in ("address line", "contact line", "personal characteristic"):     # these take the whole line
            text = _replace(rx, exempt, text)
    return text.replace(REDACTED, "…")


def compact_redacted(text: str) -> str:
    """Drop lines that are nothing but redaction markers and separators (the old
    name/contact header), so less empty noise is sent anywhere."""
    keep = []
    for line in (text or "").splitlines():
        if line.strip() and not re.fullmatch(r"[\s|,;:/\\•·\-–—]*(?:\[redacted\][\s|,;:/\\•·\-–—]*)+", line):
            keep.append(line.rstrip())
        elif not line.strip() and keep and keep[-1] != "":
            keep.append("")
    return "\n".join(keep).strip()


def _detectors(job: bool) -> list:
    """(label, pattern, exempt(match) or None) of everything found here, for the privacy gate and for split details."""
    return [("email", EMAIL_RE, None), ("web address", URL_RE, None), ("phone number", PHONE_RE, phone_exempt),
            ("street address", STREET_RE, None), ("street address", STREET_FIRST_RE, None), ("PO box", PO_BOX_RE, None),
            ("postal code", POSTAL_RE, postal_exempt), ("address line", HOME_LINE_RE if job else LOCATION_LINE_RE, None),
            ("personal characteristic", PROTECTED_LINE_RE, None), ("contact line", CONTACT_LABEL_RE, None),
            ("birth date", BIRTH_DATE_RE, None)]


def strip_markers(text: str) -> str:
    """Remove "[redacted]" from a job description before any engine sees it, so a placeholder can't be
    read as a requirement. A line that held only contact wording around a marker is dropped too."""
    out = []
    for line in (text or "").splitlines():
        if REDACTED in line:
            line = re.sub(r"[ \t]{2,}", " ", line.replace(REDACTED, " ")).strip()
            line = re.sub(r"\s+([.,;:)])", r"\1", line)
            if re.fullmatch(r"(?:\W|\b(?:e-?mail|call|phone|tel|or|and|at|on|to|us|our|the|see|send|your|cv|resume|apply|"
                            r"contact|questions|office|reach|out|visit|hiring|manager|recruiter|reports|reference)\b)*",
                            line, re.I):
                continue
        out.append(line)
    return "\n".join(out).strip()


def _name_orders(resume: Resume) -> List[str]:
    """Each name of the candidate, then first and last name and neighbouring names in both orders: value_pattern() also
    finds these joined. The whole name goes first, so that no part of it is left over."""
    names = [name.split() for name in [resume.candidate_name or ""] + header_names(resume)]
    pairs = [pair for words in names if len(words) >= 2 for pair in [(words[0], words[-1]), *zip(words, words[1:])]]
    return list(dict.fromkeys([" ".join(words) for words in names if len(words) >= 2]
                              + [f"{a} {b}" for pair in pairs for a, b in (pair, pair[::-1])]))


def identity_values(resume: Resume) -> List[str]:
    """Strings that identify this candidate: full name and its parts, email,
    phone, the location with its parts, and contact values found in the resume's header; spelled as in the text."""
    values = [resume.candidate_name, resume.email, resume.phone, resume.location]
    values += contact_values(resume) + _name_orders(resume)
    for name in [resume.candidate_name or "", *header_names(resume)]:
        values += [name, *_name_parts(name)]
    values += [p for p in (resume.location or "").split(",")]
    values = [drop_invisible(v or "").strip() for v in values]
    return [v for v in dict.fromkeys(values) if len(v) >= 3 or v > "\u2e80"]            # a Chinese name can have two letters


def privacy_findings(text: str, identities: Optional[List[str]] = None, job: bool = False) -> List[str]:
    """What is still identifying in text that is about to leave the system:
    labels such as "email" or "street address", or "name/contact value" when one
    of the candidate's own identity values is still present. Empty means clean.
    Used as a gate: a candidate with findings is not sent to the AI."""
    text = drop_invisible(text or "")
    plain = shadow(text)
    found = []
    for label, rx, exempt in _detectors(job) + FIRST_DETECTORS + EXTRA_DETECTORS:
        if label not in found and any(not (exempt and exempt(m)) for m in rx.finditer(plain)):
            found.append(label)
    if has_named_person(text):
        found.append("named person")
    simple = simple_letters(text)
    for value in identities or []:
        exempt, glued = skill_exempt(value, identities, text), glued_name(value)
        if (any(not (exempt and exempt(m)) for m in re.finditer(value_pattern(value), simple))
                or glued and any(lost_break(text, m) for m in glued.finditer(simple))):
            found.append("name or contact value")
            break
    return list(dict.fromkeys(found + [label for label, *_ in split_details(text, _detectors(job), identities)]))


def matched_part(text: str) -> str:
    """The part of a resume's text that is matched: up to MAX_MATCH_CHARS, without a line or word cut in half."""
    part = drop_invisible((text or "")[:MAX_MATCH_CHARS])                   # which can also make it longer
    if len(text or "") <= MAX_MATCH_CHARS and len(part) <= MAX_MATCH_CHARS:
        return part
    part = part[:MAX_MATCH_CHARS]
    # Half a phone number is not recognised, so end with a whole line, or in a very long line with a whole word.
    ends = [end for end in (part.rfind(blank, len(part) - 1000) for blank in "\n ") if end >= 0]
    return part[:ends[0]] if ends else part           # no blanks at all, as in Chinese or Japanese


def _redact_for(resume: Resume, text: str) -> str:
    """`text` with this candidate's identity removed, including contact values their header gives
    (a username, a personal site's name, a phone number) wherever else they appear."""
    location = resume.location or ""
    # The full location string plus each comma-separated part (street, city…).
    literals = [resume.email, resume.phone, location] + [p for p in location.split(",") if p.strip()]
    return redact_text(text, names=[resume.candidate_name] + header_names(resume),
                       literals=literals + contact_values(resume) + _name_orders(resume), phones=phone_pattern(resume))


def redact_resume(resume: Resume) -> str:
    """The resume's text with its candidate's identity removed."""
    return _redact_for(resume, resume.text)


def own_skills(resume: Resume, redacted: Optional[str] = None) -> List[str]:
    """The resume's skills, without any that its text names only as part of the candidate's name or address: someone called
    Ruby is not a Ruby developer. `redacted` is redact_resume(resume), if the caller has it."""
    skills = list(resume.skills or [])
    own = {word for value in identity_values(resume) for word in re.findall(r"\w+", simple_letters(value))}
    shared = [s for s in skills if own.intersection(re.findall(r"\w+", simple_letters(" ".join(skill_aliases(s)))))]
    if not shared:
        return skills
    redacted = redact_resume(resume) if redacted is None else redacted
    text = drop_invisible(resume.text or "")
    only_a_name = {s for s in shared if find_any(text, skill_aliases(s)) and not find_any(redacted, skill_aliases(s))}
    return [s for s in skills if s not in only_a_name]


@dataclass
class CandidateProfile:
    """What scoring is allowed to see about a candidate. No identity fields."""
    resume_id: str
    text: str                      # redacted resume text
    headline: str = ""             # redacted
    skills: List[str] = field(default_factory=list)
    years_experience: Optional[float] = None


def build_profile(resume: Resume) -> CandidateProfile:
    text = redact_resume(resume)
    return CandidateProfile(
        resume_id=resume.id,
        text=text,
        headline=_redact_for(resume, resume.headline),
        skills=own_skills(resume, text),
        years_experience=resume.years_experience,
    )
