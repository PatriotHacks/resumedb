"""The matching-engine contract: everything a replacement matching algorithm needs.

This package has no Flask, database, file-parsing or privacy code, so an engine can be
written and tested on its own. Start with docs/matcher-integration.md.
"""
from .base import MatchEngine
from .errors import ERROR_TEXT, EngineOutputError, MatchEngineError
from .registry import check_engine, load_engine, register_engine
from .types import (CandidateInput, CandidateResult, Criterion, EngineResponse, JobInput, MatchReason,
                    MatchRequest)
from .validation import validate_request, validate_response

__all__ = ["MatchEngine", "MatchEngineError", "EngineOutputError", "ERROR_TEXT", "CandidateInput", "CandidateResult",
           "Criterion", "EngineResponse", "JobInput", "MatchReason", "MatchRequest", "check_engine", "load_engine",
           "register_engine", "validate_request", "validate_response"]
