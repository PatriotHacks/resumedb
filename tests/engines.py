"""Engines used by the tests: well-behaved ones to prove substitution, and misbehaving ones to prove
the framework's validation. None of these is a real matching algorithm."""
import time

from app.matching_engine import (CandidateResult, Criterion, EngineResponse, MatchEngine, MatchEngineError, MatchReason)


class SkillCountEngine(MatchEngine):
    """Scores a candidate by how many skills it has (capped at 100). Deterministic, in-process."""
    engine_id = "skill-count"
    display_name = "Skill counter"
    version = "9.9"
    external = False

    def match(self, request):
        results = [CandidateResult(c.candidate_id, min(100.0, 20.0 * len(c.skills)),
                                   reasons=[MatchReason(s, "listed", 1.0, "must") for s in c.skills][:5],
                                   missing=[MatchReason("Years", "unknown", 0.0, "must")] if c.years_experience is None else [])
                   for c in request.candidates]
        results.sort(key=lambda r: (-r.score, r.candidate_id))
        return EngineResponse(results=results, summary="Counts skills.", notes=["demo engine"])


class ExternalEngine(SkillCountEngine):
    engine_id = "external-demo"
    display_name = "Hosted demo"
    external = True


class Recorder(SkillCountEngine):
    """Remembers the exact request it was given."""
    engine_id = "recorder"
    display_name = "Recorder"
    requests = []

    def match(self, request):
        type(self).requests.append(request)
        return super().match(request)


def make(kind):
    """A misbehaving engine factory: kind names the bug."""
    class Bad(SkillCountEngine):
        engine_id = "bad-" + kind
        display_name = "Bad " + kind

        def match(self, request):
            good = super().match(request)
            r = good.results
            if kind == "unknown_id":
                r[0].candidate_id = "cand-9999"
            elif kind == "duplicate_id" and len(r) > 1:
                r[1].candidate_id = r[0].candidate_id
            elif kind == "nan":
                r[0].score = float("nan")
            elif kind == "inf":
                r[0].score = float("inf")
            elif kind == "over_100":
                r[0].score = 100.5
            elif kind == "negative":
                r[-1].score = -1.0
            elif kind == "string_score":
                r[0].score = "high"
            elif kind == "bool_score":
                r[0].score = True
            elif kind == "unsorted":
                for i, item in enumerate(r):
                    item.score = 100.0 - i
                r.reverse()
            elif kind == "too_many":
                r.extend(r)
            elif kind == "bad_credit":
                r[0].reasons[0].credit = 3.0
            elif kind == "bad_importance":
                r[0].reasons[0].importance = "critical"
            elif kind == "reason_not_object":
                r[0].reasons = ["Python"]
            elif kind == "empty_requirement":
                r[0].reasons[0].requirement = "  "
            elif kind == "too_many_reasons":
                r[0].reasons = [MatchReason(f"r{i}", "", 1.0) for i in range(60)]
            elif kind == "wrong_type":
                return {"results": []}
            elif kind == "results_not_list":
                good.results = "nope"
            elif kind == "bad_ranking":
                good.ranking = "whatever"
            elif kind == "raises":
                raise RuntimeError("boom with secret candidate text: PRIVATE-SENTINEL")
            elif kind == "engine_error":
                raise MatchEngineError("the scoring service is down", "unavailable")
            elif kind == "slow":
                time.sleep(2)
            return good
    return Bad()


def make_skill_engine():
    """A zero-argument factory, one of the ways RESUMEDB_MATCH_ENGINE can name an engine."""
    return SkillCountEngine()


# ---- engines for the failure and limit regressions ---------------------------------------------------------------

def exploding_factory():
    """A factory that fails while building the engine."""
    raise RuntimeError("factory failed (PRIVATE-SENTINEL)")


class ExplodingConstructor(SkillCountEngine):
    engine_id = "exploding-init"

    def __init__(self):
        raise ValueError("constructor failed")


class BrokenProperty(SkillCountEngine):
    """Reading `external` raises."""
    engine_id = "broken-property"

    @property
    def external(self):
        raise RuntimeError("broken property")


class NonBoolExternal(SkillCountEngine):
    engine_id = "non-bool-external"
    external = "no"


class ScoreEngine(SkillCountEngine):
    """Returns the given scores, best first, for the first len(scores) candidates."""
    engine_id = "fixed-scores"
    display_name = "Fixed scores"
    scores = ()

    def match(self, request):
        out = [CandidateResult(c.candidate_id, s, reasons=[MatchReason("Python", "listed", 1.0, "must")])
               for c, s in zip(request.candidates, self.scores)]
        return EngineResponse(results=out, summary="Fixed scores for tests.")


