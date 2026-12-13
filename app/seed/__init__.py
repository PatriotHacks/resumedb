"""Seed a store with fake sample data (works with any DataStore)."""
from __future__ import annotations

import re

from app.data.interface import DataStore
from app.data.models import Resume, Role, StoredFile

from .fake_pdf import make_pdf
from .sample_resumes import SAMPLE_PEOPLE, SAMPLE_RESUMES


def sample_pdf(resume: Resume) -> StoredFile:
    """A generated FAKE PDF for a built-in sample candidate (never for uploads)."""
    slug = re.sub(r"[^a-z0-9]+", "-", resume.candidate_name.lower()).strip("-") or "sample"
    return StoredFile(f"{slug}-sample-resume.pdf", "application/pdf",
                      make_pdf(resume.text, title=f"{resume.candidate_name} (sample)"))


def seed_store(store: DataStore) -> None:
    for name, email, role in SAMPLE_PEOPLE:
        if not store.find_person_by_email(email):
            store.add_person(name, email, Role.parse(role))
    for data in SAMPLE_RESUMES:
        person = store.find_person_by_email(data["email"]) or store.add_person(
            data["candidate_name"], data["email"], Role.UPLOADER)
        resume = Resume(person_id=person.id, source="sample", file_type="pdf", **data)
        store.add_resume(resume, sample_pdf(resume))


def backfill_sample_files(store: DataStore) -> int:
    """Give sample candidates seeded before PDFs existed a generated PDF.

    Only touches resumes with source == "sample" that have no file; uploaded
    resumes are never changed. Returns how many files were added."""
    added = 0
    for resume in store.list_resumes():
        if resume.source == "sample" and store.get_resume_file(resume.id) is None:
            store.set_resume_file(resume.id, sample_pdf(resume))
            added += 1
    return added
