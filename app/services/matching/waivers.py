"""Reads what a job says it does not need: "no Docker, Kubernetes or Terraform is required", "there is no QA team".

A clause that starts with "no", "neither", "none of" or "don't need" is read word by word: the things it lists, then the verb or
marker after them. That settles where it ends, so that a requirement after it keeps its meaning ("No Docker access, Python or
SQL is a must"). The clause is taken out of the line, and requirements.py reads the rest. What refers to the items before it
("Docker, not required", "neither is required") is left for requirements.py.

shortcut: word order and short word lists, no grammar; use AI extraction for more.
"""
from __future__ import annotations

import re
from typing import Callable, List, NamedTuple, Optional, Set, Tuple

ASKED = (r"(?:(?:strictly|absolutely|necessarily|currently|really|even)\s+)?(?:required?|mandatory|essential|necessary|needed|expected|"
         r"a\s+must(?:[\s-]have)?|a\s+requirement|preferred|desirable|a\s+plus|a\s+bonus|nice\s+to\s+have)\b")
# One "not" or "neither" covers the markers linked to it: "not required, expected or preferred", "nor is it preferred".
LINKED = rf"(?:(?:\s*,\s*{ASKED})*\s*(?:/|,?\s*\b(?:or|nor)\s+(?:(?:is|are)\s+(?:it|they)\s+)?){ASKED})*"
KIND = r"(?:(?:skill|tool|language|framework|platform|certification|qualification|requirement)s?|technolog(?:y|ies))"

_PREDICATE = re.compile(rf"(?P<link>(?:that|which)\s+)?(?P<be>(?:is|are|was|were|(?:will|would|shall|may)\s+be)\s+)?(?P<asked>{ASKED}){LINKED}", re.I)
_IDIOM = re.compile(r"(?:required?|needed|necessary)\b", re.I)               # "no ... required" waives more often than "no ... is a must"
_WELCOME = re.compile(r"(?:(?:are|is|can|may|will\s+be)\s+)?(?:(?:also|still|equally|very)\s+)*(?:welcome|encouraged|considered|fine|ok(?:ay)?|apply)\b", re.I)
_OR_ELSE = re.compile(r"\s*[,=]\s*no\s+(?:job|interview|offer|hire|application|deal|chance|entry|point|go)\b", re.I)
_START = re.compile(r"\b(?:no|neither|none|not|without)\b|n['’]t\b", re.I)

_TOKEN = re.compile(
    r"(?P<word>(?:e\.g|i\.e|etc|incl)\.(?=[\s,)])|\d+(?:\.\d+)*\w*|[^\W_][\w+#'’]*(?:(?:-|\.(?=(?:js|net)\b))[\w+#'’]+)*)"
    r"|(?P<comma>,)|(?P<open>\()|(?P<close>\))|(?P<and>[&+])|(?P<slash>(?<=\S)/(?=\S))|(?P<break>/)|(?P<end>(?<!\S)-|-(?!\S)|[^\s\w\"'“”‘’*-])", re.I)
_CONNECTORS = {"or": "or", "nor": "or", "and": "and"}
_JOINS = ("comma", "or", "and", "slash", "break")


def _words(text: str) -> Set[str]:
    return set(text.split())


_IS = _words("is are was were")
_HAS = _words("have has had provide provides offer offers give gives use uses using run runs support supports")
_REQUIRES = _words("require requires need needs expect expects involve involves demand demands")
_ADVERBS = _words("currently now absolutely really still also simply generally typically usually strictly")
_VERBS = _words("is are was were will would can could may must should shall has have had does do did means")
_LINKS = _words("""which meaning so hence thus therefore then because since although though while whereas where however instead but unless if
when until than beyond besides except apart aside outside""")
_SUBJECTS = _words("just only we you they there this that it our your please all some")              # these start a clause after a comma
_PREPOSITIONS = _words("of with in for to on at from by about using")
_NOT_A_WAIVER = _words("doubt question matter problem problems limit limits wonder reason one longer nonsense fear issue issues")
_REFERS_BACK = re.compile(rf"(?:of\s+)?(?:(?:the|these|those|them|which)\b\s*)?(?:(?:two|three|above|following|listed|former|latter)\b\s*)?"
                          rf"(?:(?:programming|above|listed)\s+)?(?:{KIND}\b|one\b)?", re.I)
