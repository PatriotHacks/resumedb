"""The framework around every matching engine.

`match_job()` is what the website calls. It does everything that must be identical for
ALL engines (built-in, replacement, and the fallback), so an engine only has to score:

  1. normalise the job text (links, citation markers, markdown) and REDACT contact details
     from it (emails, phones, addresses...). If anything personal is still detected after
     redaction, the job text is sent to no engine and no AI: every resume is scored by the
     built-in rules on this computer, and the page says so;
  2. redact every resume (redact.py) so engines never see a name, contact detail,
     address or database id, and give each candidate an opaque id ("cand-0001");
  3. privacy gate: a resume that still looks personal after redaction, or that reads
     like instructions to an AI, is kept away from the engine and scored by the
     built-in rules locally instead (labelled, ranked in its own group);
  4. refuse "external" engines unless external AI is switched on (fail-closed: off by default);
  5. call the engine in a bounded worker (at most MATCH_ENGINE_MAX_CONCURRENT at once, timed-out
     ones included) within ONE deadline shared by the engine and any fallback, then VALIDATE what it
     returns: ids, scores 0 to 100, reasons, ordering (app/matching_engine/validation.py);
  6. if the configured engine fails in any way (bad config, crash, timeout, invalid output), fall back
     to the built-in matcher, rules only unless RESUMEDB_MATCH_FALLBACK_AI=true (default), or raise
     EngineFailure (MATCH_ENGINE_FALLBACK=none), and say so on the results page;
  7. map ids back to resumes, group results by scoring method (scores from different methods are
     not on the same scale) and build the MatchReport the page renders.

The routes, templates and database never import an engine. Which engine runs is
configuration only (see app/matching_engine/registry.py).

Thread-based limits: Python can't kill a thread. A replacement engine that overruns its time is
abandoned (the page answers on time), but its thread runs on until match() returns. Such threads
keep their slot, so at most MATCH_ENGINE_MAX_CONCURRENT engine calls can ever be running; beyond
that new searches are answered by the fallback straight away. Run untrusted or heavy engines in a
separate process or service if hard cancellation is needed (docs/matcher-integration.md).
"""
from __future__ import annotations

import copy
import hashlib
import logging
import math
import os
import threading
import time
import traceback
from dataclasses import replace
from typing import Dict, List, NamedTuple, Optional

from flask import current_app, has_app_context

from app import safelog
from app.data.models import Resume
from app.matching_engine import validation
from app.matching_engine import (CandidateInput, EngineResponse, JobInput, MatchEngine,
                                 MatchEngineError, MatchRequest, load_engine, validate_response)
from app.matching_engine.errors import ENGINE_FAILURES, ERROR_TEXT, EngineOutputError, without_engine_text
from app.matching_engine.registry import EngineInfo, engine_info, is_reserved_label
from app.matching_engine.validation import MAX_JOB_CHARS, validate_request

from . import ai
from .builtin_engine import BuiltinEngine, ai_notice
from .redact import (MAX_MATCH_CHARS, REDACTED, CandidateProfile, build_profile, compact_redacted, identity_values, matched_part,
                     own_skills, privacy_findings, redact_text, strip_markers)
from .report import MatchReport, ScoreTier, Withheld
from .requirements import extract_requirements, prepare_job_text
from .safety import looks_like_instructions
from .scoring import CandidateMatch, Reason, rank_key, score_candidate, whole_score
from .sensitive import is_known_skill

BUILTIN_INFO = EngineInfo("builtin", BuiltinEngine.display_name, BuiltinEngine.version, False)
DEFAULT_TIMEOUT_SECONDS = 150.0
DEFAULT_MAX_CONCURRENT = 4
MAX_TIMEOUT_SECONDS = 600.0


class EngineFailure(MatchEngineError):
    """The configured engine failed and fallback is switched off (MATCH_ENGINE_FALLBACK=none),
    or the time ran out before any engine could start."""


class JobTooLong(ValueError):
    """The job description is longer than MAX_JOB_CHARS."""


def _setting(name: str, env: str, default: str):
    if has_app_context() and current_app.config.get(name) not in (None, ""):
        return current_app.config[name]
    return os.environ.get(env, default)


