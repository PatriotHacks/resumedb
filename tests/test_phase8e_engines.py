"""Phase 8E: a configured engine runs in a process of its own, which is ended when a search runs out of time. Synthetic data only."""
import json
import logging
import os
import re
import signal
import subprocess
import sys
import threading
import time

import pytest

from app import create_app, processes
from app.data.models import Resume
from app.matching_engine import MatchEngineError, process, registry
from app.services.matching import match_job, pipeline, running_engine_calls
from tests.engines import SkillCountEngine, make
from tests.slow_engines import WATCHED

JOB = "Backend Engineer\nRequirements\n- Python\n- SQL"
PEOPLE = [Resume(id=f"r{i}", candidate_name=f"Fakename{i} Synth", text="Python and SQL", skills=["Python", "SQL"][:i + 1]) for i in range(2)]


@pytest.fixture
def search(tmp_path, monkeypatch, caplog):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    caplog.set_level(logging.INFO, logger="resumedb")
    app = create_app({"TESTING": True, "SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(tmp_path), "MATCH_ENGINE_TIMEOUT_SECONDS": 20})

    def run(name, job=JOB, seconds=20, **config):
        app.config.update(MATCH_ENGINE=name if ":" in name else f"tests.slow_engines:{name}", MATCH_ENGINE_TIMEOUT_SECONDS=seconds, **config)
        with app.app_context():
            return match_job(job, PEOPLE)
    return run


def about(report):
    return dict(re.findall(r"(\w+)=(\[.*?\]|\S+)", report.engine_summary))


def alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False


def eventually(check, seconds=5):
    end = time.monotonic() + seconds
    while not check() and time.monotonic() < end:
        time.sleep(0.02)
    return check()


def children():
    return [p._process.pid for p in process._processes.values()]


def test_the_engine_runs_in_another_process_that_the_searches_share(search):
    first, second = about(search("New")), about(search("New"))
    assert first["pid"] == second["pid"] != str(os.getpid()) and first["loaded"] == second["loaded"]


def test_an_instance_is_created_once_and_shared(search):
    assert about(search("SHARED")) == about(search("SHARED"))


def test_the_result_is_the_same_as_in_process(search):
    remote, local = search("tests.engines:SkillCountEngine"), match_job(JOB, PEOPLE, engine=SkillCountEngine())
    show = lambda r: (r.engine_id, r.engine_version, r.engine_label, r.engine_summary, r.engine_notes,  # noqa: E731
                      [(m.resume_id, m.raw_score, m.met, m.missing, m.source_label) for m in r.matches])
    assert show(remote) == show(local) and len(remote.matches) == 2


@pytest.mark.parametrize("engine", ["tests.hangs_on_import:Engine", "HangsInConstructor"])
def test_loading_an_engine_has_the_time_limit_of_a_search(search, engine):
    """It had none: a hanging import held up the recruiter's request for good."""
    start = time.monotonic()
    report = search(engine, seconds=1.5)
    assert time.monotonic() - start < 4 and report.engine_error["code"] == "timeout" and report.matches
    assert eventually(lambda: running_engine_calls() == 0)                      # no slot stays taken either


def test_an_engine_that_is_still_loading_goes_on_and_is_ready_later(search):
    assert search("SlowToLoad", seconds=1).engine_error["code"] == "timeout"
    pid = children()[0]
    time.sleep(1.2)
    assert about(search("SlowToLoad", seconds=10))["pid"] == str(pid)


def test_an_engine_that_never_finishes_loading_is_ended(search, monkeypatch):
    monkeypatch.setattr(process, "MAX_LOADING_SECONDS", 0.5)
    search("HangsInConstructor", seconds=1)
    pid = children()[0]
    assert eventually(lambda: not alive(pid))


def test_an_engine_that_overruns_is_really_stopped(search, caplog):
    """A thread went on using the processor and held its slot until the server was restarted."""
    pid = about(search("HangsInMatch"))["pid"]
    start = time.monotonic()
    report = search("HangsInMatch", job=JOB + "\nhang", seconds=1)
    assert report.engine_error["code"] == "timeout" and time.monotonic() - start < 4
    assert eventually(lambda: not alive(pid)) and eventually(lambda: running_engine_calls() == 0)
    assert json.loads(next(r.message for r in caplog.records if "engine_stopped" in r.message))["reason"] == "time"
    after = search("HangsInMatch")
    assert after.engine_error is None and about(after)["pid"] != pid             # the next search starts a new one


def test_a_search_next_to_one_that_hangs_still_gets_its_answer(search, tmp_path):
    first = about(search("HANGS_IN_MATCH"))["pid"]
    app = create_app({"TESTING": True, "SECRET_KEY": "t", "RESUMEDB_DATA_DIR": str(tmp_path / "2"), "MATCH_ENGINE": "tests.slow_engines:HANGS_IN_MATCH",
                      "MATCH_ENGINE_TIMEOUT_SECONDS": 15})
    out = []

    def other():
        with app.app_context():
            out.append(match_job(JOB + "\nwait", PEOPLE))
    t = threading.Thread(target=other)
    t.start()
    time.sleep(0.3)
    assert search("HANGS_IN_MATCH", job=JOB + "\nhang", seconds=0.7).engine_error["code"] == "timeout"
    assert alive(first)                                                          # still needed
    t.join()
    assert out[0].engine_error is None and about(out[0])["pid"] == first
    assert eventually(lambda: not alive(first))                                  # and ended after the last search


def stopped(caplog):
    return [json.loads(r.message)["reason"] for r in caplog.records if "engine_stopped" in r.message]


def test_a_crash_of_the_engine_is_a_failed_search_not_a_crash_of_the_website(search, caplog):
    report = search("Dies")
    assert report.engine_error["code"] == "engine_failed" and report.matches
    assert eventually(lambda: stopped(caplog)) == ["failed"]
    assert about(search("New"))["pid"]


@pytest.mark.skipif(not hasattr(os, "killpg"), reason="needs process groups")
def test_processes_that_an_engine_started_end_with_it(search, tmp_path):
    """They ran on, and kept using the processor, after the engine was ended."""
    number = tmp_path / "worker"
    assert search("StartsWorker", job=f"{JOB}\nhang file={number}", seconds=3).engine_error["code"] == "timeout"
    assert eventually(lambda: not alive(number.read_text()))


@pytest.mark.skipif(not hasattr(os, "killpg"), reason="needs process groups")
def test_processes_that_an_engine_started_end_with_the_website(tmp_path):
    number = tmp_path / "worker"
    code = ("import sys, os; from app.matching_engine.process import RemoteEngine; from app.matching_engine import MatchRequest, JobInput; "
            "e = RemoteEngine('tests.slow_engines:StartsWorker'); e.start(); e.match(MatchRequest(JobInput('file=' + sys.argv[1]), [])); os.kill(os.getpid(), 9)")
    subprocess.run([sys.executable, "-c", code, str(number)], cwd=processes.ROOT, timeout=30)
    assert eventually(lambda: not alive(number.read_text()))


def test_a_search_never_joins_a_process_that_is_being_ended():
    """It could, between the check and the joining, and then failed although nothing was wrong with it."""
    running = process._Process("tests.slow_engines:SHARED")
    number = running.join()
    running.ask(number)
    running.leave(number, overran=True)
    assert running.join() is None


def test_a_search_that_left_asks_for_nothing_more():
    running = process._Process("tests.slow_engines:SHARED")
    try:
        number, other = running.join(), running.join()
        running.leave(number, overran=False)
        with pytest.raises(MatchEngineError):
            running.ask(number)
        assert running._done == [number]                                          # still to be told to the process
        assert running.ask(other)["info"] and running._done == []
    finally:
        running.stop("shutdown")


def test_an_engine_created_after_its_search_left_is_not_kept():
    engines = {}
    assert process._answer("tests.slow_engines:New", engines, {"id": 1})["info"] and engines == {}
    engines = {1: None}
    assert process._answer("tests.slow_engines:New", engines, {"id": 1})["info"] and engines[1].engine_id


def test_a_process_is_ended_once_whoever_asks(caplog):
    caplog.set_level(logging.INFO, logger="resumedb")
    running = process._Process("tests.slow_engines:SHARED")
    threads = [threading.Thread(target=running.stop, args=("time",)) for _ in range(8)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert not alive(running._process.pid) and running._process.stdin.closed
    assert eventually(lambda: running._process.stdout.closed) and len(stopped(caplog)) == 1


def test_loading_that_never_ends_is_ended_without_another_search(search, monkeypatch, caplog):
    """It was only noticed when a later search came."""
    monkeypatch.setattr(process, "MAX_LOADING_SECONDS", 1.5)
    assert search("HangsInConstructor", seconds=0.5).engine_error["code"] == "timeout"
    pid = children()[0]
    assert alive(pid) and eventually(lambda: not alive(pid)) and eventually(lambda: stopped(caplog)) == ["time"]


def test_an_engine_that_became_ready_after_its_search_gave_up_is_kept(search, monkeypatch):
    monkeypatch.setattr(process, "MAX_LOADING_SECONDS", 3)
    assert search("SlowToLoad", seconds=1).engine_error["code"] == "timeout"
    pid = children()[0]
    time.sleep(3)
    assert alive(pid)


def test_an_answer_that_is_too_long_is_a_failed_search(search):
    assert search("TooLong").engine_error["code"] == "invalid_output"


def test_the_website_does_not_read_an_endless_line(search, monkeypatch, caplog):
    monkeypatch.setattr(process, "MAX_ANSWER_BYTES", 200)                         # of the website; the engine process has its own
    assert search("New").engine_error["code"] == "engine_failed"
    assert eventually(lambda: stopped(caplog)) == ["failed"]


def test_what_an_engine_prints_does_not_end_up_in_its_answer(search):
    assert search("Prints").engine_error is None


def test_an_engine_gets_only_the_environment_variables_that_are_named(search, monkeypatch):
    """It got all but the website's own secrets, so also the keys of whatever else runs on the server."""
    for name in WATCHED:
        monkeypatch.setenv(name, "synthetic")
    assert about(search("New"))["env"] == "[]"
    process.stop_engines()
    monkeypatch.setenv("RESUMEDB_MATCH_ENGINE_ENVIRONMENT", "OWN_SERVICE_KEY, NOT_SET")
    assert about(search("New"))["env"] == "['OWN_SERVICE_KEY']"
    process.stop_engines()
    assert about(search("New", MATCH_ENGINE_ENVIRONMENT="UNLISTED_KEY"))["env"] == "['UNLISTED_KEY']"      # the app's setting wins


@pytest.mark.parametrize("ai, expected", [("true", "['ANTHROPIC_API_KEY']"), ("false", "[]")])
def test_the_secrets_of_the_website_can_not_be_named(search, monkeypatch, ai, expected):
    for name in WATCHED:
        monkeypatch.setenv(name, "synthetic")
    monkeypatch.setenv("RESUMEDB_AI_ENABLED", ai)
    monkeypatch.setenv("RESUMEDB_MATCH_ENGINE_ENVIRONMENT", "SECRET_KEY SUPABASE_SERVICE_ROLE_KEY,ANTHROPIC_API_KEY")
    assert about(search("New"))["env"] == expected                                # the key for AI only while AI is switched on


def test_an_older_app_in_the_working_folder_is_not_used(search, tmp_path, monkeypatch):
    """`python -m` looks in the working folder first, so the engine did not start there."""
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("raise ImportError('the wrong app')")
    monkeypatch.chdir(tmp_path)
    assert about(search("New"))["cwd"] == processes.ROOT


def test_an_engine_on_a_relative_import_path_is_found(search, tmp_path, monkeypatch):
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "engine_beside.py").write_text("from tests.slow_engines import New as Engine")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", [*sys.path, "mine"])
    assert about(search("engine_beside:Engine"))["pid"]


def test_errors_carry_the_class_name_to_the_log_and_the_text_nowhere(search, caplog):
    report = search("Raises")
    assert report.engine_error["code"] == "engine_failed" and "PRIVATE" not in repr(report) + caplog.text
    assert json.loads(next(r.message for r in caplog.records if "engine_failure" in r.message))["error"] == "LookupError"


def test_an_engine_can_only_change_its_own_copy(search):
    assert search("Changes").engine_error["code"] == "invalid_output"


@pytest.mark.parametrize("kind", ["nan", "over_100", "unknown_id", "unsorted"])
def test_an_invalid_answer_gets_the_same_reason_as_in_process(search, kind):
    remote, local = search(f"tests.slow_engines:bad_{kind}"), match_job(JOB, PEOPLE, engine=make(kind))
    assert remote.engine_error == local.engine_error and remote.engine_error["code"] == "invalid_output"


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="needs a timer signal")
@pytest.mark.parametrize("engine", ["HangsInMatch", "HangsInConstructor", None])
def test_a_shutdown_signal_during_a_search_is_not_an_engine_failure(search, engine):
    """A server's signal handler raises SystemExit in the request it is waiting in; that used to be taken for the engine's."""
    class Waits(SkillCountEngine):
        def match(self, request):
            time.sleep(1)

    def stop(*_):
        raise SystemExit(0)
    before = signal.signal(signal.SIGALRM, stop)
    try:
        signal.setitimer(signal.ITIMER_REAL, 0.7)
        with pytest.raises(SystemExit):
            search(engine, job=JOB + "\nhang") if engine else match_job(JOB, PEOPLE, engine=Waits())
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)


