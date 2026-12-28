"""The single data-access interface for the whole app.

Every read or write of people, resumes or files goes through a `DataStore`.
To move to Supabase, implement this class in `supabase_store.py` and set
RESUMEDB_BACKEND=supabase. Nothing else in the app should need to change.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Dict, List, Optional, Tuple

from .models import Feedback, Note, Person, Resume, ResumeFilters, Role, SavedJob, SavedMatch, Shortlist, StoredFile


class LastAdminError(ValueError):
    """The change would leave the system without an admin."""


class DuplicateFile(ValueError):
    """The same file, byte for byte, is already stored."""


class ResultDeleted(ValueError):
    """This matching result was saved and then deleted, so it can't be saved again."""


class FeedbackChanged(ValueError):
    """Someone changed or removed this feedback after the page that sent the change was opened."""


class EditedMeanwhile(ValueError):
    """Someone saved another text after the page that sent this one was opened."""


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
    def get_resumes(self, resume_ids: List[str]) -> List[Resume]:
        """The resumes with these ids, in the order given. Ids that don't exist are left out."""

    @abstractmethod
    def get_resumes_named(self, names: List[str]) -> List[Resume]:
        """Every resume whose candidate has one of these names (compared by name_key), oldest first."""

    @abstractmethod
    def count_resumes(self, query: str = "", filters: Optional[ResumeFilters] = None) -> int:
        """How many resumes match `query` and `filters` (all of them if both are empty). Same
        matching as search_resumes, so counts and pages always agree."""

    @abstractmethod
    def search_resumes(self, query: str, limit: int = 50, offset: int = 0,
                       filters: Optional[ResumeFilters] = None, sort: str = "") -> List[Resume]:
        """Keyword search over name, headline, skills and text.
        All query words must appear as whole words, in any letter case and with or without accents
        (search_form() in app/services/letters.py). Empty query returns everything. `filters` narrow the result further (see ResumeFilters).
        Results are ordered by how many of the words are in the name, then by number of hits, or by `sort` (one of models.SORTS; unknown experience
        always comes last), then newest first, then id, so the order is total and stable: paging with
        limit/offset reaches every match exactly once."""

    @abstractmethod
    def search_page(self, query: str, page: int, page_size: int, filters: Optional[ResumeFilters] = None,
                    sort: str = "") -> Tuple[List[Resume], int, int]:
        """(rows, total matches, page number) for one page of search_resumes, all from one snapshot so they
        agree while others change the data. A page out of range becomes the nearest one that exists."""

    @abstractmethod
    def add_resume(self, resume: Resume, file: Optional[StoredFile] = None) -> Resume:
        """Store a resume and, optionally, its original file."""

    @abstractmethod
    def add_upload(self, resume: Resume, file: StoredFile, unique_file: bool = False,
                   headline_typed: bool = True) -> Resume:
        """Store an uploaded resume and its file, linked to the person with its email. That person is created
        if there is none; an existing one is never changed. Raises DuplicateFile if a record with the same
        bytes has the same details too (is_same_upload), and with `unique_file` whatever its details are. With
        `headline_typed` false the headline was read from the file and is not one of the details (is_version_of). All of it is one atomic step: on any error nothing is stored, and
        nothing that another upload stored or uses is touched."""

    @abstractmethod
    def file_hash(self, resume_id: str) -> str:
        """SHA-256 (hex) of the stored file, or "" if there is none."""

    @abstractmethod
    def resumes_with_file(self, sha256: str) -> List[Resume]:
        """Resumes whose stored file has this SHA-256, newest first. None for ""."""

    @abstractmethod
    def delete_resume(self, resume_id: str) -> None:
        """Delete a resume with its file, tags, notes and shortlist memberships, what saved results say
        about it (SavedCandidate.forget) and the feedback on it there. Raises NotFound."""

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

    # ---- Tags -----------------------------------------------------------
    # A tag exists while at least one resume has it. Names are compared ignoring letter case; callers
    # clean them first (validation.clean_label).
    @abstractmethod
    def list_tags(self) -> List[str]:
        """Every tag in use, once each, in alphabetical order."""

    @abstractmethod
    def get_tags(self, resume_ids: List[str]) -> Dict[str, List[str]]:
        """resume id -> its tags in alphabetical order, for each id given."""

    @abstractmethod
    def add_tag(self, resume_id: str, tag: str) -> str:
        """Tag a resume. A tag already used elsewhere keeps its existing spelling, which is returned.
        Raises NotFound, or ValueError if the resume has this tag already or has MAX_TAGS tags."""

    @abstractmethod
    def remove_tag(self, resume_id: str, tag: str) -> None:
        """Take a tag off a resume. Raises NotFound if it doesn't have it."""

    # ---- Notes ----------------------------------------------------------
    @abstractmethod
    def list_notes(self, resume_id: str) -> List[Note]:
        """A resume's notes, newest first."""

    @abstractmethod
    def add_note(self, resume_id: str, body: str, author: str = "") -> Note:
        """Raises NotFound if the resume doesn't exist."""

    @abstractmethod
    def update_note(self, resume_id: str, note_id: str, body: str, updated_by: str = "", seen: Optional[str] = None) -> Note:
        """Replace a note's text and set updated_at. The author and created_at never change. `seen` is the updated_at
        of the version that was edited: if the note has another one by now, raises EditedMeanwhile and changes nothing,
        unless it already says the same. None: replace whatever is there. One atomic step. Raises NotFound, also when the note belongs to another resume."""

    @abstractmethod
    def delete_note(self, resume_id: str, note_id: str) -> None:
        """Raises NotFound, also when the note belongs to another resume."""

    # ---- Shortlists -----------------------------------------------------
    # Names are unique ignoring letter case; callers clean them first (validation.clean_label).
    @abstractmethod
    def list_shortlists(self) -> List[Shortlist]:
        """Every shortlist, in alphabetical order."""

    @abstractmethod
    def get_shortlist(self, shortlist_id: str) -> Shortlist:
        """Raises NotFound."""

    @abstractmethod
    def add_shortlist(self, name: str) -> Shortlist:
        """Raises ValueError if the name is taken."""

    @abstractmethod
    def rename_shortlist(self, shortlist_id: str, name: str) -> None:
        """Raises NotFound, or ValueError if another shortlist has the name."""

    @abstractmethod
    def delete_shortlist(self, shortlist_id: str) -> None:
        """Delete the list only; its resumes stay. Raises NotFound."""

    @abstractmethod
    def add_to_shortlist(self, shortlist_id: str, resume_id: str) -> None:
        """Raises NotFound if either doesn't exist, or ValueError if the resume is in the list already or
        the list has MAX_SHORTLIST resumes."""

    @abstractmethod
    def remove_from_shortlist(self, shortlist_id: str, resume_id: str) -> None:
        """Raises NotFound if the resume isn't in the list."""

    # ---- Saved jobs and matching history ----------------------------------
    # The two *_page methods work like search_page: every query word must appear (whole words, any letter
    # case) in the title or job text, and a page out of range becomes the nearest one that exists.
    @abstractmethod
    def job_page(self, query: str, page: int, page_size: int) -> Tuple[List[SavedJob], int, int]:
        """(jobs, total, page number), last created or edited first."""

    @abstractmethod
    def get_job(self, job_id: str) -> SavedJob:
        """Raises NotFound."""

    @abstractmethod
    def add_job(self, job: SavedJob) -> SavedJob:
        """Store a job. Titles need not be unique."""

    @abstractmethod
    def update_job(self, job_id: str, title: str, description: str, seen: Optional[str] = None) -> None:
        """Replace the title and description and set updated_at. Saved results keep the text they were
        matched with. `seen` as in update_note. Raises NotFound and EditedMeanwhile."""

    @abstractmethod
    def delete_job(self, job_id: str) -> None:
        """Delete the job only; results saved from it stay and lose the link. Raises NotFound."""

    @abstractmethod
    def saved_match_page(self, query: str, page: int, page_size: int) -> Tuple[List[SavedMatch], int, int]:
        """(saved results, total, page number), latest match first."""

    @abstractmethod
    def get_saved_match(self, match_id: str) -> SavedMatch:
        """Raises NotFound."""

    @abstractmethod
    def add_saved_match(self, match: SavedMatch) -> SavedMatch:
        """Store a result and set saved_at. One with an id that is already stored is left as it is and
        returned, so saving twice is harmless; one that was deleted raises ResultDeleted. In the same step, candidates whose resume is gone are
        forgotten and a link to a job that is gone is dropped: a delete always wins."""

    @abstractmethod
    def delete_saved_match(self, match_id: str) -> None:
        """Delete the result and its feedback for good: only its random id is remembered, so that add_saved_match can refuse a
        copy from a page that is still open. Atomic with add_saved_match. Raises NotFound."""

    # ---- Recruiter feedback on saved results --------------------------------
    @abstractmethod
    def get_feedback(self, match_id: str) -> Dict[int, Feedback]:
        """rank -> feedback on that candidate of a saved result. Removed feedback is included with an empty
        assessment, because a form needs its revision."""

    @abstractmethod
    def set_feedback(self, match_id: str, rank: int, assessment: str, revision: Optional[int], updated_by: str = "") -> Feedback:
        """Give, change or ("") remove the one feedback on a candidate. `revision` is the one the sender saw, 0 for
        none. If it is no longer the current one, raises FeedbackChanged and changes nothing, so an old page can't
        overwrite a newer opinion or bring a removed one back. Asking for what is already stored changes nothing
        and succeeds, so sending a form twice is harmless. Raises ValueError for an unknown assessment, and NotFound
        if the result, the candidate or the candidate's resume is gone. Atomic with deleting those."""

    @abstractmethod
    def history_snapshot(self) -> Tuple[List[SavedJob], List[SavedMatch], List[Feedback]]:
        """Every saved job, saved result and feedback (removed ones too), from one moment so that totals agree."""
