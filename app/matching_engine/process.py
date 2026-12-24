"""Runs a configured engine ("package.module:Name") in a process of its own, because only a process can be stopped.

Python can't end a thread, so an engine that hangs, or needs far too long, would run on inside the website. Here it is imported,
created and called in another process, which is ended when a search runs out of time. It has none of the website's secrets and
can't reach its memory. One process serves all searches of a server process, so an engine that is one instance loads its
data once and is shared, as docs/matcher-integration.md says; it starts with the first search.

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
import time
from typing import Dict, List, Optional

from app import safelog
from app.processes import ROOT, python

from .base import MatchEngine
from .errors import ERROR_TEXT, MatchEngineError, without_engine_text
from .registry import engine_info, load_engine
from .types import EngineResponse, MatchRequest
from .validation import read_response

SECRETS = ("SECRET_KEY", "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY")
# An engine that needs longer than one search to load its data goes on loading, so that a later search finds it ready.
MAX_LOADING_SECONDS = 600


class _Process:
    """One running engine process, and the searches that wait for it."""

    def __init__(self, spec: str, secrets: tuple):
        self.usable, self.ready, self.started = True, False, time.monotonic()
        self._ids, self._lock, self._writing = itertools.count(1), threading.Lock(), threading.Lock()
        self._searches: Dict[int, "queue.SimpleQueue"] = {}
        self._done: List[int] = []
        path = [p or os.getcwd() for p in sys.path]                       # it finds the same modules as the website
        env = {k: v for k, v in os.environ.items() if k not in secrets}
        self._process = subprocess.Popen(
            [python(), "-m", "app.matching_engine.process", spec], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            env={**env, "PYTHONPATH": os.pathsep.join(dict.fromkeys([ROOT, *path]))})
        threading.Thread(target=self._read, name="match-engine-answers", daemon=True).start()

    def _read(self) -> None:
        try:
            for line in self._process.stdout:
                answer = json.loads(line)
                waiting = self._searches.get(answer["id"])
                if waiting:
                    waiting.put(answer)
        except (ValueError, KeyError, TypeError):                         # not from our side of the process
            pass
        self.usable = False
        self.stop()
        for waiting in list(self._searches.values()):
            waiting.put(None)

    def stop(self) -> None:
        self._process.kill()
        self._process.wait()

    def join(self) -> int:
        with self._lock:
            number = next(self._ids)
            self._searches[number] = queue.SimpleQueue()
            return number

    def ask(self, number: int, **message) -> dict:
        """The answer to this message, however long it takes; leave() ends the wait."""
        try:
            with self._lock:
                message["done"], self._done = self._done, []
            with self._writing:
                self._process.stdin.write(json.dumps({"id": number, **message}).encode() + b"\n")
                self._process.stdin.flush()
            answer = self._searches[number].get()
        except (OSError, ValueError, KeyError):                           # it is gone, or this search is
            answer = None
        if answer is None:
            raise MatchEngineError(ERROR_TEXT["engine_failed"], "engine_failed")
        self.ready = True
        if "error" in answer:
            code, text, kind = answer["error"]
            raise type(str(kind), (MatchEngineError,), {})(text, code)    # the class name of what the engine raised is logged
        return answer

    def leave(self, number: int, overran: bool) -> None:
        """Ends a search. One that ran out of time also ends the process, once no other search is using it."""
        if overran and (self.ready or time.monotonic() - self.started > MAX_LOADING_SECONDS):
            self.usable = False
        with self._lock:
            waiting = self._searches.pop(number, None)
            self._done.append(number)
            in_use = bool(self._searches)
        if waiting:
            waiting.put(None)
        if not self.usable and not in_use:
            self.stop()
            safelog.event("engine_stopped", reason="time" if overran else "retired")


_processes: Dict[str, _Process] = {}
_processes_lock = threading.Lock()


def stop_engines() -> None:
    """End every engine process. They also end by themselves when the website does."""
    with _processes_lock:
        for process in _processes.values():
            process.usable = False
            process.stop()
        _processes.clear()


class RemoteEngine(MatchEngine):
    """A configured engine, for one search: start() creates it and reads its attributes, match() calls it, close() ends the search.
    start() and match() take as long as the engine does, so call them where they can be given up."""

    def __init__(self, spec: str, secrets: tuple = SECRETS):
        self._spec, self._secrets = spec, secrets
        self._process: Optional[_Process] = None
        self._number, self._asking, self._closed = 0, False, False

    def _ask(self, **message) -> dict:
        self._asking = True
        try:
            return self._process.ask(self._number, **message)
        finally:
            self._asking = False

    def start(self) -> None:
        try:
            with _processes_lock:
                self._process = _processes.get(self._spec)
                if self._process is None or not self._process.usable:
                    self._process = _processes[self._spec] = _Process(self._spec, self._secrets)
                self._number = self._process.join()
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

def _answer(spec: str, engines: dict, done: set, message: dict) -> dict:
    """What to answer. Errors carry only the framework's own words and the class name of what the engine raised."""
    number = message["id"]
    try:
        if "request" not in message:
            engine = load_engine(spec, check=False)
            info = engine_info(engine)
            engines[number] = engine
            if number in done:                                            # the search gave up while the engine was loading
                engines.pop(number, None)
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


def _main(spec: str) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)                          # Ctrl-C is for the website; this process ends with it
    questions, answers = os.fdopen(os.dup(0), "rb"), os.fdopen(os.dup(1), "wb")
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
    os.dup2(2, 1)                                                         # what an engine prints must not end up between the answers
    engines, done = {}, set()                                             # by the number of the search
    lock = threading.Lock()

    def work(message: dict) -> None:
        line = json.dumps({"id": message["id"], **_answer(spec, engines, done, message)}).encode() + b"\n"
        with lock:
            answers.write(line)
            answers.flush()

    for line in questions:
        message = json.loads(line)
        for number in message["done"]:
            if engines.pop(number, None) is None:
                done.add(number)
        threading.Thread(target=work, args=(message,), daemon=True).start()
    os._exit(0)                                                           # the website is gone; don't wait for the engine


if __name__ == "__main__":
    _main(sys.argv[1])