_DO_NOT = _words("use using need require involve include offer provide expect")                      # "we do not use Docker"
_NOT_ASKED = re.compile(r"\s+(?:be\s+)?(?:required|expected|asked)\s+to\s+(?:know|use|have|learn|work\s+with)\s+", re.I)
_PRONOUNS = _words("it them these those this that either any one much")
_INTRODUCES = set("(:-–—")
_CONDITIONS = _words("if unless who whoever why")
_ADJECTIVES = _words("""prior previous specific particular formal hands-on real actual professional commercial strong deep advanced basic
extensive such additional extra further other existing recent significant working practical production solid any single a an the""")
_ABILITY = _words("""experience expertise knowledge skill skills proficiency familiarity exposure background understanding fluency competence
competency qualification qualifications training need use usage requirement work""")
_PAPERS = _words("""degree degrees diploma diplomas bachelor bachelor's bachelor’s master master's master’s phd doctorate certification
certifications certificate certificates qualification qualifications""")
# What an employer has or gives, unlike what a person can do: "no Docker access" is a statement about the job.
_FACILITIES = _words("""access support budget team teams licence licences license licenses environment environments laptop laptops account
accounts infrastructure server servers cluster clusters setup installation hosting department group staff hardware equipment stack subscription
subscriptions vendor vendors mentor mentors tester testers here available yet provided today onsite on-site""")


class _Token(NamedTuple):
    kind: str                       # "name" (a known skill or certificate), "word", "comma", "or", "and", "slash" ("SQL/Java"),
    # "break" ("SQL / Java"), "open", "close" or "end"
    start: int
    end: int
    word: str


def _tokens(line: str, names: List[Tuple[int, int]]) -> List[_Token]:
    out, upcoming = [], sorted(names, key=lambda span: (span[0], -span[1]), reverse=True)            # the longest first: "AWS Certified"
    for m in _TOKEN.finditer(line):
        while upcoming and upcoming[-1][0] <= m.start():
            start, end = upcoming.pop()
            if not out or start >= out[-1].end:
                out.append(_Token("name", start, end, line[start:end].lower()))
        if out and m.start() < out[-1].end:                                      # "-based" in "Docker-based"
            continue
        end = min(m.end(), upcoming[-1][0]) if upcoming else m.end()            # "required-" in "required-Python"
        word = line[m.start():end].lower().rstrip("-") or m[0]
        out.append(_Token(_CONNECTORS.get(word, m.lastgroup), m.start(), end, word))
    return out + [_Token("name", start, end, line[start:end].lower()) for start, end in reversed(upcoming) if not out or start >= out[-1].end]