def configured_engine() -> MatchEngine:
    """The engine named by app.config['MATCH_ENGINE'] or RESUMEDB_MATCH_ENGINE (default 'builtin').
    Not yet validated: match_job() reads its attributes once with engine_info()."""
    return load_engine(_setting("MATCH_ENGINE", "RESUMEDB_MATCH_ENGINE", "builtin"), check=False)


def _fallback_enabled() -> bool:
    return str(_setting("MATCH_ENGINE_FALLBACK", "RESUMEDB_MATCH_ENGINE_FALLBACK", "builtin")).strip().lower() \
        not in ("none", "off", "no", "false", "0")


def _timeout() -> float:
    """Total seconds for one search: the engine AND any fallback share this one deadline."""
    try:
        value = float(_setting("MATCH_ENGINE_TIMEOUT_SECONDS", "RESUMEDB_MATCH_ENGINE_TIMEOUT",
                               str(DEFAULT_TIMEOUT_SECONDS)))
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_SECONDS
    if not math.isfinite(value) or value <= 0:
        return DEFAULT_TIMEOUT_SECONDS
    return min(value, MAX_TIMEOUT_SECONDS)


def _max_concurrent() -> int:
    try:
        value = int(_setting("MATCH_ENGINE_MAX_CONCURRENT", "RESUMEDB_MATCH_ENGINE_MAX_CONCURRENT",
                             str(DEFAULT_MAX_CONCURRENT)))
    except (TypeError, ValueError):
        return DEFAULT_MAX_CONCURRENT
    return max(1, min(value, 64))


def match_job(job_text: str, resumes: List[Resume], top_n: int = 5, engine: Optional[MatchEngine] = None) -> MatchReport:
    """Rank `resumes` against `job_text` with the configured engine. Raises ValueError for an empty job text
    (JobTooLong if it is over MAX_JOB_CHARS), EngineFailure if the engine fails and fallback is off, or if
    the time is up before the resumes are prepared.
    Nothing else: any other problem with an engine becomes a fallback or an EngineFailure."""
    if len(job_text or "") > MAX_JOB_CHARS:
        raise JobTooLong(f"The job description is too long (max {MAX_JOB_CHARS:,} characters).")
    job_text = prepare_job_text(job_text or "").strip()
    if not job_text:
        raise ValueError("Please paste a job description or upload a file.")
    deadline = time.monotonic() + _timeout()
    info = None
    try:
        engine = load_engine(engine, check=False) if engine is not None else configured_engine()
        info = engine_info(engine)
        engine_error = None
    except MatchEngineError as exc:                       # misconfigured: treat like any engine failure
        engine, engine_error = None, exc
    except ENGINE_FAILURES:                                # such as an engine object that can't even be compared with a setting
        engine, engine_error = None, MatchEngineError(ERROR_TEXT["not_configured"], "not_configured")
    if engine_error is not None:
        _log_failure("unconfigured", None, engine_error, None, 0)
    report = _run(job_text, resumes, top_n, engine, info, engine_error, deadline)
    long = {r.id for r in resumes if len(r.text or "") > MAX_MATCH_CHARS}
    for m in report.matches + [w.match for w in report.separate if w.match is not None]:
        if m.resume_id in long:
            m.note = f"{m.note} {LONG_RESUME_NOTE}".strip()
    return report


def _log_failure(engine_id, version, exc, seconds, candidates) -> None:
    safelog.event("engine_failure", engine=engine_id, version=version, code=exc.code, error=safelog.error_type(exc),
                  duration_ms=None if seconds is None else int(seconds * 1000), candidates=candidates)


# --------------------------------------------------------------------------- engine calls

_slots_lock = threading.Lock()
_running = 0          # engine threads alive right now, INCLUDING abandoned (timed-out) ones


def running_engine_calls() -> int:
    """How many replacement-engine calls are still running (for tests and diagnostics)."""
    with _slots_lock:
        return _running


