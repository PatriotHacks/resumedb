"""The data an engine receives and returns.

These are plain dataclasses with no Flask, database or file-parsing imports, so an engine
can be developed and tested on its own. Every type has `to_dict()` / `from_dict()` for JSON.
See docs/matcher-integration.md for the full contract.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class JobInput:
    """The job description, as plain text. Links, citation markers and markdown marks are
    already removed; contact details are redacted."""
    text: str

    def to_dict(self) -> Dict[str, Any]:
        return {"text": self.text}


@dataclass(frozen=True)
class CandidateInput:
    """One REDACTED candidate. There is no name, email, phone, address or database id here.

    candidate_id: an opaque id, unique within this request ("cand-0001"). It is NOT the
                  database id; the website maps it back. Return it unchanged.
    headline:     job title line (may be empty).
    skills:       skill names found in the resume (may be empty).
    years_experience: estimated years of professional experience, or None if unknown.
    text:         the resume text with personal details removed.
    """
    candidate_id: str
    headline: str = ""
    skills: Tuple[str, ...] = ()
    years_experience: Optional[float] = None
    text: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["skills"] = list(self.skills)
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "CandidateInput":
        return cls(candidate_id=str(d["candidate_id"]), headline=str(d.get("headline", "")),
                   skills=tuple(d.get("skills") or ()), years_experience=d.get("years_experience"),
                   text=str(d.get("text", "")))


@dataclass(frozen=True)
class MatchRequest:
    """Everything an engine gets: the job, the candidates, and how many results are wanted."""
    job: JobInput
    candidates: Tuple[CandidateInput, ...]
    top_n: int = 5

    def to_dict(self) -> Dict[str, Any]:
        return {"job": self.job.to_dict(), "top_n": self.top_n,
                "candidates": [c.to_dict() for c in self.candidates]}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "MatchRequest":
        return cls(job=JobInput(str(d["job"]["text"])), top_n=int(d.get("top_n", 5)),
                   candidates=tuple(CandidateInput.from_dict(c) for c in d.get("candidates", [])))


@dataclass
class MatchReason:
    """One requirement, with what the engine found.

    requirement: short label, e.g. "Python" or "5+ years of experience".
    detail:      the evidence or what is missing, e.g. "listed in skills" or "not found".
    credit:      how fully it was met, 0.0 to 1.0 (1.0 = fully, between = partly), or None if
                 your engine doesn't grade requirements.
    importance:  "must", "nice" or None.
    """
    requirement: str
    detail: str = ""
    credit: Optional[float] = None
    importance: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "MatchReason":
        return cls(requirement=d["requirement"], detail=d.get("detail", ""), credit=d.get("credit"),
                   importance=d.get("importance"))


@dataclass
class CandidateResult:
    """The engine's verdict on one candidate.

    candidate_id: the id from the request.
    score:        match percentage, 0 to 100 (a float is fine; the page shows it rounded).
    reasons:      why the candidate matches (met or partly met requirements).
    missing:      qualifications the candidate lacks.
    method:       optional label for how this candidate was scored (shown as "Scored by ...").
    note:         optional one-line note shown on the candidate's card.
    """
    candidate_id: str
    score: float
    reasons: List[MatchReason] = field(default_factory=list)
    missing: List[MatchReason] = field(default_factory=list)
    method: str = ""
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"candidate_id": self.candidate_id, "score": self.score, "method": self.method, "note": self.note,
                "reasons": [r.to_dict() for r in self.reasons], "missing": [r.to_dict() for r in self.missing]}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "CandidateResult":
        return cls(candidate_id=d["candidate_id"], score=d["score"], method=d.get("method", ""), note=d.get("note", ""),
                   reasons=[MatchReason.from_dict(r) for r in d.get("reasons", [])],
                   missing=[MatchReason.from_dict(r) for r in d.get("missing", [])])


@dataclass
class Criterion:
    """Optional: one thing the engine scored on, listed on the results page."""
    label: str
    importance: Optional[str] = None      # "must", "nice" or None
    weight: Optional[float] = None


@dataclass
class EngineResponse:
    """What `match()` returns.

    results:  candidates the engine scored, BEST FIRST. Candidates left out are simply not
              shown. The website shows the top `request.top_n` with a score above 0.
    summary:  optional one-line description of how scoring worked ("Skills and years vs. job").
    notes:    optional warnings for the recruiter ("3 resumes had no skills listed").
    criteria: optional list of what was scored, shown under "What was scored".
    ranking:  "by_score" (default): results must be in non-increasing score order and the
              framework checks it. "as_given": your own order (e.g. tiers); the page says so.
    extras:   engine-specific data; ignored by the website unless it is the built-in engine.
    """
    results: List[CandidateResult] = field(default_factory=list)
    summary: str = ""
    notes: List[str] = field(default_factory=list)
    criteria: List[Criterion] = field(default_factory=list)
    ranking: str = "by_score"
    extras: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {"summary": self.summary, "notes": list(self.notes), "ranking": self.ranking,
                "criteria": [asdict(c) for c in self.criteria], "results": [r.to_dict() for r in self.results]}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "EngineResponse":
        return cls(results=[CandidateResult.from_dict(r) for r in d.get("results", [])], summary=d.get("summary", ""),
                   notes=list(d.get("notes", [])), ranking=d.get("ranking", "by_score"),
                   criteria=[Criterion(**c) for c in d.get("criteria", [])])
