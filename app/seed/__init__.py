"""Seed a store with fake sample data (works with any DataStore)."""
from __future__ import annotations

from app.data.interface import DataStore
from app.data.models import Resume, Role

from .sample_resumes import SAMPLE_PEOPLE, SAMPLE_RESUMES


def seed_store(store: DataStore) -> None:
    for name, email, role in SAMPLE_PEOPLE:
        if not store.find_person_by_email(email):
            store.add_person(name, email, Role.parse(role))
    for data in SAMPLE_RESUMES:
        person = store.find_person_by_email(data["email"]) or store.add_person(
            data["candidate_name"], data["email"], Role.UPLOADER)
        store.add_resume(Resume(person_id=person.id, source="sample", file_type="text", **data))