def _call(function, seconds: float, engine_id: str = "?"):
    """Run function() in a daemon thread, waiting at most `seconds`.

    The thread holds one of MATCH_ENGINE_MAX_CONCURRENT slots until the function really returns, so
    abandoned (timed-out) calls can't pile up: once the slots are full, new calls are refused
    ("busy") at once instead of starting more background work."""
    global _running
    if seconds <= 0:
        raise MatchEngineError(ERROR_TEXT["timeout"], "timeout")
    with _slots_lock:
        if _running >= _max_concurrent():
            raise MatchEngineError(ERROR_TEXT["busy"], "busy")
        _running += 1
    box: dict = {}
    done = threading.Event()
    abandoned = threading.Event()
    started = time.monotonic()

    def work():
        global _running
        try:
            box["value"] = function()
        except BaseException as exc:                       # reported to the caller, never re-raised here
            box["error"] = exc
        finally:
            with _slots_lock:
                _running -= 1
            done.set()
            if abandoned.is_set():
                safelog.event("engine_late_return", engine=engine_id, duration_ms=int((time.monotonic() - started) * 1000),
                              error=safelog.error_type(box.get("error")))

    try:
        threading.Thread(target=work, name="match-engine", daemon=True).start()
    except Exception:                                      # could not start a thread at all
        with _slots_lock:
            _running -= 1
        raise MatchEngineError(ERROR_TEXT["unavailable"], "unavailable") from None
    if not done.wait(seconds):
        abandoned.set()
        raise MatchEngineError(ERROR_TEXT["timeout"], "timeout")
    if "error" in box:
        raise box["error"]
    return box["value"]


def _run_engine(engine: MatchEngine, info: EngineInfo, request: MatchRequest, deadline: float) -> EngineResponse:
    """Call and validate a REPLACEMENT engine. Any failure becomes a MatchEngineError with a safe message."""
    if info.external is not False and not ai.switch_on():  # fail-closed: anything but a plain False counts
        raise MatchEngineError(ERROR_TEXT["ai_disabled"], "ai_disabled")
    try:
        validate_request(request)
    except MatchEngineError:
        raise MatchEngineError(ERROR_TEXT["invalid_input"], "invalid_input") from None
    # The engine works on its own copy. Frozen dataclasses can still be changed on purpose
    # (object.__setattr__), and the original is needed intact for validation and the fallback.
    own_copy = copy.deepcopy(request)

    def match_and_read():                                  # reading the answer runs the engine's code too, so in time
        return _read_response(request, engine.match(own_copy))
    try:
        answer = _call(match_and_read, deadline - time.monotonic(), info.engine_id)
    except BaseException as exc:                           # never show its text (may hold candidate data)
        raise without_engine_text(exc) from None
    if isinstance(answer, MatchEngineError):
        raise answer from None
    return answer


def _read_response(request: MatchRequest, response):
    """The validated response, or the error to report. Returned, not raised: its text is ours, an engine's is not."""
    try:
        return validate_response(request, response)
    except EngineOutputError as exc:
        *_, (frame, _line) = traceback.walk_tb(exc.__traceback__)
        # Otherwise raised by the engine's own object while it was read.
        return exc if frame.f_globals is vars(validation) else without_engine_text(exc)
    except ENGINE_FAILURES:                                # a malformed object validation couldn't even read
        return EngineOutputError("the engine returned an object the website could not read")


def _run_builtin(engine: BuiltinEngine, request: MatchRequest) -> EngineResponse:
    """The built-in engine is trusted code bounded by its own AI deadline: run in this thread."""
    try:
        return validate_response(request, engine.match(request))
    except MatchEngineError as exc:
        _log_failure("builtin", engine.version, exc, None, len(request.candidates))
        raise EngineFailure(exc.message, exc.code) from None
    except Exception as exc:
        safelog.event("builtin_failure", level=logging.ERROR, error=type(exc).__name__, at=safelog.error_at(exc))
        raise EngineFailure(ERROR_TEXT["engine_failed"], "engine_failed") from None


class _Prepared(NamedTuple):
    """A resume that is ready for an engine. Its fields as uploaded are not kept, only a fingerprint of them."""
    made_from: bytes
    profile: CandidateProfile
    withheld: Optional[str]


# Redacting a resume costs far more than scoring it and gives the same result until the resume changes, so it is kept: redacted
# text only, in this process's memory, for resumes that exist. shortcut: the first resumes up to this many characters are
# kept (some 5,000 ordinary ones), so a larger library prepares the rest again for every search.
KEEP_PREPARED_CHARS = 20_000_000
_prepared: Dict[str, _Prepared] = {}
_prepared_chars = 0
_prepared_lock = threading.Lock()


