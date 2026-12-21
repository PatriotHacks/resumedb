"""The framework around every matching engine.

`match_job()` is what the website calls. It does everything that must be identical for
ALL engines, built-in or replacement, so an engine only has to score:

  1. normalise the job text (links, citation markers, markdown);
  2. redact every resume (redact.py) so engines never see a name, contact detail,
     address or database id, and give each candidate an opaque id ("cand-0001");
  3. privacy gate: a resume that still looks personal after redaction, or that reads
     like instructions to an AI, is kept away from the engine and scored by the
     built-in rules locally instead (labelled, ranked after the engine's candidates);
  4. refuse "external" engines when external AI is switched off;
  5. call the engine (with a time limit), then VALIDATE what it returns: ids, scores
     0 to 100, reasons, ordering (app/matching_engine/validation.py);
  6. if the configured engine fails, fall back to the built-in matcher (default) or raise,
     and say so on the results page;
  7. map ids back to resumes and build the MatchReport the page renders.

The routes, templates and database never import an engine. Which engine runs is
configuration only (see app/matching_engine/registry.py).
"""
from __future__ import annotations

import concurrent.futures
import os
from typing import Dict, List, Optional

from flask import current_app, has_app_context

from app.data.models import Resume
from app.matching_engine import (CandidateInput, EngineResponse, JobInput, MatchEngine,
                                 MatchEngineError, MatchRequest, load_engine, validate_response)
from app.matching_engine.errors import ERROR_TEXT

from . import ai
from .builtin_engine import BuiltinEngine, ai_notice
from .redact import CandidateProfile, build_profile, identity_values, privacy_findings
from .report import MatchReport
from .requirements import extract_requirements, prepare_job_text
from .safety import looks_like_instructions
from .scoring import CandidateMatch, Reason, rank_key, score_candidate

DEFAULT_TIMEOUT_SECONDS = 150.0


class EngineFailure(MatchEngineError):
    """The configured engine failed and fallback is switched off (MATCH_ENGINE_FALLBACK=none)."""


def _setting(name: str, env: str, default: str):
    if has_app_context() and current_app.config.get(name) not in (None, ""):
        return current_app.config[name]
    return os.environ.get(env, default)


def configured_engine() -> MatchEngine:
    """The engine named by app.config['MATCH_ENGINE'] or RESUMEDB_MATCH_ENGINE (default 'builtin')."""
    return load_engine(_setting("MATCH_ENGINE", "RESUMEDB_MATCH_ENGINE", "builtin"))


def _fallback_enabled() -> bool:
    return str(_setting("MATCH_ENGINE_FALLBACK", "RESUMEDB_MATCH_ENGINE_FALLBACK", "builtin")).strip().lower() \
        not in ("none", "off", "no", "false", "0")


def _timeout() -> float:
    try:
        return float(_setting("MATCH_ENGINE_TIMEOUT_SECONDS", "RESUMEDB_MATCH_ENGINE_TIMEOUT", str(DEFAULT_TIMEOUT_SECONDS)))
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_SECONDS


def match_job(job_text: str, resumes: List[Resume], top_n: int = 5, engine: Optional[MatchEngine] = None) -> MatchReport:
    """Rank `resumes` against `job_text` with the configured engine. Raises ValueError for an empty job text,
    EngineFailure if the engine fails and fallback is off."""
    job_text = prepare_job_text(job_text or "").strip()
    if not job_text:
        raise ValueError("Please paste a job description or upload a file.")
    try:
        engine = load_engine(engine) if engine is not None else configured_engine()
        engine_error = None
    except MatchEngineError as exc:                       # misconfigured: treat like any engine failure
        engine, engine_error = None, exc
    return _run(job_text, resumes, top_n, engine, engine_error)


# --------------------------------------------------------------------------- internals

def _call(engine: MatchEngine, request: MatchRequest) -> EngineResponse:
    """Run engine.match() with a time limit. A late engine is abandoned (its thread can't be killed)."""
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="match-engine")
    future = pool.submit(engine.match, request)
    try:
        return future.result(timeout=_timeout())
    except concurrent.futures.TimeoutError:
        raise MatchEngineError("the matching engine took too long to answer", "timeout") from None
    finally:
        pool.shutdown(wait=False)


def _run_engine(engine: MatchEngine, request: MatchRequest) -> EngineResponse:
    """Call and validate. Any failure becomes a MatchEngineError with a safe message."""
    if engine.external and not ai.switch_on():
        raise MatchEngineError(ERROR_TEXT["ai_disabled"], "ai_disabled")
    try:
        response = _call(engine, request)
    except MatchEngineError:
        raise
    except Exception:                                      # a crash: never show its text (may hold candidate data)
        raise MatchEngineError("the matching engine crashed", "engine_failed") from None
    return validate_response(request, response)


def _gate(resumes: List[Resume], profiles: Dict[str, CandidateProfile]) -> Dict[str, str]:
    """resume id -> why it must not be handed to an engine (privacy gate + instruction check)."""
    withheld = {}
    for r in resumes:
        p = profiles[r.id]
        text = f"{p.headline}\n{p.text}\n{' '.join(p.skills)}"
        if looks_like_instructions(text):
            withheld[r.id] = "instructions"
        elif privacy_findings(text, identity_values(r)):
            withheld[r.id] = "personal"
    return withheld


WITHHELD_NOTE_BUILTIN = ("This resume was not sent to the AI (it contains text that looks like instructions, "
                        "or personal details the privacy check could not remove). It was scored by the rules "
                        "only, not by AI.")
WITHHELD_NOTE = ("This resume was not sent to the matching engine (it contains text that looks like instructions, "
                 "or personal details the privacy check could not remove). It was scored by the built-in rules "
                 "only, on this computer.")


