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
    """Return `engine` if it looks like a usable engine, else raise MatchEngineError('not_configured').
    An attribute that raises when read (a broken property) is a configuration error too, never a crash."""
    try:
        match = getattr(engine, "match", None)
        engine_id = getattr(engine, "engine_id", None)
        display_name = getattr(engine, "display_name", None)
        external = getattr(engine, "external", None)
        version = getattr(engine, "version", "")
    except Exception as exc:
        raise MatchEngineError(f"the matching engine's settings could not be read ({type(exc).__name__})",
                               "not_configured") from None
    if not callable(match):
        raise MatchEngineError("the configured matching engine has no match() method", "not_configured")
    if not isinstance(engine_id, str) or not _SLUG.match(engine_id):
        raise MatchEngineError("engine_id must be a short lowercase slug such as 'skills-v2'", "not_configured")
    if not isinstance(display_name, str) or not display_name.strip():
        raise MatchEngineError("the engine needs a display_name", "not_configured")
    if not isinstance(external, bool):
        raise MatchEngineError("the engine must set external to True or False", "not_configured")
    if not isinstance(version, str):
        raise MatchEngineError("the engine's version must be text, such as '1.0'", "not_configured")
    return engine


def _build(obj) -> MatchEngine:
    """Instantiate a class or call a factory; any exception it raises becomes 'not_configured'."""
    try:
        if isinstance(obj, type):
            obj = obj()
        elif not hasattr(obj, "match") and callable(obj):
            obj = obj()
    except MatchEngineError:
        raise
    except Exception as exc:       # constructor or factory failed
        raise MatchEngineError(f"the matching engine could not be started ({type(exc).__name__})",
                               "not_configured") from None
    return check_engine(obj)


def load_engine(spec: Union[str, MatchEngine, None]) -> MatchEngine:
    """Resolve a setting value to an engine instance. Raises MatchEngineError('not_configured') and nothing else."""
    if spec is None or spec == "" or spec == "builtin":
        from app.services.matching.builtin_engine import BuiltinEngine
        return BuiltinEngine()
    if not isinstance(spec, str):
        return _build(spec)                 # an instance, a class, or a zero-argument factory
    spec = spec.strip()
    if spec in _REGISTRY:
        return _build(_REGISTRY[spec])
    if spec == "template":
        from .template_engine import TemplateMatchEngine
        return TemplateMatchEngine()
    if ":" not in spec:
        raise MatchEngineError(f"unknown matching engine '{spec[:80]}' (use 'builtin', 'template' or "
                               "'package.module:Name')", "not_configured")
    module_name, _, attr = spec.partition(":")
    try:
        module = importlib.import_module(module_name)
        obj = getattr(module, attr)
    except Exception as exc:    # import error, missing attribute, error while importing...
        raise MatchEngineError(f"could not load matching engine '{spec[:80]}' ({type(exc).__name__})",
                               "not_configured") from None
    return _build(obj)