def test_the_process_ends_with_the_website():
    code = ("import sys; from app.matching_engine.process import RemoteEngine, _processes; e = RemoteEngine('tests.slow_engines:SHARED'); e.start(); "
            "print(_processes['tests.slow_engines:SHARED']._process.pid, flush=True); import os; os.kill(os.getpid(), 9)")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=processes.ROOT, timeout=30)
    assert eventually(lambda: not alive(done.stdout))


@pytest.mark.parametrize("registered", [False, True])
def test_creating_an_engine_object_is_limited_too(monkeypatch, registered):
    class Slow(SkillCountEngine):
        def __init__(self):
            time.sleep(1.5)
    monkeypatch.setitem(registry._REGISTRY, "slow-to-start", Slow)
    monkeypatch.setenv("RESUMEDB_MATCH_ENGINE_TIMEOUT", "0.3")
    start = time.monotonic()
    assert match_job(JOB, PEOPLE, engine="slow-to-start" if registered else Slow).engine_error["code"] == "timeout"
    assert time.monotonic() - start < 1.2 and eventually(lambda: running_engine_calls() == 0)


@pytest.mark.parametrize("executable, setting, expected", [
    ("/usr/bin/python3.12", "", "/usr/bin/python3.12"), ("/usr/bin/uwsgi", "/opt/python3", "/opt/python3")])
def test_which_python_is_started(monkeypatch, executable, setting, expected):
    monkeypatch.setattr(sys, "executable", executable)
    monkeypatch.setenv("RESUMEDB_PYTHON", setting)
    assert processes.python() == expected


def test_a_server_that_embeds_python_finds_the_one_of_its_environment(monkeypatch, tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "python3").write_text("")
    monkeypatch.setattr(sys, "executable", "/usr/bin/uwsgi")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    assert processes.python() == str(tmp_path / "bin" / "python3")


def test_the_pipeline_only_sends_module_names_to_a_process():
    assert [pipeline.is_module_spec(s) for s in ("a.b:C", "builtin", "template", SkillCountEngine, None)] == [True, False, False, False, False]
