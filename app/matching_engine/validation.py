"""Checks applied to EVERY engine's output (built-in or custom) before the website uses it.

The website never trusts an engine: ids must be ones it sent, each at most once; scores must
be finite numbers from 0 to 100; reasons must be well-formed; and the order must match the
scores (unless the engine says `ranking="as_given"`). Anything else raises EngineOutputError and
the website falls back (or shows an error, depending on MATCH_ENGINE_FALLBACK).
Text fields are length-limited, stripped of control characters and free of lone surrogates. The website HTML-escapes
everything it shows, so engines should return plain text.
"""
from __future__ import annotations

import math
import numbers
import re
import traceback
from itertools import islice
from typing import List, Optional

from app.validation import valid_unicode

from .errors import ENGINE_FAILURES, EngineOutputError, without_engine_text
from .types import CandidateInput, CandidateResult, Criterion, EngineResponse, JobInput, MatchReason, MatchRequest

MAX_REASONS = 50                 # per list, per candidate
MAX_REQUIREMENT_CHARS = 200
MAX_DETAIL_CHARS = 500
MAX_NOTE_CHARS = 300
MAX_NOTES = 10
MAX_CRITERIA = 100
MAX_CANDIDATES = 5000
MAX_JOB_CHARS = 200_000
IMPORTANCES = (None, "must", "nice")
RANKINGS = ("by_score", "as_given")
SCORE_TOLERANCE = 1e-9

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def clean_text(value, limit: int, what: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise EngineOutputError(f"{what} must be text, not {type(value).__name__}")
    value = valid_unicode(_CONTROL.sub(" ", value)).strip()
    return value[:limit]


def _number(value, what: str) -> float:
    """A finite float. Any real number type is accepted (int, float, Fraction, numpy floats), fractions
    are kept exactly as given (no rounding), and integers too large for a float are rejected cleanly."""
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise EngineOutputError(f"{what} must be a number, not {type(value).__name__}")
    try:
        value = float(value)
    except (OverflowError, ValueError, TypeError):
        raise EngineOutputError(f"{what} is too large to be a valid number") from None
    if not math.isfinite(value):
        raise EngineOutputError(f"{what} must be a finite number")
    return value


def _own(value, allowed, message: str):
    """The framework's own copy of a value that must be one of `allowed`: an engine's object could change or raise later.
    For the same reason every attribute of a response is read only once below."""
    if value not in allowed:
        raise EngineOutputError(message)
    return allowed[allowed.index(value)]


def validate_request(request: MatchRequest) -> None:
    """Sanity-check a request (the website builds it; engine tests can use this too)."""
    if not isinstance(request, MatchRequest) or not isinstance(request.job, JobInput):
        raise EngineOutputError("not a MatchRequest")
    if not request.job.text.strip() or len(request.job.text) > MAX_JOB_CHARS:
        raise EngineOutputError("the job description is empty or too long")
    if not isinstance(request.top_n, int) or request.top_n < 1:
        raise EngineOutputError("top_n must be a positive integer")
    if len(request.candidates) > MAX_CANDIDATES:
        raise EngineOutputError("too many candidates")
    seen = set()
    for c in request.candidates:
        if not isinstance(c, CandidateInput) or not c.candidate_id or c.candidate_id in seen:
            raise EngineOutputError("candidate ids must be non-empty and unique")
        seen.add(c.candidate_id)


def _items(value, limit: int, not_a_list: str, too_many: str) -> list:
    """At most `limit` items of a list or tuple, counted while reading: an engine's own list class can lie about its length."""
    if not isinstance(value, (list, tuple)):
        raise EngineOutputError(not_a_list)
    items = list(islice(iter(value), limit + 1))
    if len(items) > limit:
        raise EngineOutputError(too_many)
    return items


def _reasons(items, what: str) -> List[MatchReason]:
    if items is None:
        return []
    out = []
    for r in _items(items, MAX_REASONS, f"{what} must be a list", f"{what} has more than {MAX_REASONS} entries"):
        if not isinstance(r, MatchReason):
            raise EngineOutputError(f"{what} entries must be MatchReason objects")
        requirement = clean_text(r.requirement, MAX_REQUIREMENT_CHARS, f"{what} requirement")
        if not requirement:
            raise EngineOutputError(f"{what} requirement can't be empty")
        credit: Optional[float] = r.credit
        if credit is not None:
            credit = _number(credit, f"{what} credit")
            if not 0.0 <= credit <= 1.0:
                raise EngineOutputError(f"{what} credit must be between 0 and 1")
        importance = _own(r.importance, IMPORTANCES, f"{what} importance must be 'must', 'nice' or None")
        out.append(MatchReason(requirement, clean_text(r.detail, MAX_DETAIL_CHARS, f"{what} detail"), credit, importance))
    return out


def validate_response(request: MatchRequest, response: EngineResponse) -> EngineResponse:
    """Return a cleaned copy of `response`, or raise EngineOutputError."""
    if not isinstance(response, EngineResponse):
        raise EngineOutputError("match() must return an EngineResponse")
    results = _items(response.results, len(request.candidates), "results must be a list", "more results than candidates")
    ranking = _own(response.ranking, RANKINGS, "ranking must be 'by_score' or 'as_given'")
    allowed = {c.candidate_id: c.candidate_id for c in request.candidates}       # -> the request's own id
    seen, cleaned = set(), []
    for r in results:
        if not isinstance(r, CandidateResult):
            raise EngineOutputError("results entries must be CandidateResult objects")
        candidate_id = r.candidate_id
        candidate_id = allowed.get(candidate_id) if isinstance(candidate_id, str) else None
        if candidate_id is None:
            raise EngineOutputError("a result names a candidate id that was not in the request")
        if candidate_id in seen:
            raise EngineOutputError("a candidate id appears more than once in the results")
        seen.add(candidate_id)
        score = _number(r.score, "score")
        if not 0.0 <= score <= 100.0:
            raise EngineOutputError(f"score {score} is outside 0 to 100")
        cleaned.append(CandidateResult(
            candidate_id=candidate_id, score=score,
            reasons=_reasons(r.reasons, "reasons"), missing=_reasons(r.missing, "missing"),
            method=clean_text(r.method, 60, "method"), note=clean_text(r.note, MAX_NOTE_CHARS, "note")))
    if ranking == "by_score":
        for a, b in zip(cleaned, cleaned[1:]):
            if b.score > a.score + SCORE_TOLERANCE:
                raise EngineOutputError("results are not in best-first order by score "
                                        "(sort them, or return ranking='as_given')")
    notes = _items(response.notes, MAX_NOTES, *[f"notes must be a list of at most {MAX_NOTES} items"] * 2)
    criteria = _items(response.criteria, MAX_CRITERIA, *[f"criteria must be a list of at most {MAX_CRITERIA} items"] * 2)
    clean_criteria = []
    for c in criteria:
        if not isinstance(c, Criterion):
            raise EngineOutputError("criteria entries must be Criterion objects")
        importance = _own(c.importance, IMPORTANCES, "criterion importance must be 'must', 'nice' or None")
        weight = c.weight
        weight = None if weight is None else _number(weight, "criterion weight")
        clean_criteria.append(Criterion(clean_text(c.label, MAX_REQUIREMENT_CHARS, "criterion label"), importance, weight))
    extras = response.extras
    return EngineResponse(
        results=cleaned, summary=clean_text(response.summary, MAX_NOTE_CHARS, "summary"),
        notes=[note for note in (clean_text(n, MAX_NOTE_CHARS, "note") for n in notes) if note],
        criteria=clean_criteria, ranking=ranking, extras=extras if isinstance(extras, dict) else {})


def read_response(request: MatchRequest, response):
    """The validated response, or the error to report. Returned, not raised: its text is ours, an engine's is not."""
    try:
        return validate_response(request, response)
    except EngineOutputError as exc:
        *_, (frame, _line) = traceback.walk_tb(exc.__traceback__)
        # Otherwise raised by the engine's own object while it was read.
        return exc if frame.f_globals is globals() else without_engine_text(exc)
    except ENGINE_FAILURES:                                # a malformed object validation couldn't even read
        return EngineOutputError("the engine returned an object the website could not read")
