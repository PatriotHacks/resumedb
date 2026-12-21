"""TEMPLATE engine: copy this file, rename the class, and replace `score_candidate()`.

The scoring below is a deliberately tiny PLACEHOLDER so the plumbing (inputs, outputs,
reasons, missing qualifications, errors) can be seen working end to end. It is NOT a real
matching algorithm and is not meant to be good. Replace it.

Try it:   RESUMEDB_MATCH_ENGINE=template flask --app app run
Check it: python -m app.matching_engine.check template
"""
from __future__ import annotations

import re
from typing import List, Tuple

from app.matching_engine import (CandidateInput, CandidateResult, Criterion, EngineResponse, MatchEngine,
                                 MatchEngineError, MatchReason, MatchRequest)

_WORD = re.compile(r"[a-z0-9+#.]+")
_YEARS = re.compile(r"(\d{1,2})\s*\+?\s*years?", re.I)


class TemplateMatchEngine(MatchEngine):
    engine_id = "template"                    # 1. a short, stable slug
    display_name = "Template engine (placeholder)"    # 2. shown to recruiters
    version = "0.1"                           # 3. shown to recruiters
    external = False                          # 4. True if match() sends data outside this process

    def match(self, request: MatchRequest) -> EngineResponse:
        if not request.job.text.strip():
            raise MatchEngineError("the job description is empty", "invalid_input")
        job_words = set(_WORD.findall(request.job.text.lower()))
        required_years = max((int(n) for n in _YEARS.findall(request.job.text)), default=None)

        results: List[CandidateResult] = []
        for candidate in request.candidates:
            score, reasons, missing = self.score_candidate(job_words, required_years, candidate)
            results.append(CandidateResult(candidate.candidate_id, score, reasons, missing, method=self.display_name))
        # Best first. Equal scores: sort by id so the order is stable.
        results.sort(key=lambda r: (-r.score, r.candidate_id))
        return EngineResponse(
            results=results,
            summary="Placeholder: counts candidate skills that appear in the job text.",
            notes=["This is the template engine: its scores are placeholders, not a real match."],
            criteria=[Criterion("Skills named in the job description", "must"),
                      Criterion("Minimum years of experience", "must")],
            ranking="by_score")

    # ---------------------------------------------------------------- replace everything below
    def score_candidate(self, job_words: set, required_years, candidate: CandidateInput
                        ) -> Tuple[float, List[MatchReason], List[MatchReason]]:
        """Return (score from 0 to 100, reasons it matches, missing qualifications)."""
        reasons, missing = [], []
        matched = [s for s in candidate.skills if s.lower() in job_words]
        for skill in matched:
            reasons.append(MatchReason(skill, "named in the job description and listed in skills", 1.0, "must"))
        if not matched:
            missing.append(MatchReason("Skills", "none of the candidate's skills appear in the job description", 0.0, "must"))
        score = min(100.0, 25.0 * len(matched))
        if required_years is not None:
            have = candidate.years_experience
            if have is None:
                missing.append(MatchReason(f"{required_years}+ years of experience", "years of experience unknown", 0.0, "must"))
            elif have < required_years:
                missing.append(MatchReason(f"{required_years}+ years of experience", f"{have:g} years", have / required_years, "must"))
                score *= 0.5
        return score, reasons, missing
