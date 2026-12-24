"""Personal details that a line break cuts in two, for redaction and the privacy gate alike.

PDFs break a line wherever the page is full, and the detectors read one line at a time. Here the same detectors read every two
neighbouring lines as one, and only what crosses the break counts. Lines that merely follow each other have to stay, so each kind
of detail has a rule for when it really goes on in the next line.

Narrow columns can spread a detail over three lines, so there every other break is then taken for a blank and the rest read again.

shortcut: a detail over four lines, or in columns that were read one after the other, is missed.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from typing import Callable, Iterator, List, NamedTuple, Optional, Sequence, Tuple

from .sensitive import (EXTRA_DETECTORS, IBAN_RE, PEOPLE, PUBLIC_DOTTED, TLDS, card_exempt, drop_invisible, is_ordinary_word,
                        shadow, simple_letters, skill_exempt, value_pattern, CARD_RE)

Span = Tuple[str, int, int]                     # what it is, and where in the text
_Part = Tuple[int, int, str, int, int]          # a stretch before the break, what joins it, and a stretch after it
_NARROW = 24                                    # a line of at most this length can be the middle of a detail
_WINDOW = 120                                   # of each line: longer than any detail
_LINE = re.compile(r"\S(?:[^\n]*\S)?")
_BULLET = re.compile(r"[•·▪●○◦‣▸►➢✓*–—-][ \t]")
HEADINGS = set("""summary profile objective education academic background history employment work career experience expertise
skills competencies strengths highlights achievements accomplishments responsibilities duties projects certifications
certificates licenses licences qualifications requirements training courses coursework publications awards honors honours
interests hobbies activities languages references volunteer volunteering key core technical professional personal relevant
selected additional about overview remote curriculum vitae resume cv information details contact""".split())
_VERBS = set("""built led ran wrote taught grew drove won oversaw set made held kept managed worked designed developed created
implemented helped supported served shipped trained migrated maintained improved introduced reduced increased joined mentored
coordinated delivered owned launched moved cut using including""".split())                    # they start a line of their own


class _Found(NamedTuple):
    """A detail that crosses a break: the match, its text on each side, and what stands around it in the two lines."""
    match: "re.Match"
    before: str
    first: str
    second: str
    rest: str


class _View:
    """Stretches of a text on both sides of a line break, each written as one line, and where they came from."""

    def __init__(self, text: str, parts: Iterator[_Part]):
        self._parts, self._starts, lines, at = list(parts), [], [], 0
        for start, end, joint, then, stop in self._parts:
            self._starts.append(at)
            lines.append(text[start:end] + joint + text[then:stop])
            at += len(lines[-1]) + 3
        self.text = "\n\0\n".join(lines)                # a pattern with \s can't run over the NUL into the next one

    def around(self, at: int) -> Tuple[int, int, int, int]:
        """For an offset in the view: where its two lines start, the first one ends, the second one starts and ends."""
        i = bisect_right(self._starts, at) - 1
        start, end, joint, then, stop = self._parts[i]
        cut = self._starts[i] + end - start
        return self._starts[i], cut, cut + len(joint), cut + len(joint) + stop - then

    def crossing(self, rx: "re.Pattern", text: str) -> Iterator[_Found]:
        """What `rx` finds on both sides of a break in `text`: the view's own, or a form of it with the same offsets."""
        for m in rx.finditer(text):
            start, cut, then, stop = self.around(m.start())
            if m.start() < cut and m.end() > then:
                yield _Found(m, text[start:m.start()], text[m.start():cut], text[then:m.end()], text[m.end():stop])

    def spans(self, label: str, start: int, end: int) -> List[Span]:
        """view[start:end] in the original text, one span for each side of the break."""
        i = bisect_right(self._starts, start) - 1
        line, line_end, _, then, _ = self._parts[i]
        _, cut, after, _ = self.around(start)
        before = [(label, line + start - self._starts[i], line_end)] if start < cut else []
        return before + ([(label, then + max(start - after, 0), then + end - after)] if end > after else [])


def _line_pairs(text: str) -> Iterator[_Part]:
    """Every two lines that follow each other, without a blank where a hyphen, "/", "@" or "_" stands at the break."""
    lines = [m.span() for m in _LINE.finditer(text)]
    for (start, end), (then, stop) in zip(lines, lines[1:]):
        if text.count("\n", end, then) == 1 and not _BULLET.match(text, then):
            no_blank = (text[end - 1] in "-/@_" and end - start > 1 and not text[end - 2].isspace()         # " -" is a dash
                        or text[then] in "-/@_")
            yield max(start, end - _WINDOW), end, "" if no_blank else " ", then, min(stop, then + _WINDOW)


def _wider(text: str) -> Tuple[str, List[int]]:
    """The text with a blank for every other break between narrow lines, so any three of them are two, and where. Offsets stay."""
    lines, out, joined = [m.span() for m in _LINE.finditer(text)], list(text), []
    for (start, end), (then, stop) in list(zip(lines, lines[1:]))[::2]:
        if min(end - start, stop - then) <= _NARROW and text.count("\n", end, then) == 1 and not _BULLET.match(text, then):
            joined.append(text.index("\n", end))
            out[joined[-1]] = " "
    return "".join(out), joined


