"""Engines used by the tests: well-behaved ones to prove substitution, and misbehaving ones to prove
the framework's validation. None of these is a real matching algorithm."""
import time

from app.matching_engine import (CandidateResult, EngineResponse, MatchEngine, MatchEngineError, MatchReason)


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
