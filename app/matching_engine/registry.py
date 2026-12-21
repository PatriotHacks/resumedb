"""Choosing the active engine from configuration (no code changes elsewhere).

Setting (app.config["MATCH_ENGINE"] or the RESUMEDB_MATCH_ENGINE environment variable):
    "builtin"                      the existing rules + AI matcher (default)
    "template"                     the placeholder engine in template_engine.py
    "package.module:Name"          your engine: a MatchEngine subclass, an instance, or a
                                   zero-argument function that returns an instance
    a MatchEngine instance         (app.config only; used by tests)
Engines registered with `register_engine()` can be selected by their short name.
"""
from __future__ import annotations

import importlib
import re
from typing import Callable, Dict, Union

from .base import MatchEngine
from .errors import MatchEngineError

_REGISTRY: Dict[str, Callable[[], MatchEngine]] = {}
_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


def register_engine(name: str, factory: Callable[[], MatchEngine]) -> None:
    """Make `name` selectable by short name. `factory()` returns an engine instance."""
    _REGISTRY[name] = factory


def check_engine(engine) -> MatchEngine:
    """Return `engine` if it looks like a usable engine, else raise MatchEngineError('not_configured')."""
    if not callable(getattr(engine, "match", None)):
        raise MatchEngineError("the configured matching engine has no match() method", "not_configured")
    engine_id = getattr(engine, "engine_id", None)
    if not isinstance(engine_id, str) or not _SLUG.match(engine_id):
        raise MatchEngineError("engine_id must be a short lowercase slug such as 'skills-v2'", "not_configured")
    if not isinstance(getattr(engine, "display_name", None), str) or not engine.display_name.strip():
        raise MatchEngineError("the engine needs a display_name", "not_configured")
    if not isinstance(getattr(engine, "external", None), bool):
        raise MatchEngineError("the engine must set external to True or False", "not_configured")
    return engine


def _from_object(obj) -> MatchEngine:
    if isinstance(obj, type):
        obj = obj()
    elif not hasattr(obj, "match") and callable(obj):
        obj = obj()
    return check_engine(obj)


def load_engine(spec: Union[str, MatchEngine, None]) -> MatchEngine:
    """Resolve a setting value to an engine instance. Raises MatchEngineError('not_configured')."""
    if spec is None or spec == "" or spec == "builtin":
        from app.services.matching.builtin_engine import BuiltinEngine
        return BuiltinEngine()
    if not isinstance(spec, str):
        return _from_object(spec)           # an instance, a class, or a zero-argument factory
    if spec in _REGISTRY:
        return check_engine(_REGISTRY[spec]())
    if spec == "template":
        from .template_engine import TemplateMatchEngine
        return TemplateMatchEngine()
    if ":" not in spec:
        raise MatchEngineError(f"unknown matching engine '{spec}' (use 'builtin', 'template' or 'package.module:Name')",
                               "not_configured")
    module_name, _, attr = spec.partition(":")
    try:
        module = importlib.import_module(module_name)
        obj = getattr(module, attr)
        return _from_object(obj)
    except MatchEngineError:
        raise
    except Exception as exc:    # import error, constructor error, missing attribute...
        raise MatchEngineError(f"could not load matching engine '{spec}' ({type(exc).__name__})", "not_configured") from None
