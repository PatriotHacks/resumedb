"""Engines that hang, die or look around, for tests/test_phase8e_engines.py. They run in a process of their own."""
import os
import time

from tests.engines import SkillCountEngine, make

LOADED = time.time_ns()


class _Named(SkillCountEngine):
    """Says in the summary which process, module and instance answered."""

    def match(self, request):
        out = super().match(request)
        out.summary = f"pid={os.getpid()} loaded={LOADED} instance={id(self)} secrets={[k for k in ('SECRET_KEY', 'SUPABASE_SERVICE_ROLE_KEY', 'ANTHROPIC_API_KEY') if k in os.environ]}"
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


class Raises(_Named):
    def match(self, request):
        raise LookupError("PRIVATE-SENTINEL")


class Changes(_Named):
    def match(self, request):
        object.__setattr__(request.candidates[0], "candidate_id", "changed")
        return super().match(request)


bad_nan, bad_over_100, bad_unknown_id, bad_unsorted = (make(kind) for kind in ("nan", "over_100", "unknown_id", "unsorted"))
