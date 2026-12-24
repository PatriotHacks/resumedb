"""Engines that hang, die or look around, for tests/test_phase8e_engines.py. They run in a process of their own."""
import os
import re
import subprocess
import sys
import time

from tests.engines import SkillCountEngine, make

LOADED = time.time_ns()
WATCHED = ("SECRET_KEY", "SUPABASE_SERVICE_ROLE_KEY", "ANTHROPIC_API_KEY", "OWN_SERVICE_KEY", "UNLISTED_KEY")


class _Named(SkillCountEngine):
    """Says in the summary which process, module and instance answered."""

    def match(self, request):
        out = super().match(request)
        out.summary = f"pid={os.getpid()} loaded={LOADED} instance={id(self)} env={[k for k in WATCHED if k in os.environ]} cwd={os.getcwd()}"
        return out


class New(_Named):
    pass


SHARED = _Named()


class HangsInMatch(_Named):
    def match(self, request):
        if "hang" in request.job.text:
            while True:                                          # uses the processor, never returns
                pass
        if "wait" in request.job.text:
            time.sleep(1.5)
        return super().match(request)


HANGS_IN_MATCH = HangsInMatch()


class HangsInConstructor(_Named):
    def __init__(self):
        time.sleep(60)


class SlowToLoad(_Named):
    """An instance would be slow to import; here the first creation is."""
    ready_at = LOADED + 1_500_000_000

    def __init__(self):
        time.sleep(max(0, (self.ready_at - time.time_ns()) / 1e9))


class Dies(_Named):
    def match(self, request):
        os._exit(3)


class Prints(_Named):
    def match(self, request):
        print('{"id": 1, "response": {"results": []}}', flush=True)
        os.write(1, b"not json\n")
        return super().match(request)


class StartsWorker(_Named):
    """Like a library that computes in processes of its own. The job names the file for the worker's number."""

    def match(self, request):
        worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        with open(re.search(r"file=(\S+)", request.job.text)[1], "w") as f:
            f.write(str(worker.pid))
        if "hang" in request.job.text:
            time.sleep(60)
        return super().match(request)


class TooLong(_Named):
    def match(self, request):
        sys.modules["__main__"].MAX_ANSWER_BYTES = 200                # of the engine process
        return super().match(request)


class Raises(_Named):
    def match(self, request):
        raise LookupError("PRIVATE-SENTINEL")


class Changes(_Named):
    def match(self, request):
        object.__setattr__(request.candidates[0], "candidate_id", "changed")
        return super().match(request)


bad_nan, bad_over_100, bad_unknown_id, bad_unsorted = (make(kind) for kind in ("nan", "over_100", "unknown_id", "unsorted"))
