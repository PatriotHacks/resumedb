"""The built-in matching engine: the rules matcher with optional AI assessment.

This is the original algorithm, unchanged in behaviour, wrapped so it plugs into the same
engine interface as any replacement (app/matching_engine). It receives only redacted
candidate profiles with opaque ids; the framework (pipeline.py) does the redaction, the
privacy and instruction checks, id mapping and output validation for every engine.

Pipeline:
  1. Turn the job description into structured requirements: AI (when a key is set and
     external AI is switched on) else rules (requirements.py).
  2. Rule-score every candidate against the weighted requirements (scoring.py).
  3. If AI is on, re-assess the top SHORTLIST_SIZE candidates with the AI (ai.py); the
     AI rates each requirement and the % uses the same weights.
  4. Drop 0% candidates, order, keep the top N.
Any AI failure falls back to the rule-based result with a reason.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from app.matching_engine import (CandidateResult, EngineResponse, MatchEngine, MatchReason, MatchRequest)

from . import ai
from .ai import AIError
from .redact import CandidateProfile
from .report import MatchReport
from .requirements import Requirement, extract_requirements, skill_spec
from .scoring import CandidateMatch, combine, rank_key, score_candidate

SHORTLIST_SIZE = 15
AI_DEADLINE_SECONDS = 100   # total time allowed for all AI calls in one match
AI_ONLY = "(only the AI credits this; the rule check didn't find it)"


class BuiltinEngine(MatchEngine):
    engine_id = "builtin"
    display_name = "Built-in matcher"
    version = "4"                    # raise when the same resume and job can score differently: saved results record it

    def __init__(self, allow_ai: bool = True, ai_seconds: float = AI_DEADLINE_SECONDS, ai_off_code: str = ""):
        # allow_ai=False: rules only, nothing leaves the process (used for the fallback unless
        # RESUMEDB_MATCH_FALLBACK_AI is on, and when the job text failed the privacy check).
        # ai_seconds: time left for AI calls (the framework's shared deadline).
        self.allow_ai = allow_ai
        self.ai_seconds = max(0.0, min(float(AI_DEADLINE_SECONDS), float(ai_seconds)))
        self.ai_off_code = ai_off_code or "fallback_no_ai"

    @property
    def external(self) -> bool:
        """True only when this run may actually call Anthropic, so the label is honest."""
        return self.allow_ai and ai.is_enabled()

    def match(self, request: MatchRequest) -> EngineResponse:
        profiles = {c.candidate_id: CandidateProfile(resume_id=c.candidate_id, text=c.text, headline=c.headline,
                                                     skills=list(c.skills), years_experience=c.years_experience)
                    for c in request.candidates}
        ai.start_deadline(self.ai_seconds)
        try:
            report = run_builtin(request.job.text, profiles, request.top_n,
                                 ai_off_code=None if self.allow_ai else self.ai_off_code)
        finally:
            ai.clear_deadline()
        results = [to_result(m) for m in report.matches]
        return EngineResponse(results=results, ranking="as_given", extras={"report": report})


def to_result(m: CandidateMatch) -> CandidateResult:
    """Built-in match -> contract result."""
    def reason(r):
        return MatchReason(r.requirement, r.detail, r.credit, r.importance)
    return CandidateResult(candidate_id=m.resume_id, score=float(m.raw_score), reasons=[reason(r) for r in m.met],
                           missing=[reason(r) for r in m.missing], method=m.source, note=m.note)


def run_builtin(job_text: str, profiles: Dict[str, CandidateProfile], top_n: int,
                ai_off_code: Optional[str] = None) -> MatchReport:
    # `job_text` is already normalised and redacted by the caller; `profiles` are already redacted and
    # have passed the privacy checks (see pipeline.py). Nothing here touches identity data.
    # ai_off_code: set when the framework forbids external AI for this run (the reason code shown).
    use_ai = ai.is_enabled() and ai_off_code is None
    warning = ""
    fallback = None                       # the AIError (or "no key") that sent us to the rules
    if not use_ai:
        code = "ai_disabled" if not ai.switch_on() else ("no_key" if not ai.api_key() else ai_off_code)
        fallback = AIError("external AI is off", code)

    # 2. Requirements
    reqs = None
    if use_ai:
        try:
            reqs = ai.extract_requirements(job_text)
            if reqs.is_empty():
                raise AIError("the AI found no requirements")
        except AIError as exc:
            reqs, use_ai, fallback = None, False, exc
            warning = f"AI matching unavailable ({exc.reason}). Showing rule-based results instead."
    if reqs is None:
        reqs = extract_requirements(job_text)

    report = MatchReport(requirements=reqs, candidates_considered=len(profiles))

    # 3. Rule scores (free-text "other" requirements can't be judged by rules)
    rule_items = reqs.items(include_other=False)
    rule_matches = [score_candidate(p, rule_items) for p in profiles.values()] if rule_items else []
    rule_matches.sort(key=rank_key)
    matches, items = rule_matches, rule_items

    # 4. AI assessment of a shortlist
    report.library_size = len(profiles)
    report.requirements_source = reqs.source
    if use_ai:
        ai_items = reqs.items()
        shortlist = [m.resume_id for m in rule_matches][:SHORTLIST_SIZE] or sorted(profiles)[:SHORTLIST_SIZE]
        report.shortlist_size = len(shortlist)
        flagged = set()          # the framework has already withheld unsafe resumes
        sendable = list(shortlist)
        rule_by_id = {m.resume_id: m for m in rule_matches}
        try:
            if not sendable:
                raise AIError("no shortlisted resume could be sent", "privacy_check")
            ai_credits = ai.assess_candidates(ai_items, [profiles[rid] for rid in sendable])
            matches, assessed = [], 0
            for rid in shortlist:
                rm = rule_by_id.get(rid)
                if rid in ai_credits:
                    credits = _merge(ai_items, ai_credits[rid], rm)
                    m = combine(ai_items, _group_safety_net(ai_items, credits, rm), rid)
                    m.source = "ai"
                    assessed += 1
                elif rm is not None:
                    m = rm
                    m.source = "rules"
                    m.note = ("The AI did not return a complete assessment for this resume, so it was "
                              "scored by the rules only, not by AI.")
                else:
                    continue
                matches.append(m)
            items = ai_items
            report.mode, report.model, report.flagged = "ai", ai.model_name(), len(flagged)
            report.ai_assessed, report.rules_only = assessed, len(matches) - assessed
        except AIError as exc:
            fallback = exc
            report.fallback_stage = "assessment"
            warning = f"AI assessment unavailable ({exc.reason}). Scores below are rule-based."

    if report.mode != "ai" and fallback is not None:
        report.fallback_code = fallback.code
        report.fallback_reason, report.fallback_hint = fallback.reason, fallback.hint
        if not report.fallback_stage and fallback.code not in ("no_key", "ai_disabled", "fallback_no_ai"):
            report.fallback_stage = "requirements"

    report.scored_requirements = items
    if report.mode == "ai":
        report.notice = ai_notice(report)
    else:
        report.notice = "Rule-based matching." if use_ai or warning else (
            "Rule-based matching (set ANTHROPIC_API_KEY to enable AI-assisted matching).")
        if reqs.other or reqs.other_nice:
            report.notice += " Free-text requirements are listed but not scored without AI."
    report.no_requirements = not any(r.kind != "title" for r in items)
    report.warning = warning

    # 5. Filter and order. AI-assessed candidates rank before rules-only ones in an AI run:
    # their scores cover the same requirements (including AI-only free-text ones), the others' do not.
    def order(m):
        tier = 0 if (report.mode != "ai" or m.source == "ai") else 1
        return (tier,) + tuple(rank_key(m))
    ranked = sorted((m for m in matches if m.raw_score > 0), key=order)
    report.matches = ranked[:top_n]
    report.left_out_scores = [m.raw_score for m in ranked[top_n:]]
    return report


def ai_notice(report: MatchReport) -> str:
    """The sentence under 'Matched with AI' (recomputed by the framework after it adds withheld resumes)."""
    return (f"The AI assessed {report.ai_assessed} of the {report.shortlist_size} shortlisted candidates "
            f"(the top {report.shortlist_size} of {report.library_size} in the library, ranked by the rules first)"
            + (f"; {report.rules_only} were scored by the rules only." if report.rules_only else ".")
            + " Names and contact details were removed first, and only the job's requirements were scored.")


def _group_safety_net(items: List[Requirement], credits: Dict[str, Tuple[float, str]],
                      rule_match) -> Dict[str, Tuple[float, str]]:
    """For either-of and "at least N of" skill requirements, never give less than the
    rules found: skills named in the resume are hard evidence, so an AI slip
    (counting one of two, or ignoring an option) can't lower the credit."""
    if rule_match is None:
        return credits
    rule = {r.requirement: (r.credit, r.detail) for r in rule_match.met + rule_match.missing}
    out = dict(credits)
    for r in items:
        if r.kind != "skill" or r.label not in rule:
            continue
        needed, options = skill_spec(r.value)
        if needed > 1 or len(options) > 1:
            if rule[r.label][0] > out.get(r.id, (0.0, ""))[0]:
                out[r.id] = rule[r.label]
    return out


def _merge(items: List[Requirement], ai_credits: Dict[str, Tuple[float, str]],
           rule_match) -> Dict[str, Tuple[float, str]]:
    """AI credits, falling back to the rule credit for any requirement the AI skipped. The reader is told where the AI credits
    a skill or certificate that the rules didn't find: right for a paraphrase, and the trace of a resume that talked it round."""
    rule = {}
    if rule_match:
        for reason in rule_match.met + rule_match.missing:
            rule[reason.requirement] = (reason.credit, reason.detail)
    out = {}
    for r in items:
        if r.id in ai_credits:
            credit, evidence = ai_credits[r.id]
            if r.kind in ("skill", "certification") and credit >= 0.5 and rule.get(r.label, (1,))[0] == 0:
                evidence = f"{evidence} {AI_ONLY}".strip()
            out[r.id] = (credit, evidence)
        elif r.label in rule:
            out[r.id] = rule[r.label]
    return out
