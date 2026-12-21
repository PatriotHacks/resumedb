"""The single data-access interface for the whole app.

Every read or write of people, resumes or files goes through a `DataStore`.
To move to Supabase, implement this class in `supabase_store.py` and set
RESUMEDB_BACKEND=supabase. Nothing else in the app should need to change.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import List, Optional, Tuple

from .models import Person, Resume, Role, StoredFile


class LastAdminError(ValueError):
    """The change would leave the system without an admin."""


class NotFound(LookupError):
    """Raised when a requested record does not exist."""


class DataStore(ABC):
    # ---- People -------------------------------------------------------
    @abstractmethod
    def list_people(self) -> List[Person]:
        """All people, newest first."""

    @abstractmethod
    def get_person(self, person_id: str) -> Person:
        """Raises NotFound."""

    @abstractmethod
    def find_person_by_email(self, email: str) -> Optional[Person]:
        """Case-insensitive lookup; None if absent."""

    @abstractmethod
    def add_person(self, name: str, email: str, role: Role = Role.UPLOADER) -> Person:
        """Create a person. Raises ValueError if the email already exists."""

    @abstractmethod
    def set_role(self, person_id: str, role: Role) -> Person:
        """Change a person's role. Raises NotFound, or LastAdminError (atomically, in the same
        transaction as the change) if it would demote the only admin."""

    @abstractmethod
    def remove_person(self, person_id: str) -> None:
        """Delete a person. Their resumes stay but lose the person link.
        Raises NotFound, or LastAdminError (atomically) if they are the only admin."""

    # ---- Resumes ------------------------------------------------------
    @abstractmethod
    def list_resumes(self) -> List[Resume]:
        """All resumes, newest first."""

    @abstractmethod
    def get_resume(self, resume_id: str) -> Resume:
        """Raises NotFound."""

    @abstractmethod
    def count_resumes(self, query: str = "") -> int:
        """How many resumes match `query` (all of them for an empty query). Same
        matching as search_resumes, so counts and pages always agree."""

    @abstractmethod
    def search_resumes(self, query: str, limit: int = 50, offset: int = 0) -> List[Resume]:
        """Keyword search over name, headline, skills and text.
        All query words must appear as whole words (case-insensitive). Empty query returns
        everything. Results are ordered by number of hits, then newest first, then id, so the order
        is total and stable: paging with limit/offset reaches every match exactly once."""

    @abstractmethod
    def add_resume(self, resume: Resume, file: Optional[StoredFile] = None) -> Resume:
        """Store a resume and, optionally, its original file."""

    @abstractmethod
    def delete_resume(self, resume_id: str) -> None:
        """Delete a resume and its file. Raises NotFound."""

    @abstractmethod
    def get_resume_file(self, resume_id: str) -> Optional[StoredFile]:
        """Original uploaded file, exactly as submitted, or None if there isn't one."""

    @abstractmethod
    def get_resume_file_info(self, resume_id: str) -> Optional[Tuple[str, str]]:
        """(filename, content_type) of the stored file without loading its bytes, or None.
        Pages that only need to know a file exists must use this, not get_resume_file."""

    @abstractmethod
    def set_resume_file(self, resume_id: str, file: StoredFile) -> None:
        """Attach (or replace) the stored file for an existing resume. Raises NotFound.
        Used to give built-in sample resumes a generated PDF."""
