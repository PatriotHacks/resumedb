"""One form for letters that are written in several ways, for finding names and words: "Núñez", "NUNEZ" and "Nun\u0303ez". Used by
the search, and by redaction and its privacy gate (matching/sensitive.py)."""
from __future__ import annotations

import re
import unicodedata

PLAIN = {c: "-" for c in (0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2043, 0x2212, 0xFE58, 0xFE63, 0xFF0D)}
PLAIN.update({c: " " for c in (0x00A0, 0x1680, *range(0x2000, 0x200B), 0x202F, 0x205F, 0x3000)})
PLAIN.update({c: chr(c - 0xFEE0) for c in range(0xFF01, 0xFF5F) if c != 0xFF0D})      # full-width ASCII


# Not basic Latin, so no "ª" and "µ"; and not the two ligatures that stand for whole phrases of up to 18 characters.
_LATER_LETTERS = re.compile("[^\\W\\d_\x00-\u02ff\ufdfa\ufdfb]+")


def same_letters(text: str) -> str:
    """One spelling for letters Unicode can write in several ways: "é" as one character or as "e" and an accent, "ﬁ"
    as a ligature or as "fi". Names must be compared in this form. Signs such as "™" stay what they are."""
    if text.isascii():
        return text
    text = _LATER_LETTERS.sub(lambda m: unicodedata.normalize("NFKC", m.group()), text)
    return unicodedata.normalize("NFC", text)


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


_SIMPLE = _Simple(PLAIN)


def simple_letters(text: str) -> str:
    """`text` in lower case, without accents, and with look-alike letters as Latin ones, so "Núñez", "NUNEZ" and a
    "Nunez" with a Cyrillic "e" are equal. Always the same length as `text`. Only for finding, never kept."""
    return text.translate(_SIMPLE)


def search_form(text: str) -> str:
    """The form in which search words and what is searched are compared."""
    return simple_letters(same_letters(text))
