"""Data access entry point.

Use `get_store()` everywhere; never import a backend directly from views or
services. The backend is chosen by RESUMEDB_BACKEND ("mock" or "supabase").
"""
from __future__ import annotations

import os

from flask import current_app

from .interface import DataStore, DuplicateFile, EditedMeanwhile, FeedbackChanged, ResultDeleted, LastAdminError, NotFound
from .models import Note, Person, Resume, ResumeFilters, Role, Shortlist, StoredFile

__all__ = ["DataStore", "DuplicateFile", "EditedMeanwhile", "FeedbackChanged", "LastAdminError", "NotFound", "Note", "Person", "Resume", "ResultDeleted", "ResumeFilters", "Role", "Shortlist", "StoredFile",
           "build_store", "get_store"]


def build_store(config: dict) -> DataStore:
    backend = config.get("RESUMEDB_BACKEND", "mock")
    if backend == "mock":
        from .mock_store import MockStore
        return MockStore(config["RESUMEDB_DATA_DIR"], seed=config.get("RESUMEDB_SEED", True))
    if backend == "supabase":
        from .supabase_store import SupabaseStore
        return SupabaseStore(os.environ.get("SUPABASE_URL", ""),
                             os.environ.get("SUPABASE_SERVICE_ROLE_KEY", ""))
    raise ValueError(f"Unknown RESUMEDB_BACKEND: {backend!r}")


def get_store() -> DataStore:
    """The store for the current Flask app."""
    return current_app.extensions["resumedb_store"]
