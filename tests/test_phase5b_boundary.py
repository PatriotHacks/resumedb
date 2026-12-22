"""Regressions for the two boundary findings of the independent Phase 5B audit: F1 (text of engine exceptions on
pages) and F2 (identities without a valid subject). The engines here stand alone; all data is synthetic."""
import logging
import re

import pytest

from app import create_app
from app.matching_engine import (CandidateResult, EngineOutputError, EngineResponse, MatchEngine, MatchEngineError,
                                 register_engine)
from app.matching_engine.errors import ERROR_TEXT

URL = "/recruiter/match/"
JD = "Backend Engineer\nRequirements\n- Python\n- Docker\n"
# The second has no pattern to recognise: only never showing engine text keeps it off the page.
PRIVATE = ["contact quinta.synth@mail.example", "failed on Quinta Synth of Zebra Street"]


class OutputSubclass(EngineOutputError):
    pass


class NoInit(MatchEngineError):
    """Never calls the base constructor, so it has no code or message."""
    def __init__(self, text):
        self.args = (text,)


class HostileMessage(MatchEngineError):
    @property
    def message(self):
        raise RuntimeError(self.args[0])

    @message.setter
    def message(self, value):
        pass


def bad_code(text):
    exc = MatchEngineError("x")
    exc.code = text
    return exc


RAISED = [(lambda t: EngineOutputError(t), "invalid_output"), (lambda t: OutputSubclass(t), "invalid_output"),
          (lambda t: MatchEngineError(t, "unavailable"), "unavailable"), (lambda t: MatchEngineError(t, t), "engine_failed"),
          (lambda t: NoInit(t), "engine_failed"), (lambda t: HostileMessage(t, "timeout"), "timeout"),
          (bad_code, "engine_failed"), (lambda t: bad_code([t]), "engine_failed"),
          (lambda t: ValueError(t), "engine_failed"), (lambda t: SystemExit(t), "engine_failed")]


class Raising(MatchEngine):
    engine_id, display_name, version, external = "raising", "Raising engine", "1", False

    def __init__(self, exc):
        self.exc = exc

    def match(self, request):
        raise self.exc


class RaisesWhenRead(CandidateResult):
    """The framework, not match(), triggers this one while it validates the response."""
    error = None

    @property
    def score(self):
        raise self.error

    @score.setter
    def score(self, value):
        pass


class LateRaising(Raising):
    def match(self, request):
        result = RaisesWhenRead(request.candidates[0].candidate_id, 50.0)
        result.error = self.exc
        return EngineResponse(results=[result])


class BadScore(Raising):
    def match(self, request):
        return EngineResponse(results=[CandidateResult(request.candidates[0].candidate_id, 250.0)])


def match(tmp_path, engine, fallback):
    app = create_app({"TESTING": True, "SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(tmp_path), "MATCH_ENGINE": engine,
                      "MATCH_ENGINE_FALLBACK": fallback})
    r = app.test_client().post(URL, data={"job_text": JD})
    return r.status_code, r.get_data(as_text=True)


def check(status, page, fallback, code, logs):
    assert status == (503 if fallback == "none" else 200)
    assert ERROR_TEXT[code] in page
    if fallback == "none":
        assert "could not produce results" in page
    else:
        assert f"Reason code: {code}" in page and "Scored by rules" in page
    for text in (page, logs):
        assert not re.search("quinta|synth|zebra", text, re.I)
    assert f'"code": "{code}"' in logs


@pytest.mark.parametrize("fallback", ["builtin", "none"])
@pytest.mark.parametrize("private", PRIVATE)
@pytest.mark.parametrize("build,code", RAISED)
def test_text_of_an_exception_raised_by_an_engine_is_never_shown(tmp_path, caplog, build, code, private, fallback):
    caplog.set_level(logging.INFO)
    check(*match(tmp_path, Raising(build(private)), fallback), fallback, code, caplog.text)


@pytest.mark.parametrize("fallback", ["builtin", "none"])
@pytest.mark.parametrize("private", PRIVATE)
@pytest.mark.parametrize("error", [EngineOutputError, OutputSubclass])
def test_nor_one_raised_while_the_response_is_read(tmp_path, caplog, error, private, fallback):
    caplog.set_level(logging.INFO)
    check(*match(tmp_path, LateRaising(error(private)), fallback), fallback, "invalid_output", caplog.text)


@pytest.mark.parametrize("fallback", ["builtin", "none"])
@pytest.mark.parametrize("private", PRIVATE)
def test_nor_one_raised_while_the_engine_is_built(tmp_path, caplog, private, fallback):
    def factory():
        raise MatchEngineError(private, "unavailable")
    register_engine("private-factory", factory)
    caplog.set_level(logging.INFO)
    check(*match(tmp_path, "private-factory", fallback), fallback, "unavailable", caplog.text)


@pytest.mark.parametrize("fallback", ["builtin", "none"])
def test_the_frameworks_own_validation_message_is_kept(tmp_path, fallback):
    status, page = match(tmp_path, BadScore(None), fallback)
    assert status == (503 if fallback == "none" else 200) and "score 250.0 is outside 0 to 100" in page


# ---- F2: the whole identity is checked before its role counts --------------------------------------------------

PAGES = ["/", "/welcome/", "/recruiter/", URL, "/recruiter/admin/", "/upload/"]


def identity_client(tmp_path, answer, **config):
    app = create_app({"SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(tmp_path), "RESUMEDB_IDENTITY": answer, **config})
    return app.test_client()


@pytest.mark.parametrize("role", ["recruiter", "admin", "uploader"])
@pytest.mark.parametrize("subject", [{}, {"subject": None}, {"subject": ""}, {"subject": " \t"}, {"subject": ["u1"]},
                                     {"subject": {"id": "u1"}}, {"subject": 7}, {"subject": True}, {"subject": b"u1"}])
def test_a_role_without_a_valid_subject_is_not_signed_in(tmp_path, subject, role):
    c = identity_client(tmp_path, lambda request: {"role": role, **subject}, CSRF_ENABLED=False)
    assert [c.get(p).status_code for p in PAGES] == [401] * len(PAGES)
    assert c.post(URL, data={"job_text": JD}).status_code == 401


def test_a_valid_identity_works_as_before(tmp_path):
    c = identity_client(tmp_path, lambda request: {"role": "recruiter", "subject": "user-1", "extra": 1})
    assert [c.get(p).status_code for p in PAGES] == [302, 200, 200, 200, 403, 403]


def test_a_form_dies_when_the_subject_changes_or_becomes_invalid(tmp_path):
    who = {"subject": "user-1", "role": "recruiter"}
    c = identity_client(tmp_path, lambda request: dict(who))

    def token():
        return re.search(r'name="csrf_token" value="([^"]+)"', c.get(URL).get_data(as_text=True)).group(1)

    def post(value):
        return c.post(URL, data={"job_text": JD, "csrf_token": value}).status_code
    first = token()
    assert post(first) == 200
    who["subject"] = ""
    assert post(first) == 400
    who["subject"] = "user-2"
    assert post(first) == 400 and post(token()) == 200
