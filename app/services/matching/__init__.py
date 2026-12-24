"""Job matching: rank library resumes against a job description.

The website calls `match_job()` (pipeline.py), which runs the configured matching engine inside
a common framework (redaction, privacy checks, output validation, fallback). The built-in
engine (builtin_engine.py) is the original rules + AI matcher; a replacement engine implements
app/matching_engine.MatchEngine and is selected by configuration. See docs/matcher-integration.md.
"""
from .history import keep_erasable
from .pipeline import EngineFailure, JobTooLong, configured_engine, forget_prepared, match_job, running_engine_calls, sanitise_job_text
from .requirements import prepare_job_text as normalise_job_text
from .report import MatchReport
from .requirements import JobRequirements
from .scoring import CandidateMatch

__all__ = ["normalise_job_text", "MatchReport", "CandidateMatch", "JobRequirements", "match_job", "EngineFailure", "configured_engine",
           "JobTooLong", "running_engine_calls", "forget_prepared", "sanitise_job_text", "keep_erasable"]
