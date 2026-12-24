"""The interface every matching engine implements."""
from __future__ import annotations

from abc import ABC, abstractmethod

from .types import EngineResponse, MatchRequest


class MatchEngine(ABC):
    """Subclass this, set the four attributes, and implement `match()`.

    engine_id:     short stable slug, lowercase letters, digits, "-" or "_" ("skills-v2").
    display_name:  shown to recruiters on the results page ("Salam skills matcher").
    version:       your version string, shown on the page.
    external:      True if `match()` sends job or candidate data to ANYTHING outside the
                   process it runs in (an API, a hosted model, another service). External engines
                   are refused when external AI is switched off (RESUMEDB_AI_ENABLED=false).
                   Default True: say False only if nothing leaves the process.

    `match()` must be a pure function of its request: no database, no files, no Flask.
    It must not keep or log candidate text. It may raise MatchEngineError (see errors.py).
    """

    engine_id: str = "unnamed"
    display_name: str = "Unnamed matching engine"
    version: str = "0"
    external: bool = True

    @abstractmethod
    def match(self, request: MatchRequest) -> EngineResponse:
        """Score the candidates in `request` against `request.job` and return them best first."""