class _Clause:
    """One negated clause of a line: its items, what separates them, and the predicate after them."""

    def __init__(self, line: str, tokens: List[_Token], first: int):
        self.line, self.tokens = line, tokens
        self.items: List[List[int]] = []             # the tokens of each item
        self.joins: List[str] = []                   # what stands before each item: "" or the kind of a token
        self.predicate = None
        self._read(first)

    def _read(self, at: int) -> None:
        item, join, tokens = [], "", self.tokens
        while at < len(tokens):
            token = tokens[at]
            if token.kind in ("end", "close"):
                break
            if token.kind == "open":                                            # "no Docker (or Podman) required"
                close = next((i for i in range(at, min(at + 30, len(tokens))) if tokens[i].kind == "close"), None)
                if close is None:
                    break
                item += [i for i in range(at, close) if tokens[i].kind in ("name", "word")]
                at = close + 1
                continue
            if token.kind in _JOINS:
                join, then = self._join(at)
                if not item or then is None or (join == "comma" and "or" in self.joins):
                    break                                                       # a list is complete after its "or"
                self.items.append(item)
                self.joins.append(join)
                item, at = [], then
                continue
            if token.kind == "word":
                self.predicate = _PREDICATE.match(self.line, token.start)
                if self.predicate or token.word in _VERBS or token.word in _LINKS or (token.word in ("no", "neither") and item
                                                                                     and tokens[at - 1].word not in _PREPOSITIONS):
                    if not self.predicate and token.word in _VERBS and join == "comma" and item:
                        at, item = item[0], []                                  # "no Docker, Python is used daily": a new clause
                    break
            item.append(at)
            at += 1
        if item:
            self.items.append(item)
        self.joins = ["", *self.joins][:len(self.items)]
        self.stop = at

    def _join(self, at: int) -> Tuple[str, Optional[int]]:
        """(what joins two items, where the next one starts), or None for the start if a new clause starts there."""
        tokens, join = self.tokens, self.tokens[at].kind
        at += 1
        if join == "comma" and at < len(tokens) and tokens[at].kind in ("or", "and"):
            join = tokens[at].kind
            at += 1
        if join == "or" and at < len(tokens) and tokens[at].word == "no":
            at += 1                                                             # "no Docker or no Kubernetes"
        if at >= len(tokens) or join != "or" and tokens[at].word in _SUBJECTS | _LINKS | {"no", "neither"}:
            return join, None
        return join, at

    # ---- what an item is about --------------------------------------------------------------------------------------------

    def _kinds(self, item: List[int]) -> Set[str]:
        names = [i for i in item if self.tokens[i].kind == "name"]
        words = [self.tokens[i].word for i in item if self.tokens[i].kind == "word"]
        after = [self.tokens[i].word for i in item if names and i > names[-1]]
        if names and not after:
            return {"skill", "ability"} if _ABILITY.intersection(words) else {"skill"}
        noun = (after or words or [""])[-1]
        if noun in _FACILITIES:
            return {f"facility {noun}"} if names else {"other"}
        if names or noun in _ABILITY or _PAPERS.intersection(words):
            return {"ability"}
        return {"other"}

    def _one_list(self, positive: bool) -> bool:
        """Do the items after the first comma belong to the negation too? They do if they are of the same kind: "no Docker expertise,
        Kubernetes experience or Terraform knowledge". If not, "no degree, SQL or Java is required" is one list, but "is a must" is only
        about the last two, unless the line asks for something else as well. "No Docker access" is a statement of its own."""
        kinds = [self._kinds(item) for item in self.items]
        last = kinds[-1]
        for i in range(len(kinds) - 2, -1, -1):                                 # "Docker, Kubernetes or Terraform skills"
            if kinds[i] == {"skill"} and "skill" not in last:
                kinds[i] = last
            elif i:
                break
        first, rest = kinds[0], kinds[1:]
        if any(first & kind or first == {"skill"} and "ability" in kind for kind in rest):
            return True
        names = [any(self.tokens[i].kind == "name" for i in item) for item in self.items]
        idiom = bool(self.predicate and _IDIOM.match(self.predicate["asked"]))
        if names[0] and any(kind.startswith("facility") for kind in first):
            return idiom and not any(names[1:])
        return idiom or positive and names[0]

    def _reach(self, governed: bool, one: bool, neither: bool, positive: bool) -> int:
        """How many of the items the negation covers. `one`: the words before it make one statement of a list, if there is no second verb."""
        joins, predicate = self.joins, self.predicate
        be = predicate["be"].strip().lower() if predicate and predicate["be"] and not predicate["link"] else ""
        if neither:
            return len(joins)
        if governed and be:                                                     # "there is no Docker access, Python is a must"
            return next((i for i, join in enumerate(joins) if join in ("comma", "and")), len(joins))
        linked = next((i for i, join in enumerate(joins) if i and join not in ("or", "slash")), len(joins))
        if linked == len(joins):
            return linked
        if joins[linked] == "and" or one and not predicate and "and" in joins[linked:]:
            whole = be != "is" and self._one_list(positive) if predicate else one           # "No Docker and Python is required"
        elif joins[linked] == "break":
            whole = predicate and predicate["link"] or self._one_list(positive)
        elif "or" not in joins[linked:]:
            whole = False                                                       # "No Docker needed, Python, SQL"
        elif one or predicate and predicate["link"] or governed and not predicate:
            whole = True                                                        # "requires no Docker, SQL or Java", "that is mandatory"
        else:
            whole = self._one_list(positive or governed)
        return len(joins) if whole else linked

    def _new_clause(self, item: List[int], governed: bool) -> Optional[int]:
        """Where a new clause starts within an item, without any separator: "(there is) no QA team Python testing is expected"."""
        for before, i in zip(item, item[1:]):
            word = self.tokens[before].word
            if self.tokens[i].kind == "name" and word not in _PREPOSITIONS and (
                    word in _FACILITIES or governed and self.predicate and self.predicate["be"] and word not in _ADJECTIVES):
                return before
        return None

    def end(self, governed: bool, one: bool, neither: bool, positive: bool) -> Tuple[int, int]:
        """(where the negated part ends in the line, the token to go on with)."""
        tokens = self.tokens
        cut = self._new_clause(self.items[0], governed)
        if cut is not None:
            return tokens[cut].end, cut + 1
        reach = self._reach(governed, one, neither, positive)
        if reach == len(self.items) and self.predicate:
            then, end = self.stop, self.predicate.end()
            while then < len(tokens) and tokens[then].start < end:
                then += 1
            if then + 1 < len(tokens) and tokens[then].word in ("in", "with", "of") and tokens[then + 1].kind == "name" \
                    and tokens[self.items[-1][-1]].word in _ABILITY:             # "no prior experience needed in Python or SQL"
                last = _Clause(self.line, tokens, then + 1)
                then = last.items[-1 if "or" in last.joins else 0][-1] + 1
                end = tokens[then - 1].end
            return end, then
        last = self.items[reach - 1]
        if reach == 1 and not self.predicate:                                   # "No sponsorship for this Python role"
            for before, i in zip(last, last[1:]):
                if tokens[i].word in _PREPOSITIONS and tokens[before].word not in _ABILITY:
                    return tokens[before].end, i
        return tokens[last[-1]].end, last[-1] + 1


