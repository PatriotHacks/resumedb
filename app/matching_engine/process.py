"""Runs a configured engine ("package.module:Name") in a process of its own, because only a process can be stopped.

Python can't end a thread, so an engine that hangs, or needs far too long, would run on inside the website. Here it is imported,
created and called in another process, which is ended when a search runs out of time, with any process it started itself. It
gets only the environment variables that Python needs and those the operator names, and can't reach the website's memory. One
process serves all searches of a server process, so an engine that is one instance loads its data once and is shared, as
docs/matcher-integration.md says; it starts with the first search.

    RemoteEngine(spec)                               used by app/services/matching/pipeline.py, for one search each
    python -m app.matching_engine.process SPEC       the other process; started by RemoteEngine only

The two talk in lines of JSON: {"id": 1} creates the engine for a search, {"id": 1, "request": ...} calls it, "done": [1]
drops the engines of searches that ended. shortcut: no memory limit, give the server's container one.
"""
from __future__ import annotations

import itertools
import json
import os
import queue
import re
import signal
import subprocess
import sys
import threading
from typing import Dict, List, Optional, Sequence

from app import safelog
from app.processes import ROOT, environment, python

from .base import MatchEngine
from .errors import ERROR_TEXT, MatchEngineError, without_engine_text
from .registry import engine_info, load_engine
from .types import EngineResponse, MatchRequest
from .validation import read_response

# Passed on as well as what every Python process of ours gets: harmless, and libraries look for them.
_ENVIRONMENT = ("HOME", "USERPROFILE", "TZ", "TEMP", "TMP", "RESUMEDB_AI_ENABLED")
# An engine that needs longer than one search to load its data goes on loading, so that a later search finds it ready.
MAX_LOADING_SECONDS = 600
# Some 13 KB for each of 5,000 candidates. A longer answer is refused before the website has to hold it in memory.
MAX_ANSWER_BYTES = 64 * 1024 * 1024


class _Process:
    """One running engine process, and the searches that wait for it."""

    def __init__(self, spec: str, names: Sequence[str] = ()):
        self.usable, self.ready = True, False                             # takes new searches (changed under _lock); has answered
        self._ids, self._lock, self._writing, self._stopping = itertools.count(1), threading.Lock(), threading.Lock(), threading.Lock()
        self._searches: Dict[int, "queue.SimpleQueue"] = {}
        self._done: List[int] = []
        path = dict.fromkeys([ROOT, *map(os.path.abspath, sys.path)])     # it finds the same modules as the website ("" is here)
        self._process = subprocess.Popen(
            [python(), "-m", "app.matching_engine.process", spec], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            cwd=ROOT,                                                     # -m looks there first: never in another `app`
            env={**environment(*_ENVIRONMENT, *names), "PYTHONPATH": os.pathsep.join(path)},
            start_new_session=True)                                       # a process group, so that what the engine starts ends too
        self._loading = threading.Timer(MAX_LOADING_SECONDS, self._stop_loading)
        self._loading.daemon = True
        self._loading.start()
        threading.Thread(target=self._read, name="match-engine-answers", daemon=True).start()

    def _read(self) -> None:
        with self._process.stdout as answers:
            try:
                while line := answers.readline(MAX_ANSWER_BYTES + 1):
                    if len(line) > MAX_ANSWER_BYTES:
                        break
                    answer = json.loads(line)
                    self.ready = True
                    self._loading.cancel()
                    waiting = self._searches.get(answer["id"])
                    if waiting:
                        waiting.put(answer)
            except (ValueError, KeyError, TypeError):                     # not from our side of the process
                pass
            with self._lock:
                self.usable = False
            self.stop("failed")
        for waiting in list(self._searches.values()):
            waiting.put(None)

    def _stop_loading(self) -> None:
        with self._lock:
            if self.ready:
                return
            self.usable = False
        self.stop("time")

    def stop(self, reason: str) -> None:
        """Ends the process and those it started. Several threads can come here: the first one does it, the others wait."""
        with self._stopping:
            if self._process.returncode is not None:
                return
            try:                                                          # before wait(), so its number can't be another's yet
                os.killpg(self._process.pid, signal.SIGKILL)
            except (AttributeError, OSError):                             # Windows; or it has ended already
                pass
            self._process.kill()
            self._process.wait()
            self._loading.cancel()
        safelog.event("engine_stopped", reason=reason)
        with self._writing:                                               # a write that was under way has failed by now
            try:
                self._process.stdin.close()
            except OSError:                                               # what it had not sent yet
                pass

    def join(self) -> Optional[int]:
        """A number for a new search, or None if this process takes no more."""
        with self._lock:
            if not self.usable:
                return None
            number = next(self._ids)
            self._searches[number] = queue.SimpleQueue()
            return number

    def ask(self, number: int, **message) -> dict:
        """The answer to this message, however long it takes; leave() ends the wait."""
        try:
            with self._writing:
                with self._lock:
                    waiting = self._searches[number]                      # KeyError: it left, and the process has been or will be told
                    message["done"], self._done = self._done, []
                self._process.stdin.write(json.dumps({"id": number, **message}).encode() + b"\n")
                self._process.stdin.flush()
            answer = waiting.get()
        except (OSError, ValueError, KeyError):                           # it is gone, or this search is
            answer = None
        if answer is None:
            raise MatchEngineError(ERROR_TEXT["engine_failed"], "engine_failed")
        if "error" in answer:
            code, text, kind = answer["error"]
            raise type(str(kind), (MatchEngineError,), {})(text, code)    # the class name of what the engine raised is logged
        return answer

    def leave(self, number: int, overran: bool) -> None:
        """Ends a search. One that ran out of time also ends the process, once no other search is using it."""
        with self._lock:
            if overran and self.ready:                                    # one that is still loading may go on, see _stop_loading()
                self.usable = False
            waiting = self._searches.pop(number, None)
            if waiting:
                self._done.append(number)
            unused = not self.usable and not self._searches
        if waiting:
            waiting.put(None)
        if unused:
            self.stop("time" if overran else "retired")