def _keep_prepared(resume_id: str, made: Optional[_Prepared]) -> None:
    """Keep `made` for this resume if there is room, in place of what was kept before. None only drops that."""
    global _prepared_chars
    with _prepared_lock:
        old = _prepared.pop(resume_id, None)
        _prepared_chars -= len(old.profile.text) if old else 0
        if made and _prepared_chars + len(made.profile.text) <= KEEP_PREPARED_CHARS:
            _prepared[resume_id] = made
            _prepared_chars += len(made.profile.text)


def forget_prepared(resume_id: Optional[str] = None) -> None:
    """Drop what is kept of a deleted resume, or of all. (Another server process drops it at its next search.)"""
    for rid in [resume_id] if resume_id else list(_prepared):
        _keep_prepared(rid, None)


def _prepare_one(r: Resume) -> _Prepared:
    fields = (r.candidate_name, r.email, r.phone, r.location, r.headline, r.skills, r.years_experience, r.text)
    made_from = hashlib.sha256(repr(fields).encode("utf-8", "backslashreplace")).digest()
    kept = _prepared.get(r.id)
    if kept is not None and kept.made_from == made_from:
        return kept
    part = replace(r, text=matched_part(r.text))
    p = build_profile(part)
    if len(r.text or "") > MAX_MATCH_CHARS:
        p.skills = own_skills(r)                              # a skill can be named after the part that is matched
    # A line each: "R", "Scala" is not "R. Scala". Words of the skill lists tell nothing about a person.
    text = "\n".join([p.headline, p.text, *(s for s in p.skills if not is_known_skill(s))])
    why = "instructions" if looks_like_instructions(text) else "personal" if privacy_findings(text, identity_values(part)) else None
    made = _Prepared(made_from, p, why)
    _keep_prepared(r.id, made)
    return made


def _prepare(resumes: List[Resume], deadline: float):
    """(redacted profiles by resume id, resume id -> why it must not be handed to an engine: privacy gate and
    instruction check). Raises EngineFailure once the search's time is up: a long resume takes up to a second the first
    time. What was prepared by then is kept, so a second try gets further."""
    profiles: Dict[str, CandidateProfile] = {}
    withheld = {}

    def check_time():
        if time.monotonic() > deadline:
            safelog.event("match_preparation_timeout", prepared=len(profiles), candidates=len(resumes))
            raise EngineFailure("preparing the resumes took too long", "timeout")

    for deleted in set(_prepared) - {r.id for r in resumes}:
        forget_prepared(deleted)
    for r in resumes:
        check_time()
        made = _prepare_one(r)
        profiles[r.id] = made.profile
        if made.withheld:
            withheld[r.id] = made.withheld
    check_time()                                      # the last one can be the slow one
    return profiles, withheld


def sanitise_job_text(job_text: str):
    """(redacted job text, what is still detected as personal after redaction). Shared by every engine."""
    return _sanitise_job(job_text)[:2]


def _sanitise_job(job_text: str):
    """The same, and whether anything was redacted."""
    redacted = redact_text(job_text, job=True)
    clean = compact_redacted(strip_markers(redacted))
    return clean, privacy_findings(clean, job=True), redacted.count(REDACTED) > job_text.count(REDACTED)


LONG_RESUME_NOTE = (f"The text of this resume is very long, so only about its first {MAX_MATCH_CHARS:,} characters were matched. "
                    "The skills and years of experience on its profile were read from the whole resume.")
WITHHELD_NOTE_BUILTIN = ("This resume was not sent to the AI (it contains text that looks like instructions, "
                        "or personal details the privacy check could not remove). It was scored by the rules "
                        "only, not by AI.")
WITHHELD_NOTE = ("This resume was not sent to the matching engine (it contains text that looks like instructions, "
                 "or personal details the privacy check could not remove). It was scored by the built-in rules "
                 "only, on this computer.")
JOB_WITHHELD_NOTE = ("The job description still looked like it contained personal details after contact "
                     "details were removed, so it was not sent to any matching engine or AI. Every candidate "
                     "was scored by the built-in rules on this computer.")


