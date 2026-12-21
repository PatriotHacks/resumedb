"""Supabase backend — NOT IMPLEMENTED, intentionally left for the client.

How to finish it:
  1. Create the tables and storage bucket in `supabase/schema.sql`.
  2. `pip install supabase` and add it to requirements.txt.
  3. Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in the server environment
     (never in the browser, never in git).
  4. Fill in each method below so it returns the same dataclasses as
     `MockStore` (see app/data/models.py). Use `Person.from_dict` /
     `Resume.from_dict` on rows; table columns match the dataclass fields.
  5. Run the test suite with RESUMEDB_BACKEND=supabase against a test project.
  6. Set RESUMEDB_BACKEND=supabase.

Suggested mapping:
  people            -> table `people`
  resumes           -> table `resumes`
  original files    -> storage bucket `resumes`, path `<resume_id>/<filename>`
  search_resumes    -> Postgres full-text search on a generated tsvector column
"""
from __future__ import annotations

from typing import List, Optional

from .interface import DataStore
from .models import Person, Resume, Role, StoredFile

_MSG = "Supabase backend is not implemented yet. See app/data/supabase_store.py."


class SupabaseStore(DataStore):
    def __init__(self, url: str, key: str):
        if not url or not key:
            raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set.")
        # from supabase import create_client
        # self.client = create_client(url, key)
        raise NotImplementedError(_MSG)

    def list_people(self) -> List[Person]:
        raise NotImplementedError(_MSG)

    def get_person(self, person_id: str) -> Person:
        raise NotImplementedError(_MSG)

    def find_person_by_email(self, email: str) -> Optional[Person]:
        raise NotImplementedError(_MSG)

    def add_person(self, name: str, email: str, role: Role = Role.UPLOADER) -> Person:
        raise NotImplementedError(_MSG)

    def set_role(self, person_id: str, role: Role) -> Person:
        raise NotImplementedError(_MSG)

    def remove_person(self, person_id: str) -> None:
        raise NotImplementedError(_MSG)

    def list_resumes(self) -> List[Resume]:
        raise NotImplementedError(_MSG)

    def get_resume(self, resume_id: str) -> Resume:
        raise NotImplementedError(_MSG)

    def count_resumes(self, query: str = "") -> int:
        raise NotImplementedError(_MSG)

    def search_resumes(self, query: str, limit: int = 50, offset: int = 0) -> List[Resume]:
        raise NotImplementedError(_MSG)

    def add_resume(self, resume: Resume, file: Optional[StoredFile] = None) -> Resume:
        raise NotImplementedError(_MSG)

    def delete_resume(self, resume_id: str) -> None:
        raise NotImplementedError(_MSG)

    def get_resume_file(self, resume_id: str) -> Optional[StoredFile]:
        raise NotImplementedError(_MSG)

    def set_resume_file(self, resume_id: str, file: StoredFile) -> None:
        raise NotImplementedError(_MSG)

    def get_resume_file_info(self, resume_id: str):
        raise NotImplementedError(_MSG)