def _run(job_text, resumes, top_n, engine, engine_error) -> MatchReport:
    profiles = {r.id: build_profile(r) for r in resumes}
    withheld = _gate(resumes, profiles)
    ordered = [r for r in sorted(resumes, key=lambda r: r.id) if r.id not in withheld]
    ids = {f"cand-{i:04d}": r.id for i, r in enumerate(ordered, start=1)}       # opaque id -> resume id
    request = MatchRequest(
        job=JobInput(job_text), top_n=top_n,
        candidates=tuple(CandidateInput(cid, profiles[rid].headline, tuple(profiles[rid].skills),
                                        profiles[rid].years_experience, profiles[rid].text)
                         for cid, rid in ids.items()))

    used, response, failure = engine, None, engine_error
    if used is not None and failure is None and request.candidates:
        try:
            response = _run_engine(used, request)
        except MatchEngineError as exc:
            failure = exc
    if failure is not None:
        if used is not None and used.engine_id == "builtin":
            raise EngineFailure(failure.message, failure.code)               # the built-in engine must not fail
        if not _fallback_enabled():
            raise EngineFailure(failure.message, failure.code)
        label = used.display_name if used is not None else "the configured matching engine"
        used, response = BuiltinEngine(), None
        if request.candidates:
            try:
                response = _run_engine(used, request)
            except MatchEngineError as exc:
                raise EngineFailure(exc.message, exc.code) from None
        failure = (label, failure)
    if used is None:                                                            # unreachable, kept for clarity
        raise EngineFailure("no matching engine", "not_configured")
    return _report(job_text, resumes, top_n, profiles, withheld, ids, used, response, failure)


def _to_match(result, resume_id: str, source: str, label: str) -> CandidateMatch:
    def reason(r, default_credit):
        return Reason(r.requirement, r.detail, default_credit if r.credit is None else r.credit, r.importance or "must")
    met = [reason(r, 1.0) for r in result.reasons]
    missing = [reason(r, 0.0) for r in result.missing]
    must_met = sum(1 for r in met if r.importance == "must" and r.credit >= 0.999)
    m = CandidateMatch(resume_id=resume_id, score=int(round(result.score)), raw_score=result.score, met=met,
                       missing=missing, must_met=must_met, note=result.note, source=source)
    m.source_label = label
    return m


def _report(job_text, resumes, top_n, profiles, withheld, ids, engine, response, failure) -> MatchReport:
    builtin = engine.engine_id == "builtin"
    base = response.extras.get("report") if (builtin and response is not None) else None
    if not isinstance(base, MatchReport):
        base = MatchReport(requirements=extract_requirements(job_text) if builtin else None)
    report = base
    report.candidates_considered = report.library_size = len(resumes)
    report.engine_id, report.engine_version, report.engine_label = engine.engine_id, engine.version, engine.display_name
    if response is not None:
        report.engine_summary, report.engine_notes = response.summary, list(response.notes)
        report.engine_criteria = list(response.criteria)
        if response.ranking == "as_given" and not builtin:
            report.ranking_note = "Candidates are listed in the engine's own order, which may not follow the scores exactly."
    if failure is not None:
        label, exc = failure
        report.engine_error = {"engine": label, "code": exc.code, "message": exc.message}

    engine_matches = []
    for r in (response.results if response is not None else []):
        resume_id = ids[r.candidate_id]
        if builtin:
            source = r.method if r.method in ("ai", "rules") else "rules"
            label = "Scored by AI" if source == "ai" else "Scored by rules"
        else:
            source, label = "engine", "Scored by " + (r.method or engine.display_name)
        engine_matches.append(_to_match(r, resume_id, source, label))

    # Resumes kept away from the engine are scored locally by the built-in rules and rank after it.
    local_rules = []
    if withheld:
        rules_requirements = report.requirements if (builtin and report.mode == "rules" and report.requirements) \
            else extract_requirements(job_text)
        items = rules_requirements.items(include_other=False)
        for rid in withheld:
            m = score_candidate(profiles[rid], items) if items else None
            if m is not None:
                m.note = WITHHELD_NOTE_BUILTIN if builtin else WITHHELD_NOTE
                m.source, m.source_label = "rules", "Scored by built-in rules" if not builtin else "Scored by rules"
                local_rules.append(m)
        report.withheld = report.flagged = len(withheld)
        if not ids:                                       # nobody could be handed to the engine at all
            report.engine_notes.append("No resume could be sent to the matching engine, so the job description "
                                       "was not sent either. Everything was scored by the built-in rules.")
            if builtin:
                report.fallback_code, report.fallback_stage = "privacy_check", "assessment"
                report.fallback_reason, report.fallback_hint = ai.FALLBACK_TEXT["privacy_check"]

    rules_mode = builtin and report.mode == "rules"
    if rules_mode:                      # same rules, same scale: rank everyone together
        merged = sorted(engine_matches + local_rules, key=rank_key)
    else:
        merged = engine_matches + sorted(local_rules, key=rank_key)
    kept = [m for m in merged if m.score > 0][:top_n]

    by_id = {r.id: r for r in resumes}
    for i, m in enumerate(kept, start=1):
        r = by_id[m.resume_id]
        m.rank, m.candidate_name, m.headline = i, r.candidate_name, r.headline
    report.matches = kept

    if builtin and report.mode == "ai":                  # counts now include the locally scored resumes
        report.rules_only += len(local_rules)
        report.shortlist_size += len(local_rules)
        report.notice = ai_notice(report)
    if not builtin and report.requirements is None:
        report.notice = ""
    return report
