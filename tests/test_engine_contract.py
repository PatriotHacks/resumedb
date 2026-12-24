"""Contract tests: every engine (built-in, template, test doubles) honours the same interface,
the sample data is valid, and the engine package stays independent of the website."""
import ast
import os

import pytest

from app.matching_engine import (CandidateResult, Criterion, EngineOutputError, MatchEngineError, MatchReason, MatchRequest, check_engine, load_engine,
                                 register_engine, validate_request, validate_response)
from app.matching_engine.check import main as check_main
from app.matching_engine.registry import engine_info
from app.matching_engine.sample_data import CANDIDATES, EXAMPLE_REQUEST, EXAMPLE_RESPONSE, JOB_TEXT
from app.matching_engine.template_engine import TemplateMatchEngine
from app.matching_engine.testing import assert_engine_conforms, run_contract_checks
from app.matching_engine.types import EngineResponse
from app.services.matching.builtin_engine import BuiltinEngine
from tests.engines import ChangingRankingEngine, ExternalEngine, SkillCountEngine, make


@pytest.fixture(autouse=True)
def no_ai(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


ENGINES = [BuiltinEngine, TemplateMatchEngine, SkillCountEngine, ExternalEngine]


@pytest.mark.parametrize("engine_cls", ENGINES, ids=lambda c: c.engine_id)
def test_every_engine_meets_the_contract(engine_cls):
    assert_engine_conforms(engine_cls())


@pytest.mark.parametrize("engine_cls", ENGINES, ids=lambda c: c.engine_id)
def test_engines_return_validated_scored_candidates_for_the_sample_request(engine_cls):
    clean = validate_response(EXAMPLE_REQUEST, engine_cls().match(EXAMPLE_REQUEST))
    ids = {c.candidate_id for c in CANDIDATES}
    assert clean.results and all(r.candidate_id in ids and 0 <= r.score <= 100 for r in clean.results)
    assert len({r.candidate_id for r in clean.results}) == len(clean.results)


def test_the_builtin_engine_still_ranks_the_sample_sensibly():
    clean = validate_response(EXAMPLE_REQUEST, BuiltinEngine().match(EXAMPLE_REQUEST))
    by = {r.candidate_id: r for r in clean.results}
    assert clean.results[0].candidate_id in ("cand-0001", "cand-0002")
    assert "cand-0006" not in [r.candidate_id for r in clean.results[:3]]            # the accountant isn't near the top
    negated = by["cand-0004"]
    assert any(m.requirement.startswith("At least 2 of") for m in negated.missing)    # the denials earn nothing


def test_the_published_sample_data_is_valid_and_synthetic():
    validate_request(EXAMPLE_REQUEST)
    validate_response(EXAMPLE_REQUEST, EXAMPLE_RESPONSE)                              # the documented example output is valid
    assert [c.candidate_id for c in CANDIDATES] == [f"cand-{i:04d}" for i in range(1, 9)]
    blob = JOB_TEXT + " ".join(c.text + c.headline for c in CANDIDATES)
    assert "@" not in blob and "http" not in blob                                     # no contact details at all


def test_requests_and_responses_round_trip_through_json_dicts():
    import json
    again = MatchRequest.from_dict(json.loads(json.dumps(EXAMPLE_REQUEST.to_dict())))
    assert again == EXAMPLE_REQUEST
    back = EngineResponse.from_dict(json.loads(json.dumps(EXAMPLE_RESPONSE.to_dict())))
    validate_response(EXAMPLE_REQUEST, back)


def test_the_contract_checker_command_reports_pass_and_fail(capsys):
    assert check_main(["template"]) == 0 and "PASS" in capsys.readouterr().out
    assert check_main(["builtin"]) == 0
    assert check_main(["no.such.module:Thing"]) == 2 and "FAIL" in capsys.readouterr().out


# ---- the checker catches contract violations ------------------------------------------------------------

def test_the_checker_flags_nondeterministic_or_id_dependent_engines():
    import random

    class Flaky(SkillCountEngine):
        engine_id = "flaky"

        def match(self, request):
            resp = super().match(request)
            for r in resp.results:
                r.score = random.uniform(0, 100) if r.score else 0.0
            resp.results.sort(key=lambda r: -r.score)
            return resp

    class UsesIds(SkillCountEngine):
        engine_id = "uses-ids"

        def match(self, request):
            resp = super().match(request)
            for r in resp.results:
                r.score = float(sum(map(ord, r.candidate_id)) % 100)
            resp.results.sort(key=lambda r: (-r.score, r.candidate_id))
            return resp

    assert any("deterministic" in p or "different scores" in p for p in run_contract_checks(Flaky()))
    assert any("candidate id" in p for p in run_contract_checks(UsesIds()))


def test_the_checker_flags_engines_that_crash_on_edge_inputs():
    class Fragile(SkillCountEngine):
        engine_id = "fragile"

        def match(self, request):
            if not request.candidates:
                raise IndexError("no candidates")
            return super().match(request)

    assert any("no candidates" in p for p in run_contract_checks(Fragile()))


EDGES = {"no candidates": lambda ids: not ids, "empty profiles": lambda ids: "e1" in ids, "very long resume": lambda ids: "big" in ids,
         "unicode": lambda ids: "u1" in ids}


def at_edge(edge, answer):
    """Conforms, except on one edge input."""
    class Edge(SkillCountEngine):
        engine_id = "edge"

        def match(self, request):
            return answer() if EDGES[edge]([c.candidate_id for c in request.candidates]) else super().match(request)
    return Edge()


def refuse():
    raise MatchEngineError("nothing to score", "invalid_input")


@pytest.mark.parametrize("edge", sorted(EDGES))
@pytest.mark.parametrize("answer", [lambda: EngineResponse(results=[CandidateResult("cand-9999", 50.0)]), lambda: {"results": []}, lambda: None,
                                    lambda: EngineResponse(results=None), lambda: EngineResponse(notes="none")])
def test_the_checker_does_not_take_an_invalid_answer_for_a_refusal(edge, answer):
    problems = run_contract_checks(at_edge(edge, answer))
    assert len(problems) == 1 and problems[0].startswith(edge + ": returned results the website would reject")
    assert run_contract_checks(at_edge(edge, refuse)) == []                            # a refusal is still fine
    assert run_contract_checks(at_edge(edge, lambda: EngineResponse(results=[]))) == []  # so is scoring nobody


@pytest.mark.parametrize("spec, status, shown", [
    ("tests.engines:SystemExitEngine", 1, "raised SystemExit"), ("tests.engines:ExitingWhenRead", 1, "raised SystemExit"),
    ("tests.engines:ExitingConstructor", 2, "SystemExit"), ("tests.engines:exiting_factory", 2, "SystemExit"),
    ("tests.engines:ExitingProperty", 2, "SystemExit"), ("tests.engines:ExitingLabel", 2, "SystemExit"),
    ("tests.exits_on_import:Engine", 2, "SystemExit"),
])
def test_an_engine_that_exits_fails_the_checker(capsys, spec, status, shown):
    assert check_main([spec]) == status
    out = capsys.readouterr().out
    assert out.startswith("FAIL") and shown in out


def labelled(attribute, convert, raw="text"):
    class Label(str):
        def __str__(self):
            return convert()
    return type("Labelled", (SkillCountEngine,), {attribute: Label(raw)})()


@pytest.mark.parametrize("attribute", ["engine_id", "display_name", "version"])
def test_an_engine_text_that_fails_when_converted_is_a_configuration_error(attribute):
    def raising(error):
        def convert():
            raise error
        return convert
    for error in (SystemExit(0), RuntimeError("private")):
        engine = labelled(attribute, raising(error))
        with pytest.raises(MatchEngineError) as err:
            engine_info(engine)
        assert err.value.code == "not_configured" and "private" not in err.value.message
        assert run_contract_checks(engine)[0].startswith("not a usable engine")
    with pytest.raises(KeyboardInterrupt):
        engine_info(labelled(attribute, raising(KeyboardInterrupt())))


def test_engine_attributes_are_checked_as_they_are_used():
    class Sneaky(str):
        def __getitem__(self, key):
            raise SystemExit(0)
    info = engine_info(labelled("display_name", lambda: Sneaky("Plain label")))
    assert info.display_name == "Plain label" and type(info.display_name) is str
    with pytest.raises(MatchEngineError):                              # looks harmless, but would be used as "builtin"
        engine_info(labelled("engine_id", lambda: "builtin", raw="harmless"))


@pytest.mark.parametrize("call", range(8))
def test_an_exit_on_any_call_is_reported(call):
    class Late(SkillCountEngine):
        engine_id, calls = "late", 0

        def match(self, request):
            self.calls += 1
            if self.calls == call + 1:
                raise SystemExit(0)
            return super().match(request)
    engine = Late()
    problems = run_contract_checks(engine)
    assert len(problems) == 1 and "SystemExit" in problems[0] and engine.calls == (8 if call else 1)


def test_every_attribute_of_a_response_is_read_once():
    reads = {}

    def counted(cls):
        def read(self, name):
            if name in cls.__dataclass_fields__:
                reads[id(self), cls.__name__, name] = reads.get((id(self), cls.__name__, name), 0) + 1
            return object.__getattribute__(self, name)
        return type(cls.__name__, (cls,), {"__getattribute__": read})
    reason, result, criterion, response = map(counted, (MatchReason, CandidateResult, Criterion, EngineResponse))
    answer = response([result("cand-0001", 50.0, [reason("Python", "listed", 1.0, "must")], [reason("SQL", "no", 0.0, "nice")])],
                      "Summary", ["Note"], [criterion("Python", "must", 1.0)])
    validate_response(EXAMPLE_REQUEST, answer)
    fields = {(c.__name__, f) for c in (MatchReason, CandidateResult, Criterion, EngineResponse) for f in c.__dataclass_fields__}
    assert {key[1:] for key in reads} == fields and set(reads.values()) == {1}


def test_a_ranking_that_changes_is_checked_as_it_is_returned():
    response = ChangingRankingEngine().match(EXAMPLE_REQUEST)
    clean = validate_response(EXAMPLE_REQUEST, response)
    assert (clean.ranking, [r.score for r in clean.results]) == ("as_given", [20.0, 90.0])
    with pytest.raises(EngineOutputError):                             # it now says "by_score", so the order is wrong
        validate_response(EXAMPLE_REQUEST, response)


def test_validated_results_hold_no_objects_of_the_engine():
    class Text(str):
        pass
    response = EngineResponse(results=[CandidateResult(Text("cand-0001"), 50.0, [MatchReason("Python", importance=Text("must"))])],
                              criteria=[Criterion("Python", Text("must"))], ranking=Text("as_given"))
    clean = validate_response(EXAMPLE_REQUEST, response)
    kept = [clean.ranking, clean.results[0].candidate_id, clean.results[0].reasons[0].importance, clean.criteria[0].importance]
    assert kept == ["as_given", "cand-0001", "must", "must"] and {type(v) for v in kept} == {str}


@pytest.mark.parametrize("kind", ["unknown_id", "duplicate_id", "nan", "inf", "over_100", "negative", "string_score",
                                  "bool_score", "unsorted", "too_many", "bad_credit", "bad_importance", "reason_not_object",
                                  "empty_requirement", "too_many_reasons", "wrong_type", "results_not_list", "bad_ranking"])
def test_validation_rejects_each_kind_of_bad_output(kind):
    engine = make(kind)
    response = engine.match(EXAMPLE_REQUEST)
    with pytest.raises(EngineOutputError) as err:
        validate_response(EXAMPLE_REQUEST, response)
    assert err.value.code == "invalid_output"


def test_as_given_ranking_is_allowed_to_differ_from_score_order():
    response = SkillCountEngine().match(EXAMPLE_REQUEST)
    response.results.reverse()
    with pytest.raises(EngineOutputError):
        validate_response(EXAMPLE_REQUEST, response)
    response.ranking = "as_given"
    assert validate_response(EXAMPLE_REQUEST, response).ranking == "as_given"


def test_validation_cleans_text_and_keeps_good_data():
    response = SkillCountEngine().match(EXAMPLE_REQUEST)
    response.results[0].note = "x" * 1000 + "\x00"
    response.results[0].reasons[0].detail = "line\x07bell"
    clean = validate_response(EXAMPLE_REQUEST, response)
    assert len(clean.results[0].note) == 300 and "\x07" not in clean.results[0].reasons[0].detail


def test_request_validation():
    from app.matching_engine import CandidateInput, JobInput
    with pytest.raises(EngineOutputError):
        validate_request(MatchRequest(JobInput("x"), (CandidateInput("a"), CandidateInput("a")), 5))
    with pytest.raises(EngineOutputError):
        validate_request(MatchRequest(JobInput("  "), (), 5))
    with pytest.raises(EngineOutputError):
        validate_request(MatchRequest(JobInput("x"), (), 0))


# ---- loading engines from configuration --------------------------------------------------------------------

def test_load_engine_accepts_names_dotted_paths_instances_and_factories():
    assert load_engine(None).engine_id == "builtin" and load_engine("builtin").engine_id == "builtin"
    assert load_engine("template").engine_id == "template"
    assert load_engine("tests.engines:SkillCountEngine").engine_id == "skill-count"      # a class
    inst = SkillCountEngine()
    assert load_engine(inst) is inst                                                      # an instance
    assert load_engine("tests.engines:make_skill_engine").engine_id == "skill-count"      # a zero-argument factory function
    register_engine("registered", SkillCountEngine)
    assert load_engine("registered").engine_id == "skill-count"


@pytest.mark.parametrize("spec", ["nonsense", "no.such.module:Thing", "tests.engines:Missing", "tests.engines:time",
                                  "app.matching_engine.errors:ERROR_TEXT"])
def test_bad_engine_settings_raise_a_clear_error(spec):
    with pytest.raises(MatchEngineError) as err:
        load_engine(spec)
    assert err.value.code == "not_configured"


def test_check_engine_requires_the_attributes():
    class NoId:
        display_name = "x"
        external = False

        def match(self, request):
            return None

    with pytest.raises(MatchEngineError):
        check_engine(NoId())


# ---- architecture: the engine package knows nothing about the website ------------------------------------------

FORBIDDEN = ("flask", "werkzeug", "jinja2", "app.data", "app.views", "app.auth", "app.services", "app.templates",
             "pypdf", "docx", "sqlite3", "requests", "urllib")


def test_the_engine_package_does_not_depend_on_the_website():
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "matching_engine")
    allowed_service_import = {("registry.py", "app.services.matching.builtin_engine")}     # lazy, only for 'builtin'
    offenders = []
    for name in sorted(os.listdir(root)):
        if not name.endswith(".py"):
            continue
        tree = ast.parse(open(os.path.join(root, name)).read())
        for node in ast.walk(tree):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) and node.level == 0 else []
            for mod in mods:
                if any(mod == f or mod.startswith(f + ".") for f in FORBIDDEN) and (name, mod) not in allowed_service_import:
                    offenders.append((name, mod))
    assert offenders == []


def test_the_routes_only_depend_on_the_pipeline_not_on_an_engine():
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    tree = ast.parse(open(os.path.join(base, "app/views/matching.py")).read())
    imported = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module]
    imported += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    services = sorted(m for m in imported if m.startswith("app.services"))
    assert services == ["app.services.document_reader", "app.services.matching", "app.services.parsing"], services      # no engine, scorer or AI module