def _broken_words(text: str) -> Iterator[_Part]:
    """What stands directly before and after each break, as one word. A hyphen at the break is left out."""
    for m in re.finditer(r"(?<!\S)(\S{1,80}?)-?[ \t]*\n[ \t]*(\S{1,80})", text):
        yield m.start(1), m.end(1), "", m.start(2), m.end(2)


# ---- does it really go on in the next line? -----------------------------------------------------------------------------

_YEAR = re.compile(r"(?:19|20)\d\d(?!\d)")
_ENDS = re.compile(r"[ \t]*(?:$|[^\w(\s])")
_ENDS_NAME = re.compile(_ENDS.pattern + r"|[ \t]+(?:and|or|who|at|in|from|of|for|to|on|with|by|as|is|was|has|had|since)\b")


def _ordinary(text: str) -> bool:
    """True if there is a skill, a job word or a word of a heading in it."""
    words = [w.strip(".'’-").lower() for w in re.findall(r"[^\W\d_][\w.'’+#-]*", text)]
    return any(is_ordinary_word(part) or part in HEADINGS for word in words for part in {word, *word.split("-")})


def _always(found: _Found) -> bool:
    return True


def _phone(found: _Found) -> bool:
    """Not a whole number, or a round one, with another number below it, and not one above "2015 - 2019"."""
    if found.first.endswith("-"):
        return True
    number = re.search(r"[\d ().+-]*\Z", found.before + found.first).group()
    return len(re.sub(r"\D", "", number)) < 10 and not number.endswith("000") and not _YEAR.match(found.second)


def _id_number(found: _Found) -> bool:
    if found.first.endswith("-"):
        return True
    if re.search(r"\d", found.first):
        return bool(_ENDS.match(found.rest)) and not _YEAR.match(found.second)
    return not re.match(r"[a-z]{3,}\b|(?:19|20)\d\d(?!\d)", found.second, re.I)                      # "Nurse, NHS" / "Java 17"


def _iban(found: _Found) -> bool:
    """Its check digits tell a bank account number from other text of that shape."""
    value = re.sub(r"[^A-Z0-9]", "", found.match.group().upper())
    return int("".join(str(int(c, 36)) for c in value[4:] + value[:4])) % 97 == 1


_PROFILE_START = re.compile(r"(?:\b(?:linkedin\.com(?:/(?:in|pub))?|(?:github|gitlab|bitbucket|twitter|x|facebook|instagram|"
                            r"medium|behance|dribbble|kaggle)\.com|t\.me)|(?<!\w)/in)/@?\Z", re.I)
_USERNAME = re.compile(r"(?:(?:in|pub)/)?@?(?P<user>(?=[\w.-]*[a-z])(?![A-Z][a-z]*(?![\w-]))\w[\w.-]*)")          # not "Summary"


def _username(found: _Found) -> bool:
    if found.first.endswith(("-", "_")):
        return found.second.lower() not in PUBLIC_DOTTED                                             # "front-" / "ASP.NET"
    user = found.match.groupdict().get("user")                                   # a label and a username
    if user is None and not _PROFILE_START.search(found.first):                 # "https://a.example/projects/" is complete
        return False
    name = _USERNAME.match(user or found.second)
    clear = not user or re.search(r"[\d_]", user) or re.search(r"[:=]", found.match.group()) or _ENDS.match(found.rest)
    return bool(name and clear) and not _ordinary(name.group("user"))


_STREET_ENDS = re.compile(r"\d.*[^\W\d_].*\b(?:St|Street|Rd|Road|Ave|Avenue|Blvd|Boulevard|Ln|Lane|Dr|Drive|Ct|Court|Way|Pl|Place|"
                          r"Sq|Square|Terrace|Hwy|Highway|Close|Crescent|Gardens|Hill|Park)\b", re.I)


def _street(found: _Found) -> bool:
    """A number, a name and "Street", all in capitals and nothing after them; or the town and postcode below one."""
    if _STREET_ENDS.search(found.first):
        return bool(re.search(r"\d{5}(?:-\d{4})?\Z", found.second))
    words = re.findall(r"(?<!\w)(?:[^\W\d_]|\d+(?:st|nd|rd|th)\b)[\w'’-]*", found.match.group())
    return (len(words) > 1 and not any(w[0].islower() for w in words) and bool(_ENDS.match(found.rest))
            and not re.search(r"(?<!\d)(?:19|20)\d\d\Z", found.first) and not _ordinary(found.match.group()))


_LABEL_ONLY = re.compile(r"(?:[:#,–—-]|\b(?:birth|birth[ \t]*date|birthday|d\.?o\.?b\.?|born))\Z", re.I)


def _below_label(found: _Found) -> bool:
    """A short value under a line that is only its label."""
    return (bool(_LABEL_ONLY.search(found.first)) and len(found.second) <= 40 and len(found.second.split()) <= 4
            and ":" not in found.second and not _ordinary(found.second))