def _run(job_text, resumes, top_n, engine, info, engine_error, deadline) -> MatchReport:
    safe_job, job_findings, job_redacted = _sanitise_job(job_text)
    if not safe_job.strip():
        raise ValueError("Please paste a job description or upload a file.")
    profiles, withheld = _prepare(resumes, deadline)
    ordered = [r for r in sorted(resumes, key=lambda r: r.id) if r.id not in withheld]
    ids = {f"cand-{i:04d}": r.id for i, r in enumerate(ordered, start=1)}       # opaque id -> resume id
    request = MatchRequest(
        job=JobInput(safe_job), top_n=top_n,
        candidates=tuple(CandidateInput(cid, profiles[rid].headline, tuple(profiles[rid].skills),
                                        profiles[rid].years_experience, profiles[rid].text)
                         for cid, rid in ids.items()))

    if job_findings:
        # The job text itself can't leave this function: no engine, no AI, rules for everyone.
        used = BuiltinEngine(allow_ai=False, ai_off_code="privacy_check")
        response = _run_builtin(used, request) if request.candidates else None
        report = _report(safe_job, resumes, top_n, profiles, withheld, ids, used, BUILTIN_INFO, response, None)
        report.job_withheld, report.job_redacted = True, job_redacted
        safelog.event("job_withheld", engine=info.engine_id if info else "unconfigured", code="privacy_check")
        if info is not None and info.engine_id != "builtin":
            report.engine_error = {"engine": info.display_name, "code": "privacy_check",
                                   "message": "the job description did not pass the privacy check, so it was not sent"}
        return report

    used, response, failure = engine, None, engine_error
    if used is not None and type(used) is BuiltinEngine:
        used, info = BuiltinEngine(ai_seconds=max(0.0, deadline - time.monotonic())), BUILTIN_INFO
        response = _run_builtin(used, request) if request.candidates else None   # raises EngineFailure
    else:
        if used is not None and failure is None and request.candidates:
            started = time.monotonic()
            try:
                response = _run_engine(used, info, request, deadline)
            except MatchEngineError as exc:
                failure = exc
                _log_failure(info.engine_id, info.version, exc, time.monotonic() - started, len(request.candidates))
        if failure is not None:
            if not _fallback_enabled():
                safelog.event("engine_no_fallback", engine=info.engine_id if info else "unconfigured", code=failure.code)
                raise EngineFailure(failure.message, failure.code)
            label = info.display_name if info is not None else "the configured matching engine"
            safelog.event("engine_fallback", engine=info.engine_id if info else "unconfigured", code=failure.code)
            # The fallback shares the remaining time and uses no external AI unless explicitly allowed.
            used = BuiltinEngine(allow_ai=ai.fallback_ai_on(), ai_seconds=max(0.0, deadline - time.monotonic()))
            info = BUILTIN_INFO
            response = _run_builtin(used, request) if request.candidates else None
            failure = (label, failure)
    if used is None:                                                            # unreachable, kept for clarity
        raise EngineFailure("no matching engine", "not_configured")
    report = _report(safe_job, resumes, top_n, profiles, withheld, ids, used, info, response, failure)
    report.job_redacted = job_redacted
    if report.fallback_code not in ("", "no_key", "ai_disabled", "fallback_no_ai"):
        safelog.event("ai_fallback", engine="builtin", code=report.fallback_code, stage=report.fallback_stage)
    return report


def _to_match(result, resume_id: str, source: str, label: str) -> CandidateMatch:
    def reason(r, default_credit):
        return Reason(r.requirement, r.detail, default_credit if r.credit is None else r.credit, r.importance or "must")
    met = [reason(r, 1.0) for r in result.reasons]
    missing = [reason(r, 0.0) for r in result.missing]
    must_met = sum(1 for r in met if r.importance == "must" and r.credit >= 0.999)
    # raw_score keeps the engine's exact (possibly fractional) score; `score` is only a whole-number copy.
    m = CandidateMatch(resume_id=resume_id, score=whole_score(result.score), raw_score=result.score,
                       met=met, missing=missing, must_met=must_met, note=result.note, source=source)
    m.source_label = label
    return m


