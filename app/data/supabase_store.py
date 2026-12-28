"""Supabase backend — NOT IMPLEMENTED, intentionally left for the client.

How to finish it: "Switching to Supabase" in README.md. The way to connect, the credentials and who may see which rows are not
decided yet (ROADMAP.md, phase 8B). The constructor's URL and key are only a placeholder for them. Each method below returns the
same dataclasses as `MockStore` (app/data/models.py): use `Person.from_dict` / `Resume.from_dict` on rows, the table columns match
the dataclass fields.

Suggested mapping:
  people            -> table `people`. "The same email" is email_key() in app/data/models.py, never SQL lower(), whose result
                       depends on the database locale: before going live, add a unique email_key column and fill it from Python
  resumes           -> table `resumes`
  original files    -> storage bucket `resumes`, path `<resume_id>/<filename>`
  file hashes       -> column `resumes.file_sha256`, set with the file (drop it and `search` from a row before
                       `Resume.from_dict`). The column is not unique on purpose
  add_upload        -> one transaction: pg_advisory_xact_lock on the email, then on the hash, duplicate check
                       (both rules of interface.py), insert the person if missing, insert the resume. If it fails, delete only this resume's own file
  search_resumes    -> Postgres full-text search on a generated tsvector column. shortcut: the column in schema.sql tells
                       accents apart; words must match as in search_form(), so fill it from that form. The filters are ordinary
                       WHERE conditions, shared with count_resumes so pages and totals agree
  search_page       -> rows and total from one statement or one repeatable-read transaction
  tags              -> table `resume_tags` (set tag_key to tag.casefold() and compare on it)
  notes             -> table `resume_notes`
  saved jobs        -> table `saved_jobs`. For both, `seen` is one more WHERE condition of the update (updated_at is not
                       distinct from it); if no row was updated, read it to tell EditedMeanwhile from NotFound
  matching history  -> tables `saved_matches`, `saved_match_candidates` and `saved_match_evidence` (the link to a
                       resume and what quotes it, deleted with it). add_saved_match is one transaction that starts with
                       insert into `saved_match_ids` on conflict do nothing. If that inserted nothing, return the
                       result with this id, or raise ResultDeleted if there is none. Otherwise lock the resumes and
                       the job it names (for key share) and insert. Deleting a result leaves its id in that table
  feedback          -> table `saved_match_feedback`, tied to `saved_match_evidence` so that it goes with the resume or
                       the result. The table can't check revisions, so every write goes through set_feedback, one
                       transaction:
                       1. Lock the evidence row (for key share). None: NotFound.
                       2. Read the feedback row (for update). No row counts as assessment '' at revision 0.
                       3. Stored assessment = the one asked for: change nothing and return it, whatever revision was
                          sent. So a repeated form is harmless, and removing what was never given stores nothing.
                       4. The revision sent is not the stored one (a missing or invalid one never is): FeedbackChanged.
                          So a first row needs revision 0 to be sent.
                       5. No row: insert at revision 1, on conflict do nothing; if nothing was inserted, another first
                          answer won, so go back to 2. A row: update it to exactly the stored revision + 1.
                       An answer sets updated_at = now() and updated_by. A removal is an update, never a delete:
                       assessment '', updated_by '' and updated_at null, and the revision still goes up
  history_snapshot  -> one repeatable-read transaction; the analytics page needs no job or resume text, so leave
                       `description`, `job_text`, `met` and `missing` empty
  shortlists        -> tables `shortlists` (set name_key to name.casefold()) and `shortlist_members`
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from .interface import DataStore
from .models import Feedback, Note, Person, Resume, ResumeFilters, Role, SavedJob, SavedMatch, Shortlist, StoredFile

_MSG = "Supabase backend is not implemented yet. See app/data/supabase_store.py."


class SupabaseStore(DataStore):
    def __init__(self, url: str, key: str):
        if not url or not key:
            raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set.")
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

    def get_resumes(self, resume_ids: List[str]) -> List[Resume]:
        raise NotImplementedError(_MSG)

    def get_resumes_named(self, names: List[str]) -> List[Resume]:
        raise NotImplementedError(_MSG)

    def count_resumes(self, query: str = "", filters: Optional[ResumeFilters] = None) -> int:
        raise NotImplementedError(_MSG)

    def search_resumes(self, query: str, limit: int = 50, offset: int = 0,
                       filters: Optional[ResumeFilters] = None, sort: str = "") -> List[Resume]:
        raise NotImplementedError(_MSG)

    def search_page(self, query: str, page: int, page_size: int, filters: Optional[ResumeFilters] = None,
                    sort: str = "") -> Tuple[List[Resume], int, int]:
        raise NotImplementedError(_MSG)

    def add_resume(self, resume: Resume, file: Optional[StoredFile] = None) -> Resume:
        raise NotImplementedError(_MSG)

    def add_upload(self, resume: Resume, file: StoredFile, unique_file: bool = False,
                   headline_typed: bool = True) -> Resume:
        raise NotImplementedError(_MSG)

    def file_hash(self, resume_id: str) -> str:
        raise NotImplementedError(_MSG)

    def resumes_with_file(self, sha256: str) -> List[Resume]:
        raise NotImplementedError(_MSG)

    def delete_resume(self, resume_id: str) -> None:
        raise NotImplementedError(_MSG)

    def get_resume_file(self, resume_id: str) -> Optional[StoredFile]:
        raise NotImplementedError(_MSG)

    def set_resume_file(self, resume_id: str, file: StoredFile) -> None:
        raise NotImplementedError(_MSG)

    def get_resume_file_info(self, resume_id: str):
        raise NotImplementedError(_MSG)

    def list_tags(self) -> List[str]:
        raise NotImplementedError(_MSG)

    def get_tags(self, resume_ids: List[str]) -> Dict[str, List[str]]:
        raise NotImplementedError(_MSG)

    def add_tag(self, resume_id: str, tag: str) -> str:
        raise NotImplementedError(_MSG)

    def remove_tag(self, resume_id: str, tag: str) -> None:
        raise NotImplementedError(_MSG)

    def list_notes(self, resume_id: str) -> List[Note]:
        raise NotImplementedError(_MSG)

    def add_note(self, resume_id: str, body: str, author: str = "") -> Note:
        raise NotImplementedError(_MSG)

    def update_note(self, resume_id: str, note_id: str, body: str, updated_by: str = "", seen: Optional[str] = None) -> Note:
        raise NotImplementedError(_MSG)

    def delete_note(self, resume_id: str, note_id: str) -> None:
        raise NotImplementedError(_MSG)

    def list_shortlists(self) -> List[Shortlist]:
        raise NotImplementedError(_MSG)

    def get_shortlist(self, shortlist_id: str) -> Shortlist:
        raise NotImplementedError(_MSG)

    def add_shortlist(self, name: str) -> Shortlist:
        raise NotImplementedError(_MSG)

    def rename_shortlist(self, shortlist_id: str, name: str) -> None:
        raise NotImplementedError(_MSG)

    def delete_shortlist(self, shortlist_id: str) -> None:
        raise NotImplementedError(_MSG)

    def add_to_shortlist(self, shortlist_id: str, resume_id: str) -> None:
        raise NotImplementedError(_MSG)

    def remove_from_shortlist(self, shortlist_id: str, resume_id: str) -> None:
        raise NotImplementedError(_MSG)

    def job_page(self, query: str, page: int, page_size: int) -> Tuple[List[SavedJob], int, int]:
        raise NotImplementedError(_MSG)

    def get_job(self, job_id: str) -> SavedJob:
        raise NotImplementedError(_MSG)

    def add_job(self, job: SavedJob) -> SavedJob:
        raise NotImplementedError(_MSG)

    def update_job(self, job_id: str, title: str, description: str, seen: Optional[str] = None) -> None:
        raise NotImplementedError(_MSG)

    def delete_job(self, job_id: str) -> None:
        raise NotImplementedError(_MSG)

    def saved_match_page(self, query: str, page: int, page_size: int) -> Tuple[List[SavedMatch], int, int]:
        raise NotImplementedError(_MSG)

    def get_saved_match(self, match_id: str) -> SavedMatch:
        raise NotImplementedError(_MSG)

    def add_saved_match(self, match: SavedMatch) -> SavedMatch:
        raise NotImplementedError(_MSG)

    def delete_saved_match(self, match_id: str) -> None:
        raise NotImplementedError(_MSG)

    def get_feedback(self, match_id: str) -> Dict[int, Feedback]:
        raise NotImplementedError(_MSG)

    def set_feedback(self, match_id: str, rank: int, assessment: str, revision: Optional[int], updated_by: str = "") -> Feedback:
        raise NotImplementedError(_MSG)

    def history_snapshot(self) -> Tuple[List[SavedJob], List[SavedMatch], List[Feedback]]:
        raise NotImplementedError(_MSG)