_processes: Dict[str, _Process] = {}
_processes_lock = threading.Lock()


def stop_engines() -> None:
    """End every engine process. They also end by themselves when the website does."""
    with _processes_lock:
        for process in _processes.values():
            process.usable = False
            process.stop("shutdown")
        _processes.clear()


class RemoteEngine(MatchEngine):
    """A configured engine, for one search: start() creates it and reads its attributes, match() calls it, close() ends the search.
    start() and match() take as long as the engine does, so call them where they can be given up."""

    def __init__(self, spec: str, names: Sequence[str] = ()):
        """`names`: the environment variables it gets besides the usual ones."""
        self._spec, self._names = spec, names
        self._process: Optional[_Process] = None
        self._number: Optional[int] = None
        self._asking, self._closed = False, False

    def _ask(self, **message) -> dict:
        self._asking = True
        try:
            return self._process.ask(self._number, **message)
        finally:
            self._asking = False

    def start(self) -> None:
        try:
            with _processes_lock:
                process = _processes.get(self._spec)
                number = process.join() if process else None
                if number is None:
                    process = _processes[self._spec] = _Process(self._spec, self._names)
                    number = process.join()
                self._process, self._number = process, number
        except OSError:
            raise MatchEngineError(ERROR_TEXT["unavailable"], "unavailable") from None
        if self._closed:                                                  # the search gave up in the meantime
            self.close()
            raise MatchEngineError(ERROR_TEXT["timeout"], "timeout")
        self.engine_id, self.display_name, self.version, self.external = self._ask()["info"]

    def match(self, request: MatchRequest) -> EngineResponse:
        return EngineResponse.from_dict(self._ask(request=request.to_dict())["response"])

    def close(self) -> None:
        """An engine that still owes an answer has run out of time."""
        self._closed = True
        if self._process is not None:
            self._process.leave(self._number, overran=self._asking)


# ---- the other process ------------------------------------------------------------------------------------------

_engines_lock = threading.Lock()


def _answer(spec: str, engines: dict, message: dict) -> dict:
    """What to answer. Errors carry only the framework's own words and the class name of what the engine raised."""
    number = message["id"]
    try:
        if "request" not in message:
            engine = load_engine(spec, check=False)
            info = engine_info(engine)
            with _engines_lock:
                if number in engines:                                     # else the search gave up while the engine was loading
                    engines[number] = engine
            return {"info": list(info)}
        request = MatchRequest.from_dict(message["request"])
        try:                                                              # the engine gets a copy: it can change what it is given
            response = read_response(request, engines[number].match(MatchRequest.from_dict(message["request"])))
        except BaseException as exc:
            raise without_engine_text(exc)
        if isinstance(response, MatchEngineError):
            raise response
        return {"response": response.to_dict()}
    except MatchEngineError as exc:
        kind = safelog.error_type(exc)
        return {"error": [exc.code, exc.message, kind if re.fullmatch(r"\w{1,64}", kind, re.A) else "Exception"]}
    except BaseException:                                                 # such as KeyboardInterrupt while it is imported
        return {"error": ["not_configured", ERROR_TEXT["not_configured"], "BaseException"]}


def _end() -> None:
    """Without waiting for the engine, and with what it started."""
    if hasattr(os, "killpg") and os.getpgrp() == os.getpid():
        os.killpg(os.getpid(), signal.SIGKILL)
    os._exit(0)


def _main(spec: str) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)                          # Ctrl-C is for the website; this process ends with it
    questions, answers = os.fdopen(os.dup(0), "rb"), os.fdopen(os.dup(1), "wb")
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
    os.dup2(2, 1)                                                         # what an engine prints must not end up between the answers
    engines: dict = {}                                                    # by the number of each search that goes on; None until created
    lock = threading.Lock()

    def work(message: dict) -> None:
        line = json.dumps({"id": message["id"], **_answer(spec, engines, message)}).encode() + b"\n"
        if len(line) > MAX_ANSWER_BYTES:
            line = json.dumps({"id": message["id"], "error": ["invalid_output", ERROR_TEXT["invalid_output"], "AnswerTooLong"]}).encode() + b"\n"
        with lock:
            answers.write(line)
            answers.flush()

    for line in questions:
        message = json.loads(line)
        with _engines_lock:
            for number in message["done"]:
                engines.pop(number, None)
            if "request" not in message:
                engines[message["id"]] = None
        threading.Thread(target=work, args=(message,), daemon=True).start()
    _end()                                                                # the website is gone


if __name__ == "__main__":
    _main(sys.argv[1])