def _tiers(report: MatchReport, matches: List[CandidateMatch], builtin: bool) -> List[ScoreTier]:
    """Group the shown candidates by the method that scored them. Scores from different methods
    are on different scales (different requirements, or a different engine), so the page shows
    each group under its own heading and never presents them as one comparable list."""
    groups: Dict[str, List[CandidateMatch]] = {}
    for m in matches:
        if builtin:
            key = "ai" if (report.mode == "ai" and m.source == "ai") else "rules"
        else:
            key = "engine"
        m.tier = key
        groups.setdefault(key, []).append(m)
    engine = report.engine_label
    info = {
        "ai": ("Scored by AI", "AI score",
               "The AI rated each of these candidates on every requirement, including free-text ones."),
        "rules": ("Scored by the rules", "Rules score",
                  ("These candidates were scored by the rules only, on fewer requirements than the AI scores, so "
                   "their percentages are not directly comparable with the AI scores and they are listed after them.")
                  if "ai" in groups else "Every candidate here was scored by the same rules, so these scores can be compared."),
        "engine": (f"Scored by {engine}", f"{engine} score", f"Scores on {engine}'s own scale."),
    }
    out, start = [], 1
    for key in ("ai", "engine", "rules"):
        if key in groups:
            title, kind, explanation = info[key]
            for m in groups[key]:
                m.score_kind = kind
            out.append(ScoreTier(key=key, title=title, explanation=explanation, matches=groups[key], start=start))
            start += len(groups[key])
    return out


def _report(job_text, resumes, top_n, profiles, withheld, ids, engine, info, response, failure) -> MatchReport:
    builtin = info.engine_id == "builtin"
    base = response.extras.get("report") if (builtin and response is not None) else None
    if not isinstance(base, MatchReport):
        base = MatchReport(requirements=extract_requirements(job_text) if builtin else None)
    report = base
    report.candidates_considered = report.library_size = len(resumes)
    report.engine_id, report.engine_version, report.engine_label = info.engine_id, info.version, info.display_name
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
            # An engine may name its own method, but never one that reads as the built-in AI or rules.
            method = r.method if r.method and not is_reserved_label(r.method) else info.display_name
            source, label = "engine", "Scored by " + method
        engine_matches.append(_to_match(r, resume_id, source, label))

    # Resumes kept away from the engine are scored locally by the built-in rules.
    local_rules, unscored = [], []
    if withheld:
        rules_requirements = report.requirements if (builtin and report.mode == "rules" and report.requirements) \
            else extract_requirements(job_text)
        items = rules_requirements.items(include_other=False)
        for rid, why in withheld.items():
            m = score_candidate(profiles[rid], items) if items else None
            if m is None:
                unscored.append(rid)
                continue
            m.note = WITHHELD_NOTE_BUILTIN if builtin else WITHHELD_NOTE
            m.source, m.source_label = "rules", "Scored by built-in rules" if not builtin else "Scored by rules"
            local_rules.append(m)
        report.withheld = report.flagged = len(withheld)
        if not ids:                                       # nobody could be handed to the engine at all
            report.engine_notes.append("No resume could be sent to the matching engine, so the job description "
                                       "was not sent either.")
            if builtin and not report.fallback_code:
                report.fallback_code, report.fallback_stage = "privacy_check", "assessment"
                report.fallback_reason, report.fallback_hint = ai.FALLBACK_TEXT["privacy_check"]

    by_id = {r.id: r for r in resumes}
    # In a rules-only built-in run nothing leaves the computer and everyone is scored by the same
    # rules, so withheld resumes stay in one ranking. Otherwise (a replacement engine, or an AI run)
    # they are listed separately: their scores are on another scale and must not use up top places.
    if builtin and report.mode == "rules":
        merged = sorted(engine_matches + local_rules, key=rank_key)
    else:
        merged = engine_matches
        for m in sorted(local_rules, key=rank_key):
            r = by_id[m.resume_id]
            report.separate.append(Withheld(m.resume_id, r.candidate_name, r.headline, withheld[m.resume_id], m))
        report.separate += [Withheld(rid, by_id[rid].candidate_name, by_id[rid].headline, withheld[rid], None)
                            for rid in unscored]
    kept = [m for m in merged if m.raw_score > 0][:top_n]     # a valid fractional score such as 0.4 is above 0

    for i, m in enumerate(kept, start=1):
        r = by_id[m.resume_id]
        m.rank, m.candidate_name, m.headline = i, r.candidate_name, r.headline
    report.matches = kept
    report.tiers = _tiers(report, kept, builtin)

    if builtin and report.mode == "ai":
        report.notice = ai_notice(report)
    if not builtin and report.requirements is None:
        report.notice = ""
    return report
