"""The object the results page renders."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from app.matching_engine import Criterion

from .requirements import JobRequirements, Requirement
from .scoring import CandidateMatch


@dataclass
class Withheld:
    """A resume kept away from the engine / AI, shown apart from the ranked results."""
    resume_id: str
    candidate_name: str
    headline: str
    reason: str                              # "instructions" | "personal"
    match: Optional[CandidateMatch] = None   # local built-in rules result, if the job could be scored

    @property
    def reason_text(self) -> str:
        return ("its text reads like instructions to an AI" if self.reason == "instructions"
                else "it may still contain personal details after redaction")


@dataclass
class ScoreTier:
    """Candidates scored by one method. Scores are only comparable within a tier."""
    key: str                         # "ai" | "rules" | "engine" | "local"
    title: str                       # heading on the page
    explanation: str                 # what the scores mean and why they're grouped
    matches: List[CandidateMatch] = field(default_factory=list)
    start: int = 1                   # rank of the first candidate in this tier


@dataclass
class MatchReport:
    requirements: Optional[JobRequirements] = None   # None for engines that don't provide one
    matches: List[CandidateMatch] = field(default_factory=list)
    mode: str = "rules"              # "ai" | "rules"
    notice: str = ""                 # informational
    warning: str = ""                # something went wrong / degraded
    scored_requirements: List[Requirement] = field(default_factory=list)
    candidates_considered: int = 0
    tied_beyond: int = 0             # candidates with the score of the last one shown who didn't fit the list
    left_out_scores: List[float] = field(default_factory=list)   # the built-in engine's, below its own cut
    # Which engine was used and, when it is "rules", why AI wasn't (shown on the results page).
    model: str = ""                  # AI model used (mode "ai")
    fallback_code: str = ""          # "" or one of ai.FALLBACK_TEXT's keys
    fallback_reason: str = ""        # e.g. "the Anthropic account has no credit left"
    fallback_hint: str = ""          # what to do about it
    flagged: int = 0                 # resumes not sent to the AI (instruction-like or personal text)
    # Provenance: how many candidates each engine actually scored.
    library_size: int = 0            # resumes in the library
    shortlist_size: int = 0          # resumes put forward for AI assessment (top by rules)
    ai_assessed: int = 0             # shortlisted candidates the AI fully assessed
    rules_only: int = 0              # shortlisted candidates scored by the rules (in an AI run)
    fallback_stage: str = ""         # "requirements" | "assessment": which AI step failed
    requirements_source: str = "rules"   # who read the job description: "ai" | "rules"
    no_requirements: bool = False    # nothing scoreable was found in the job text
    # Which matching engine produced this (see app/matching_engine and docs/matcher-integration.md).
    engine_id: str = "builtin"
    engine_label: str = "Built-in matcher"
    engine_version: str = ""
    engine_summary: str = ""         # one line from the engine: how it scored
    engine_notes: List[str] = field(default_factory=list)       # warnings from the engine
    engine_criteria: List[Criterion] = field(default_factory=list)   # what the engine says it scored
    engine_error: Optional[dict] = None   # {"engine": label, "code": ..., "message": ...} if the configured engine failed
    withheld: int = 0                # resumes kept away from the engine by the privacy / instruction checks
    ranking_note: str = ""           # set when the engine ordered results by its own rules
    tiers: List[ScoreTier] = field(default_factory=list)   # matches grouped by scoring method (see pipeline._tiers)
    separate: List[Withheld] = field(default_factory=list)   # withheld resumes not in `matches`
    job_redacted: bool = False       # contact details were removed from the job text before matching
    job_withheld: bool = False       # the job text failed the privacy check: no engine or AI saw it
