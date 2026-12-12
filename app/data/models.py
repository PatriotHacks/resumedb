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
from typing import List, Optional


def new_id() -> str:
    return uuid.uuid4().hex


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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
    uploaded_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Resume":
        return cls(**d)


@dataclass
class StoredFile:
    """An original uploaded file (PDF/DOCX bytes)."""
    filename: str
    content_type: str
    data: bytes
