"""Checks applied to EVERY engine's output (built-in or custom) before the website uses it.

The website never trusts an engine: ids must be ones it sent, each at most once; scores must
be finite numbers from 0 to 100; reasons must be well-formed; and the order must match the
scores (unless the engine says `ranking="as_given"`). Anything else raises EngineOutputError and
the website falls back (or shows an error, depending on MATCH_ENGINE_FALLBACK).
Text fields are length-limited and stripped of control characters. The website HTML-escapes
everything it shows, so engines should return plain text.
"""
from __future__ import annotations

import math
import numbers
import re
from typing import List, Optional

from .errors import EngineOutputError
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
    value = _CONTROL.sub(" ", value).strip()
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


def _own(value, allowed):
    """The framework's own copy of a value already checked against `allowed`: an engine's object could change or raise later."""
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


def _reasons(items, what: str) -> List[MatchReason]:
    if items is None:
        return []
    if not isinstance(items, (list, tuple)):
        raise EngineOutputError(f"{what} must be a list")
    if len(items) > MAX_REASONS:
        raise EngineOutputError(f"{what} has more than {MAX_REASONS} entries")
    out = []
    for r in items:
        if not isinstance(r, MatchReason):
            raise EngineOutputError(f"{what} entries must be MatchReason objects")
        requirement = clean_text(r.requirement, MAX_REQUIREMENT_CHARS, f"{what} requirement")
        if not requirement:
            raise EngineOutputError(f"{what} requirement can't be empty")
        credit: Optional[float] = None
        if r.credit is not None:
            credit = _number(r.credit, f"{what} credit")
            if not 0.0 <= credit <= 1.0:
                raise EngineOutputError(f"{what} credit must be between 0 and 1")
        if r.importance not in IMPORTANCES:
            raise EngineOutputError(f"{what} importance must be 'must', 'nice' or None")
        out.append(MatchReason(requirement, clean_text(r.detail, MAX_DETAIL_CHARS, f"{what} detail"), credit,
                               _own(r.importance, IMPORTANCES)))
    return out


def validate_response(request: MatchRequest, response: EngineResponse) -> EngineResponse:
    """Return a cleaned copy of `response`, or raise EngineOutputError."""
    if not isinstance(response, EngineResponse):
        raise EngineOutputError("match() must return an EngineResponse")
    if not isinstance(response.results, (list, tuple)):
        raise EngineOutputError("results must be a list")
    if response.ranking not in RANKINGS:
        raise EngineOutputError("ranking must be 'by_score' or 'as_given'")
    if len(response.results) > len(request.candidates):
        raise EngineOutputError("more results than candidates")
    allowed = {c.candidate_id: c.candidate_id for c in request.candidates}       # -> the request's own id
    seen, cleaned = set(), []
    for r in response.results:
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
    if response.ranking == "by_score":
        for a, b in zip(cleaned, cleaned[1:]):
            if b.score > a.score + SCORE_TOLERANCE:
                raise EngineOutputError("results are not in best-first order by score "
                                        "(sort them, or return ranking='as_given')")
    notes = response.notes if isinstance(response.notes, (list, tuple)) else None
    if notes is None or len(notes) > MAX_NOTES:
        raise EngineOutputError(f"notes must be a list of at most {MAX_NOTES} items")
    criteria = response.criteria if isinstance(response.criteria, (list, tuple)) else None
    if criteria is None or len(criteria) > MAX_CRITERIA:
        raise EngineOutputError(f"criteria must be a list of at most {MAX_CRITERIA} items")
    clean_criteria = []
    for c in criteria:
        if not isinstance(c, Criterion):
            raise EngineOutputError("criteria entries must be Criterion objects")
        if c.importance not in IMPORTANCES:
            raise EngineOutputError("criterion importance must be 'must', 'nice' or None")
        weight = None if c.weight is None else _number(c.weight, "criterion weight")
        clean_criteria.append(Criterion(clean_text(c.label, MAX_REQUIREMENT_CHARS, "criterion label"),
                                        _own(c.importance, IMPORTANCES), weight))
    return EngineResponse(
        results=cleaned, summary=clean_text(response.summary, MAX_NOTE_CHARS, "summary"),
        notes=[clean_text(n, MAX_NOTE_CHARS, "note") for n in notes if clean_text(n, MAX_NOTE_CHARS, "note")],
        criteria=clean_criteria, ranking=_own(response.ranking, RANKINGS),
        extras=response.extras if isinstance(response.extras, dict) else {})
