"""Errors an engine can raise, and the codes the website understands."""
from __future__ import annotations

# code -> short, plain-language reason shown to recruiters when the engine could not be used.
ERROR_TEXT = {
    "invalid_input": "the engine rejected the job description or candidates it was given",
    "unavailable": "the matching engine is not available right now",
    "timeout": "the matching engine took too long to answer",
    "busy": "the matching engine is busy with other searches (or with earlier ones that ran over time)",
    "not_configured": "the matching engine is not set up correctly",
    "ai_disabled": "this engine sends data to an outside service and external AI is switched off",
    "engine_failed": "the matching engine failed while scoring",
    "invalid_output": "the matching engine returned results that failed validation",
}

# What engine code can raise outside match(). SystemExit would otherwise end the request, or the checker with
# "success". Not KeyboardInterrupt: Ctrl-C must still stop a development server.
ENGINE_FAILURES = (Exception, SystemExit)


class MatchEngineError(Exception):
    """Raise this from `MatchEngine.match()` when you cannot produce results.

    `code` should be one of the keys of ERROR_TEXT: it decides what the recruiter reads. `message` is
    only for you (the contract checker prints it); the website never shows or logs it.
    Any OTHER exception type is treated as "engine_failed".
    """

    def __init__(self, message: str = "", code: str = "engine_failed"):
        super().__init__(message or ERROR_TEXT.get(code, code))
        self.code = code if code in ERROR_TEXT else "engine_failed"
        self.message = message or ERROR_TEXT[self.code]


class EngineOutputError(MatchEngineError):
    """The framework rejected what an engine returned (see validation.py)."""

    def __init__(self, message: str):
        super().__init__(message, "invalid_output")


def without_engine_text(exc: BaseException) -> MatchEngineError:
    """The failure to report for an exception ENGINE code raised: its code if that is a known one, never its
    text. No pattern check can tell that a message like "failed on <name>" is free of candidate data."""
    code = vars(exc).get("code") if isinstance(exc, MatchEngineError) else None     # vars(): runs no engine property
    code = code if type(code) is str and code in ERROR_TEXT else "engine_failed"
    return MatchEngineError(ERROR_TEXT[code], code)