_NEEDS_A_NAME = ("report", "posted", "referred", "signed", "reach", "send", "email", "attn")      # "Reports to" / "Casey Synth"
_HALF_A_NAME = re.compile(r"^\S+$|(?:-|(?<!\w)\w\.|(?<!\w)(?:de|van|von|der|den|la|el|al|bin|ibn|da|di|dos|du|del|ten))$", re.I)


def _name(found: _Found, name: str, start: int, cut: int, then: int, stop: int) -> bool:
    text, end = found.match.string, start + len(name)
    below = text[max(start, then):end]
    if end <= then or _ordinary(below) or below.split()[0].lower() in _VERBS:                    # "Dr. Synth" / "Built in"
        return False
    if start < cut:                                                            # "Casey" / "Synth", not "Casey Synth" / "Acme"
        return bool(_HALF_A_NAME.search(text[start:cut]) and _ENDS_NAME.match(text[end:stop]))
    return not found.match.groupdict().get("label") or _labelled(found, start)


def _labelled(found: _Found, start: int) -> bool:
    label = found.match.groupdict().get("label")
    return bool(label) and (":" in found.match.string[found.match.start():start] or label.lower().startswith(_NEEDS_A_NAME))


_EMAIL = re.compile(rf"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.(?:{TLDS})(?![\w-])", re.I)


def _email(found: _Found) -> bool:
    """"jo@exam" / "ple.com" or "jo.ref" / "eree@mail.example", but not "Python." / "jo@mail.example"."""
    if "@" in found.first:
        return "." not in found.first.split("@")[1] and found.second.lower() not in PUBLIC_DOTTED
    return bool(re.search(r"[._+]", found.first)) and not found.first[0].isupper() and not _ordinary(found.first)


# ---- the search ---------------------------------------------------------------------------------------------------------

_RULES = {"email": _always, "web address": _username, "social handle": _username, "phone number": _phone,
          "identification number": _id_number, "street address": _street, "birth date": _always,
          "address line": _below_label, "personal characteristic": _below_label, "contact line": _below_label}
_ONLY_HERE: List[Tuple[str, "re.Pattern", Optional[Callable], Callable]] = [
    ("card number", CARD_RE, card_exempt, _always), ("bank account number", IBAN_RE, None, _iban)]


def _split_lines(text: str, detectors: list, wider: Sequence[int] = ()) -> List[Span]:
    """`wider`: where _wider() joined lines. Only pairs with such a line are read then. Ordinary lines look like one more often
    there, so more is asked of a name and a street."""
    found: List[Span] = []
    lines = _View(text, (pair for pair in _line_pairs(text) if not wider or bisect_right(wider, pair[0]) < bisect_right(wider, pair[4])))
    plain = shadow(lines.text)
    for label, rx, exempt, goes_on in [(*d, _RULES[d[0]]) for d in [*detectors, *EXTRA_DETECTORS] if d[0] in _RULES] + _ONLY_HERE:
        for part in lines.crossing(rx, plain):
            if not (exempt and exempt(part.match)) and goes_on(part) and not (
                    wider and goes_on is not _always and (goes_on is _street or _ordinary(re.sub(r"^\W*\w+", "", part.match.group())))):
                found += lines.spans(label, *part.match.span())
    for rx, judge in PEOPLE:
        for part in lines.crossing(rx, lines.text):
            name, start = judge(part.match), part.match.start("name")
            if name and _name(part, name, start, *lines.around(start)[1:]) and not (wider and (_ordinary(name) or not _labelled(part, start))):
                found += lines.spans("named person", start, start + len(name))
    return found


def split_details(text: str, detectors: list, values: Optional[List[str]] = None) -> List[Span]:
    """Where split details are in `text`, a result of drop_invisible(). `detectors` are those of redact.py, as
    (label, pattern, exempt(match) or None), and `values` identify the candidate."""
    found = _split_lines(text, detectors)
    wider, joined = _wider(text)
    if joined:
        found += [(label, start + m.start(), start + m.end()) for label, start, end in _split_lines(wider, detectors, joined)
                  for m in re.finditer(r"[^\n]+", text[start:end])]
    words = _View(text, _broken_words(text))
    for part in words.crossing(_EMAIL, shadow(words.text)):
        if _email(part):
            found += words.spans("email", *part.match.span())
    simple = simple_letters(words.text)
    for value in values or []:
        value = drop_invisible(value or "").strip()
        if len(value) >= 4 and not re.search(r"\s", value):                    # "in" / "a" is not Ina, nor "Ann" / "Otto" a break in a word
            exempt = skill_exempt(value, values, words.text)
            for part in words.crossing(re.compile(value_pattern(value)), simple):
                if not (exempt and exempt(part.match)):
                    found += words.spans("name or contact value", *part.match.span())
    return found


def usernames(header: str, link: "re.Pattern") -> List[str]:
    """What group 1 of `link` finds over the line breaks of a resume's header."""
    lines = _View(header, _line_pairs(header))
    return [part.match.group(1) for part in lines.crossing(link, lines.text) if _username(part)]