def score_engine(*scores, ranking="by_score"):
    class E(ScoreEngine):
        pass
    E.scores = scores

    def match(self, request, _orig=E.match):
        resp = _orig(self, request)
        resp.ranking = ranking
        return resp
    E.match = match
    return E()


class UnreadableResult(CandidateResult):
    """A result object whose fields can't even be read."""

    @property
    def reasons(self):
        raise RuntimeError("unreadable")

    @reasons.setter
    def reasons(self, value):
        pass


class UnreadableEngine(SkillCountEngine):
    engine_id = "unreadable"

    def match(self, request):
        return EngineResponse(results=[UnreadableResult(request.candidates[0].candidate_id, 50.0)])


class LeakyErrorEngine(SkillCountEngine):
    """Raises a MatchEngineError whose message contains personal data."""
    engine_id = "leaky-error"

    def match(self, request):
        raise MatchEngineError("failed on jane.private@example.com, call 555-867-5309", "unavailable")


class SystemExitEngine(SkillCountEngine):
    engine_id = "system-exit"

    def match(self, request):
        raise SystemExit(3)


def exiting_factory():
    raise SystemExit(0)


class ExitingConstructor(SkillCountEngine):
    engine_id = "exiting-init"

    def __init__(self):
        raise SystemExit(0)


class ExitingProperty(SkillCountEngine):
    engine_id = "exiting-property"

    @property
    def external(self):
        raise SystemExit(0)


class ExitingText(str):
    """Text that can be read, but ends the program when it is converted."""

    def __str__(self):
        raise SystemExit(0)


class ExitingLabel(SkillCountEngine):
    engine_id = "exiting-label"
    display_name = ExitingText("Exiting label")


class ExitingComparison(SkillCountEngine):
    engine_id = "exiting-comparison"
    __hash__ = None

    def __eq__(self, other):
        raise SystemExit(0)


class ExitingResult(CandidateResult):
    """Reading its reasons ends the program."""

    @property
    def reasons(self):
        raise SystemExit(0)

    @reasons.setter
    def reasons(self, value):
        pass


class ExitingWhenRead(SkillCountEngine):
    engine_id = "exiting-result"

    def match(self, request):
        return EngineResponse(results=[ExitingResult(c.candidate_id, 50.0) for c in request.candidates])


class MovingResult(CandidateResult):
    """Names a valid candidate for the first four reads, then another one."""
    reads = 0

    @property
    def candidate_id(self):
        self.reads += 1
        return self.first if self.reads < 5 else "cand-9999"

    @candidate_id.setter
    def candidate_id(self, value):
        self.first = value


class MovingEngine(SkillCountEngine):
    engine_id = "moving-result"
    display_name = "Moving result"

    def match(self, request):
        return EngineResponse(results=[MovingResult(request.candidates[0].candidate_id, 50.0, [MatchReason("Python")])])


class ChangingRanking(EngineResponse):
    """Says "as_given" once and "by_score" ever after."""
    reads = 0

    @property
    def ranking(self):
        self.reads += 1
        return "as_given" if self.reads == 1 else "by_score"

    @ranking.setter
    def ranking(self, value):
        pass


class ChangingRankingEngine(SkillCountEngine):
    engine_id = "changing-ranking"

    def match(self, request):
        return ChangingRanking([CandidateResult(c.candidate_id, s) for c, s in zip(request.candidates, (20.0, 90.0))])


class BlockingEngine(SkillCountEngine):
    """Blocks until `release` is set (simulates a runaway engine). Counts its calls."""
    engine_id = "blocking"
    display_name = "Blocking"
    calls = 0
    release = None

    def match(self, request):
        type(self).calls += 1
        type(self).release.wait(10)
        return super().match(request)


class LabelLeak(SkillCountEngine):
    """Valid output, but it copies a phrase from one resume into every free-text field, for every candidate."""
    engine_id = "label-leak"
    display_name = "Leaky labels"

    def match(self, request):
        response = super().match(request)
        phrase = next(w for c in request.candidates for w in c.text.split() if w.startswith("folio-"))
        response.criteria = [Criterion("Python", "must", 12.5), Criterion(phrase, "must", 7.0), Criterion("Portfolio " + phrase, "nice", 1.0)]
        for r in response.results:
            r.score, r.method, r.note = max(0.0, r.score - 0.75), "Checks " + phrase, "Behind the owner of " + phrase
            r.reasons = [MatchReason("Python", "stronger than " + phrase, 0.5, "must")]        # a valid label, someone else's detail
            r.missing = [MatchReason(phrase, "no " + phrase, 0.0, "nice"), MatchReason("Docker", "unlike " + phrase, 0.0, "must")]
        return response
