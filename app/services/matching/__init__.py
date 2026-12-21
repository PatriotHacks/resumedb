"""Job matching: rank library resumes against a job description.

The single entry point is `match_job()`. Pipeline:

  1. Redact every resume (redact.py) -> CandidateProfile with no identity.
  2. Turn the job description into structured requirements: AI (the main
     way) if ANTHROPIC_API_KEY is set, else rules (requirements.py).
  3. Rule-score every candidate against the weighted requirements (scoring.py).
  4. If AI is on, re-assess the top SHORTLIST_SIZE candidates with the AI
     (ai.py). The AI rates each requirement; the % uses the same weights.
  5. Drop 0% candidates, sort deterministically, return the top N.

Any AI failure falls back to the rule-based result with a warning.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Tuple

from app.data.models import Resume

from . import ai
from .ai import AIError
from .redact import build_profile, identity_values, privacy_findings
from .requirements import (JobRequirements, Requirement, extract_requirements, prepare_job_text,
                           skill_spec)
from .safety import looks_like_instructions
from .scoring import CandidateMatch, combine, rank_key, score_candidate

__all__ = ["MatchReport", "CandidateMatch", "JobRequirements", "match_job"]

SHORTLIST_SIZE = 15
AI_DEADLINE_SECONDS = 100   # total time allowed for all AI calls in one match


@dataclass
class MatchReport:
    requirements: JobRequirements
    matches: List[CandidateMatch] = field(default_factory=list)
    mode: str = "rules"              # "ai" | "rules"
    notice: str = ""                 # informational
    warning: str = ""                # something went wrong / degraded
    scored_requirements: List[Requirement] = field(default_factory=list)
    candidates_considered: int = 0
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


def match_job(job_text: str, resumes: List[Resume], top_n: int = 5) -> MatchReport:
    """Rank `resumes` against `job_text`. Raises ValueError if job_text is empty."""
    ai.start_deadline(AI_DEADLINE_SECONDS)
    try:
        return _match_job(job_text, resumes, top_n)
    finally:
        ai.clear_deadline()


def _match_job(job_text: str, resumes: List[Resume], top_n: int) -> MatchReport:
    # Citation markers ("[1] (https://...)"), links and markdown marks carry no
    # requirements; drop them before either matcher (rules or AI) reads the text.
    job_text = prepare_job_text(job_text or "").strip()
    if not job_text:
        raise ValueError("Please paste a job description or upload a file.")

    profiles = {r.id: build_profile(r) for r in resumes}
    use_ai = ai.is_enabled()
    warning = ""
    fallback = None                       # the AIError (or "no key") that sent us to the rules
    if not use_ai:
        fallback = AIError("external AI is off", "ai_disabled" if not ai.switch_on() else "no_key")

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

    report = MatchReport(requirements=reqs, candidates_considered=len(resumes))

    # 3. Rule scores (free-text "other" requirements can't be judged by rules)
    rule_items = reqs.items(include_other=False)
    rule_matches = [score_candidate(p, rule_items) for p in profiles.values()] if rule_items else []
    rule_matches.sort(key=rank_key)
    matches, items = rule_matches, rule_items

    # 4. AI assessment of a shortlist
    report.library_size = len(resumes)
    report.requirements_source = reqs.source
    if use_ai:
        ai_items = reqs.items()
        shortlist = [m.resume_id for m in rule_matches][:SHORTLIST_SIZE] or sorted(profiles)[:SHORTLIST_SIZE]
        report.shortlist_size = len(shortlist)
        # Resumes containing text that reads like instructions to an AI never reach
        # it, and neither does text that still looks personal after redaction (the
        # privacy gate): they are scored by the rules only, and say so.
        def _text(rid):
            p = profiles[rid]
            return f"{p.headline}\n{p.text}\n{' '.join(p.skills)}"
        by_resume = {r.id: r for r in resumes}
        flagged = {rid for rid in shortlist if looks_like_instructions(_text(rid))}
        flagged |= {rid for rid in shortlist if privacy_findings(_text(rid), identity_values(by_resume[rid]))}
        sendable = [rid for rid in shortlist if rid not in flagged]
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
                    m.note = ("This resume was not sent to the AI (it contains text that looks like "
                              "instructions, or personal details the privacy check could not remove). "
                              "It was scored by the rules only, not by AI." if rid in flagged else
                              "The AI did not return a complete assessment for this resume, so it was "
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
        if not report.fallback_stage and fallback.code not in ("no_key", "ai_disabled"):
            report.fallback_stage = "requirements"

    report.scored_requirements = items
    if report.mode == "ai":
        report.notice = (f"The AI assessed {report.ai_assessed} of the {report.shortlist_size} shortlisted candidates "
                         f"(the top {report.shortlist_size} of {report.library_size} in the library, ranked by the rules first)"
                         + (f"; {report.rules_only} were scored by the rules only." if report.rules_only else ".")
                         + " Names and contact details were removed first, and only the job's requirements were scored.")
    else:
        report.notice = "Rule-based matching." if use_ai or warning else (
            "Rule-based matching (set ANTHROPIC_API_KEY to enable AI-assisted matching).")
        if reqs.other or reqs.other_nice:
            report.notice += " Free-text requirements are listed but not scored without AI."
    report.no_requirements = not any(r.kind != "title" for r in items)
    report.warning = warning

    # 5. Filter, rank, trim; add display-only details AFTER scoring.
    by_id = {r.id: r for r in resumes}
    # In an AI run, AI-assessed candidates rank before rules-only ones: their scores cover
    # the same requirements (including AI-only free-text ones), the others' do not.
    def order(m):
        tier = 0 if (report.mode != "ai" or m.source == "ai") else 1
        return (tier,) + tuple(rank_key(m))
    kept = sorted((m for m in matches if m.score > 0), key=order)[:top_n]
    for i, m in enumerate(kept, start=1):
        r = by_id[m.resume_id]
        m.rank, m.candidate_name, m.headline = i, r.candidate_name, r.headline
    report.matches = kept
    return report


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
    """AI credits, falling back to the rule credit for any requirement the AI skipped."""
    rule = {}
    if rule_match:
        for reason in rule_match.met + rule_match.missing:
            rule[reason.requirement] = (reason.credit, reason.detail)
    out = {}
    for r in items:
        if r.id in ai_credits:
            out[r.id] = ai_credits[r.id]
        elif r.label in rule:
            out[r.id] = rule[r.label]
    return out
