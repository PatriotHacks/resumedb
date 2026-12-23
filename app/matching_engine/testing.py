"""Contract checks any engine should pass. Use them from your own tests:

    from app.matching_engine.testing import assert_engine_conforms
    def test_my_engine():
        assert_engine_conforms(MyEngine())

or from the command line:   python -m app.matching_engine.check package.module:MyEngine
"""
from __future__ import annotations

import time
from typing import List, Optional

from .errors import ENGINE_FAILURES, MatchEngineError
from .registry import check_engine
from .sample_data import EXAMPLE_REQUEST
from .types import CandidateInput, JobInput, MatchRequest
from .validation import validate_response

SLOW_SECONDS = 10.0


def run_contract_checks(engine, request: Optional[MatchRequest] = None) -> List[str]:
    """Return a list of problems (empty = the engine conforms). Never raises for engine bugs."""
    problems: List[str] = []
    request = request or EXAMPLE_REQUEST

    try:
        check_engine(engine)
    except MatchEngineError as exc:
        return [f"not a usable engine: {exc.message}"]

    def call(req):
        started = time.monotonic()
        response = engine.match(req)
        return response, time.monotonic() - started

    try:
        response, took = call(request)
        clean = validate_response(request, response)
    except MatchEngineError as exc:
        return [f"match() failed on the sample request: {exc}"]
    except ENGINE_FAILURES as exc:
        return [f"match() raised {type(exc).__name__} on the sample request: {exc}"]
    if took > SLOW_SECONDS:
        problems.append(f"match() took {took:.1f}s on {len(request.candidates)} candidates (limit for this check {SLOW_SECONDS:.0f}s)")
    scores = {r.candidate_id: r.score for r in clean.results}

    # Deterministic.
    try:
        again = {r.candidate_id: r.score for r in validate_response(request, engine.match(request)).results}
        if again != scores:
            problems.append("the same request gave different scores on a second call (results must be deterministic)")
    except ENGINE_FAILURES as exc:
        problems.append(f"second call failed: {type(exc).__name__}: {exc}")

    # Independent of the order candidates are listed in.
    try:
        shuffled = MatchRequest(request.job, tuple(reversed(request.candidates)), request.top_n)
        rev = {r.candidate_id: r.score for r in validate_response(shuffled, engine.match(shuffled)).results}
        if rev != scores:
            problems.append("scores changed when the candidates were listed in a different order")
    except ENGINE_FAILURES as exc:
        problems.append(f"reversed-order call failed: {type(exc).__name__}: {exc}")

    # Independent of the candidate ids (they are opaque labels).
    try:
        relabelled = tuple(CandidateInput(f"x{i}", c.headline, c.skills, c.years_experience, c.text)
                           for i, c in enumerate(request.candidates))
        mapping = {c.candidate_id: f"x{i}" for i, c in enumerate(request.candidates)}
        req2 = MatchRequest(request.job, relabelled, request.top_n)
        other = {r.candidate_id: r.score for r in validate_response(req2, engine.match(req2)).results}
        if other != {mapping[k]: v for k, v in scores.items()}:
            problems.append("scores depended on the candidate id values (ids must be treated as opaque labels)")
    except ENGINE_FAILURES as exc:
        problems.append(f"relabelled-ids call failed: {type(exc).__name__}: {exc}")

    # Edge inputs must be handled without crashing: no candidates, empty profiles, huge text.
    edge_cases = {
        "no candidates": MatchRequest(request.job, (), 5),
        "empty profiles": MatchRequest(request.job, (CandidateInput("e1"), CandidateInput("e2", "", (), None, "")), 5),
        "very long resume": MatchRequest(request.job, (CandidateInput("big", "Engineer", ("Python",), 3.0, "Python " * 20000),), 5),
        "unicode": MatchRequest(JobInput("Ingénieur logiciel — Python, 日本語 ✓"),
                                (CandidateInput("u1", "développeur", ("Python",), 2.0, "naïve café 日本語 ✓"),), 5),
    }
    for label, req in edge_cases.items():
        try:
            response = engine.match(req)
        except MatchEngineError:
            continue                    # refusing with a clear MatchEngineError is acceptable
        except ENGINE_FAILURES as exc:
            problems.append(f"{label}: raised {type(exc).__name__} instead of returning results or MatchEngineError")
            continue
        try:
            validate_response(req, response)        # its error is about a bad answer, not a refusal
        except ENGINE_FAILURES as exc:
            problems.append(f"{label}: returned results the website would reject: {type(exc).__name__}: {exc}")
    return problems


def assert_engine_conforms(engine, request: Optional[MatchRequest] = None) -> None:
    problems = run_contract_checks(engine, request)
    assert not problems, "engine does not meet the contract:\n- " + "\n- ".join(problems)
