"""Data model shared by every backend.

These plain dataclasses are the only shapes the rest of the app sees.
Backends (mock, Supabase) convert to/from them; views and services never
touch storage-specific objects.
"""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import List, Optional, Tuple


def new_id() -> str:
    return uuid.uuid4().hex


def utc_now(timespec: str = "seconds") -> str:
    return datetime.now(timezone.utc).isoformat(timespec=timespec)


class Role(str, Enum):
    UPLOADER = "uploader"    # can upload their own resume
    RECRUITER = "recruiter"  # can search the library and run job matching
    ADMIN = "admin"          # recruiter + manage people and roles

    @classmethod
    def parse(cls, value: str) -> "Role":
        try:
            return cls(value)
        except ValueError as exc:
            raise ValueError(f"Unknown role: {value!r}") from exc


def name_key(name: str) -> str:
    """One candidate's name as typed: capitals and spacing aside."""
    return " ".join(name.casefold().split())


def email_key(email: str) -> str:
    """The one rule for "the same email address": letter case and outer spaces don't matter, everything else does.
    Not casefold(), which also makes different addresses equal ("strasse@" and "straße@") and could merge two people."""
    return email.strip().lower()


@dataclass
class Person:
    """Someone known to the system (candidate, recruiter or admin)."""
    name: str
    email: str
    role: Role = Role.UPLOADER
    id: str = field(default_factory=new_id)
    created_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["role"] = self.role.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Person":
        d = dict(d)
        d["role"] = Role.parse(d.get("role", Role.UPLOADER.value))
        return cls(**d)


@dataclass
class Resume:
    """One resume in the library.

    `text` is the full extracted plain text and is what search and matching
    operate on. Identity fields (name/email/phone/location) are stored
    separately so matching can ignore them.
    """
    candidate_name: str
    text: str
    email: str = ""
    phone: str = ""
    location: str = ""
    headline: str = ""                     # e.g. "Senior Data Engineer"
    skills: List[str] = field(default_factory=list)
    years_experience: Optional[float] = None
    person_id: Optional[str] = None        # link to Person who uploaded it
    filename: str = ""                     # original file name, if uploaded
    file_type: str = ""                    # "pdf" | "docx" | "text"
    source: str = "upload"                 # "upload" | "sample"
    id: str = field(default_factory=new_id)
    # Microseconds: one batch can store two versions within a second, and the later one must sort as newer.
    uploaded_at: str = field(default_factory=lambda: utc_now("microseconds"))

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Resume":
        return cls(**d)


# Library sort orders. "" is the default: names that contain the words first, then most keyword hits, then newest.
SORTS = ("", "newest", "oldest", "name", "most_experience", "least_experience")


@dataclass(frozen=True)
class ResumeFilters:
    """Library filters. All of them must hold; an empty one is not applied."""
    title: str = ""                              # part of the headline, any letter case
    location: str = ""                           # part of the location, any letter case
    skills: Tuple[Tuple[str, ...], ...] = ()     # each entry: accepted spellings of one required skill
    min_years: Optional[float] = None            # a resume with unknown experience fails either limit
    max_years: Optional[float] = None
    tags: Tuple[str, ...] = ()                   # every one of these, any letter case


@dataclass
class Note:
    """A recruiter's note on one resume. Like tags, notes are deliberately not part of `Resume`: matching
    engines are given data built from `Resume`, so notes and tags can't reach them.

    `author` and `updated_by` are verified user ids, or "" in preview mode, where nobody is signed in."""
    resume_id: str
    body: str
    author: str = ""
    updated_by: str = ""
    id: str = field(default_factory=new_id)
    created_at: str = field(default_factory=lambda: utc_now("microseconds"))
    updated_at: str = ""                         # "" until the note is edited

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Note":
        return cls(**d)


@dataclass
class Shortlist:
    """A named list of resumes, shared by all recruiters and admins. Kept apart from `Resume` for the same
    reason as notes and tags: matching engines never see it."""
    name: str
    resume_ids: List[str] = field(default_factory=list)      # in the order they were added
    id: str = field(default_factory=new_id)
    created_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Shortlist":
        return cls(**d)


@dataclass
class SavedJob:
    """A job description kept for matching again, shared by all recruiters and admins."""
    title: str
    description: str
    created_by: str = ""                         # verified user id, or "" in preview mode (as in Note)
    id: str = field(default_factory=new_id)
    created_at: str = field(default_factory=lambda: utc_now("microseconds"))
    updated_at: str = ""                         # "" until the job is edited

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "SavedJob":
        return cls(**d)


@dataclass
class SavedCandidate:
    """One ranked candidate in a saved result. Names are never copied: they are looked up while the resume
    exists. Deleting the resume leaves only the rank and score (see `forget`)."""
    rank: int
    display_score: str                           # as shown at the time, e.g. "72.5"
    meter_value: float
    resume_id: str = ""                          # "" once the resume is deleted
    group: str = ""                              # scores are only comparable within a group (ScoreTier)
    group_note: str = ""
    score_kind: str = ""
    source: str = ""
    source_label: str = ""                       # stays after a delete, so never an engine's own words
    note: str = ""
    met: List[dict] = field(default_factory=list)       # {requirement, detail, importance, partial}; detail is "" unless scored by the rules
    missing: List[dict] = field(default_factory=list)

    def forget(self) -> None:
        """Drop everything that came from the resume. The explanations quote it."""
        self.resume_id, self.note, self.met, self.missing = "", "", [], []


@dataclass
class SavedMatch:
    """A matching result a recruiter chose to keep: a snapshot that is never recalculated."""
    title: str                                   # the job's title at the time
    job_text: str = ""                           # the text as matched, contact details removed; "" if not kept
    job_id: str = ""                             # SavedJob it was run from; "" if none, or once that is deleted
    engine_id: str = ""
    engine_label: str = ""
    engine_version: str = ""
    method: str = ""                             # e.g. "Rule-based"
    notes: List[str] = field(default_factory=list)      # how the run went, e.g. why AI wasn't used
    criteria: List[dict] = field(default_factory=list)  # {label, importance, weight}
    considered: int = 0                          # resumes in the library then
    held_back: int = 0                           # resumes listed apart by the privacy check
    candidates: List[SavedCandidate] = field(default_factory=list)
    saved_by: str = ""                           # verified user id, or "" in preview mode
    id: str = field(default_factory=new_id)
    matched_at: str = field(default_factory=lambda: utc_now("microseconds"))
    saved_at: str = ""                           # set by the store

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "SavedMatch":
        return cls(**{**d, "candidates": [SavedCandidate(**c) for c in d["candidates"]]})


# A recruiter's opinion of one ranked candidate, stored as the key and shown as the label.
ASSESSMENTS = {"appropriate": "Appropriate match", "overrated": "Overrated", "underrated": "Underrated", "uncertain": "Uncertain"}


@dataclass
class Feedback:
    """The one assessment recruiters share about a candidate in a saved result. Kept apart from SavedMatch, which
    never changes, and from everything matching reads. There is no free text on purpose: it could name someone."""
    match_id: str
    rank: int                                    # which candidate of that result
    assessment: str = ""                         # a key of ASSESSMENTS, or "" once it is removed
    revision: int = 0                            # goes up with every change, also a removal; 0 = never given
    updated_by: str = ""                         # verified user id, or "" in preview mode
    updated_at: str = ""

    @property
    def label(self) -> str:
        return ASSESSMENTS.get(self.assessment, "")

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Feedback":
        return cls(**d)


@dataclass
class StoredFile:
    """An original uploaded file (PDF/DOCX bytes)."""
    filename: str
    content_type: str
    data: bytes
