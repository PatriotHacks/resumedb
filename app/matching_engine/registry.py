"""Choosing the active engine from configuration (no code changes elsewhere).

Setting (app.config["MATCH_ENGINE"] or the RESUMEDB_MATCH_ENGINE environment variable):
    "builtin"                      the existing rules + AI matcher (default)
    "template"                     the placeholder engine in template_engine.py
    "package.module:Name"          your engine: a MatchEngine subclass, an instance, or a
                                   zero-argument function that returns an instance. The website runs it in a
                                   process of its own (process.py)
    a MatchEngine instance         (app.config only; used by tests)
Engines registered with `register_engine()` can be selected by their short name.
"""
from __future__ import annotations

import importlib
import re
from typing import Callable, Dict, NamedTuple, Union

from .base import MatchEngine
from .errors import ENGINE_FAILURES, MatchEngineError, without_engine_text

_REGISTRY: Dict[str, Callable[[], MatchEngine]] = {}
_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


def register_engine(name: str, factory: Callable[[], MatchEngine]) -> None:
    """Make `name` selectable by short name. `factory()` returns an engine instance."""
    _REGISTRY[name] = factory


RESERVED_IDS = {"builtin", "built-in", "ai", "rules"}
_RESERVED_LABELS = {"ai", "rules", "builtin", "builtinrules", "builtinmatcher", "scoredbyai", "scoredbyrules",
                    "airules", "aiassisted", "aiscore", "rulesscore"}


class EngineInfo(NamedTuple):
    """An engine's identity, read ONCE and validated. The website uses this copy afterwards, so a
    property that changes or fails later cannot affect a page."""
    engine_id: str
    display_name: str
    version: str
    external: bool


def is_reserved_label(text: str) -> bool:
    """True if `text` would pass for the built-in matcher's own labels ("AI", "Rules"...)."""
    return re.sub(r"[^a-z]", "", str(text).casefold()) in _RESERVED_LABELS


def _plain(value):
    """`value` as an exact str, or None if it isn't text. str() may run an engine's own code and return its own type."""
    return str.__str__(str(value)) if isinstance(value, str) else None


def engine_info(engine) -> EngineInfo:
    """Read and validate an engine's attributes, or raise MatchEngineError('not_configured').
    An attribute that raises when read or converted (a broken property or text type) is a configuration error, never a crash."""
    try:                                     # everything that can run the engine's own code; below are only plain values
        match = callable(getattr(engine, "match", None))
        engine_id = _plain(getattr(engine, "engine_id", None))
        display_name = _plain(getattr(engine, "display_name", None))
        external = getattr(engine, "external", None)
        external = external if external is True or external is False else None
        version = _plain(getattr(engine, "version", ""))
    except ENGINE_FAILURES as exc:
        raise MatchEngineError(f"the matching engine's settings could not be read ({type(exc).__name__})",
                               "not_configured") from None

    def bad(message):
        raise MatchEngineError(message, "not_configured")
    if not match:
        bad("the configured matching engine has no match() method")
    if engine_id is None or not _SLUG.match(engine_id):
        bad("engine_id must be a short lowercase slug such as 'skills-v2'")
    if not display_name or not display_name.strip():
        bad("the engine needs a display_name")
    if external is None:
        bad("the engine must set external to True or False")
    if version is None:
        bad("the engine's version must be text, such as '1.0'")
    if not _is_builtin(engine) and (engine_id in RESERVED_IDS or is_reserved_label(display_name)):
        bad("this engine_id or display_name is reserved for the built-in matcher")
    return EngineInfo(engine_id, display_name[:80], version[:40], external)


def _is_builtin(engine) -> bool:
    from app.services.matching.builtin_engine import BuiltinEngine
    return type(engine) is BuiltinEngine


def check_engine(engine) -> MatchEngine:
    """Return `engine` if it looks like a usable engine, else raise MatchEngineError('not_configured')."""
    engine_info(engine)
    return engine


def is_registered(spec) -> bool:
    """True for the short name of an engine that register_engine() made known."""
    return isinstance(spec, str) and spec.strip() in _REGISTRY


def is_module_spec(spec) -> bool:
    """True for "package.module:Name", unless that is the short name of a registered engine."""
    return isinstance(spec, str) and ":" in spec and not is_registered(spec)


def _build(obj, check: bool = True) -> MatchEngine:
    """Instantiate a class or call a factory; a MatchEngineError it raises keeps its code, anything else becomes
    'not_configured'. The exception's own text is dropped."""
    try:
        if isinstance(obj, type):
            obj = obj()
        elif not hasattr(obj, "match") and callable(obj):
            obj = obj()
    except MatchEngineError as exc:
        raise without_engine_text(exc) from None
    except ENGINE_FAILURES as exc:       # constructor or factory failed
        raise MatchEngineError(f"the matching engine could not be started ({type(exc).__name__})",
                               "not_configured") from None
    return check_engine(obj) if check else obj


def load_engine(spec: Union[str, MatchEngine, None], check: bool = True) -> MatchEngine:
    """Resolve a setting value to an engine instance. Raises MatchEngineError and nothing else.
    check=False leaves validation to the caller (pipeline.py, which reads the attributes exactly once)."""
    if spec is not None and not isinstance(spec, str):
        return _build(spec, check)          # an instance, a class, or a zero-argument factory
    if not spec or spec == "builtin":
        from app.services.matching.builtin_engine import BuiltinEngine
        return BuiltinEngine()
    spec = spec.strip()
    if spec in _REGISTRY:
        return _build(_REGISTRY[spec], check)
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
    except ENGINE_FAILURES as exc:    # import error, missing attribute, error while importing...
        raise MatchEngineError(f"could not load matching engine '{spec[:80]}' ({type(exc).__name__})",
                               "not_configured") from None
    return _build(obj, check)