def _is_start(token: _Token) -> bool:
    return token.kind == "word" and (token.word in ("no", "neither", "none", "not", "without") or token.word.endswith(("n't", "n’t")))


def _first_item(line: str, tokens: List[_Token], at: int) -> Optional[int]:
    """The token where the items of a negation start, or None if tokens[at] starts none, or refers to the items before it."""
    word, after = tokens[at].word, tokens[at + 1:at + 4]
    before = tokens[at - 1].word if at else ""
    if not after:
        return None
    if word in ("no", "neither", "none"):
        if word == "no" and (before in _PREPOSITIONS or before == "under" or _conditional(tokens, at)):
            return None                                                         # "with no supervision", "if you have no Python experience"
        if after[0].word in _NOT_A_WAIVER or len(after) > 1 and after[1].word == "than":
            return None                                                         # "no less than 3 years of Python"
        if word == "no" and after[0].word == "such":
            return None if re.match(rf"{KIND}\b", line[after[1].start:] if len(after) > 1 else "", re.I) else at + 1
        if word == "no" and after[0].word == "need":
            return at + 3 if len(after) > 2 and after[1].word in ("for", "to") else None
        if word != "no":
            back = _REFERS_BACK.match(line, after[0].start)
            first = next((i for i in range(at + 1, len(tokens)) if tokens[i].start >= back.end()), None)
            if first is None or tokens[first].kind != "name" and back.end() > after[0].start or tokens[first].word in _VERBS \
                    or "former" in back[0].lower() or _PREDICATE.match(line, tokens[first].start):
                return None                                                     # "neither of these is required", "neither required nor preferred"
            return first
        return at + 1
    if _conditional(tokens, at):
        return None                                                             # "if you do not use Python, don't apply"
    if word == "without":
        return at + 1 if before in ("candidates", "applicants", "people", "those", "anyone", "even") else None
    told = _NOT_ASKED.match(line, tokens[at].end)                               # "you will not be required to know Docker"
    if told:
        return next((i for i in range(at + 1, len(tokens)) if tokens[i].start >= told.end()), None)
    if after[0].word in _DO_NOT:                                                # "don't need", "we do not use Docker"
        first = at + 2 + (2 if after[0].word == "need" and len(after) > 2 and after[1].word == "to" else 0)
        return None if first >= len(tokens) or tokens[first].word in _PRONOUNS or _PREDICATE.match(line, tokens[first].start) else first
    if word == "not" and after[0].kind == "name" and before != "or" and line[after[0].end:after[0].end + 1] != "-":
        return at + 1                                                           # "Python, not Docker"
    return None


def _conditional(tokens: List[_Token], at: int) -> bool:
    """Is there an "if" or "who" earlier in this clause?"""
    start = at
    while start and at - start < 15 and tokens[start - 1].kind not in ("end", "comma", "close"):
        start -= 1
    return any(t.word in _CONDITIONS for t in tokens[start:at])


def take_out(line: str, find_names: Callable[[str], List[Tuple[int, int]]]) -> Tuple[str, List[str]]:
    """(`line` without its negated clauses, those clauses). `find_names` gives where the skills and certificates are in a line."""
    if not _START.search(line):
        return line, []
    tokens = _tokens(line, find_names(line))
    kept, gone, at, i, positive = [], [], 0, 0, False
    while i < len(tokens):
        token = tokens[i]
        if not _is_start(token):
            positive |= token.kind == "name"
            i += 1
            continue
        first = _first_item(line, tokens, i)
        clause = first is not None and _Clause(line, tokens, first)
        if not clause or not clause.items or not _is_negated(clause):
            i += 1
            continue
        verb = next((t.word for t in reversed(tokens[max(0, i - 3):i]) if t.word not in _ADVERBS), "")
        never = tokens[i + 1].word in _DO_NOT or bool(_NOT_ASKED.match(line, token.end))        # "we do not use Docker"
        governed = never or token.word == "no" and (verb in _IS | _HAS | _REQUIRES or verb.endswith(("'s", "’s")))
        next_name = clause.predicate and next((t for t in map(tokens.__getitem__, range(clause.stop, len(tokens)))      # what the line asks after it
                                               if t.start >= clause.predicate.end() and (t.kind == "name" or _is_start(t))), None)
        if never and not clause.predicate:
            clause.joins = ["or"] * len(clause.items)                           # "you don't need Docker, SQL and Java": all of it
        one = never or governed and (verb in _REQUIRES or bool(clause.predicate) and verb not in _HAS)       # "requires no ...", "there is no ... needed"
        end, then = clause.end(governed, one, token.word in ("neither", "none"),
                               positive or bool(next_name and next_name.kind == "name"))
        start = token.start
        gone.append(line[start:end])
        before = tokens[i - 1].word if i else ""
        bare = clause.predicate and before in _INTRODUCES and all(tokens[j].word in _ABILITY | _ADJECTIVES for item in clause.items for j in item)
        if before == "(" and then < len(tokens) and tokens[then].kind == "close" and not bare:      # "Python (no degree required), SQL"
            start, end, then = tokens[i - 1].start, tokens[then].end, then + 1
            kept.append(line[at:start])
        elif bare:
            kept += [line[at:start], "not required"]                            # "Python: no experience needed" is about Python
        else:
            kept += [line[at:start], "; "]
        at, i = end, then
    return ("".join(kept) + line[at:] if gone else line), gone


def _is_negated(clause: _Clause) -> bool:
    """False for "no other mandatory skills beyond Python" and "no substitute for essential SQL": the marker describes a noun there."""
    if clause.tokens[clause.items[0][0] - 1].word == "without":
        return bool(clause.stop < len(clause.tokens) and _WELCOME.match(clause.line, clause.tokens[clause.stop].start))
    if _OR_ELSE.match(clause.line, clause.tokens[clause.items[-1][-1]].end):
        return False                                                            # "No Python, no job"
    if clause.predicate and not clause.predicate["be"]:
        after = clause.line[clause.predicate.end():].lstrip()
        token = next((t for t in clause.tokens[clause.stop:clause.stop + 8] if t.start >= clause.predicate.end()), None)
        return not (after and token and (token.kind == "name" or token.word in _ABILITY or re.match(rf"{KIND}\b", token.word)))
    return True
