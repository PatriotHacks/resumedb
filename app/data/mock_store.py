"""Local mock backend: one JSON file plus a folder of uploaded files.

Good for development and demos. Not for production: no concurrency beyond a
process-local lock, no encryption, no access control.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
from typing import List, Optional

from .interface import DataStore, NotFound
from .models import Person, Resume, Role, StoredFile


class MockStore(DataStore):
    def __init__(self, data_dir: str, seed: bool = True):
        self.data_dir = data_dir
        self.db_path = os.path.join(data_dir, "mockdb.json")
        self.files_dir = os.path.join(data_dir, "files")
        self._lock = threading.RLock()
        os.makedirs(self.files_dir, exist_ok=True)
        if not os.path.exists(self.db_path):
            self._write({"people": [], "resumes": []})
            if seed:
                from app.seed import seed_store
                seed_store(self)

    # ---- storage helpers ------------------------------------------------
    def _read(self) -> dict:
        with self._lock, open(self.db_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _write(self, db: dict) -> None:
        with self._lock:
            tmp = self.db_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(db, f, indent=2)
            os.replace(tmp, self.db_path)

    # ---- people ---------------------------------------------------------
    def list_people(self) -> List[Person]:
        people = [Person.from_dict(p) for p in self._read()["people"]]
        return sorted(people, key=lambda p: p.created_at, reverse=True)

    def get_person(self, person_id: str) -> Person:
        for p in self._read()["people"]:
            if p["id"] == person_id:
                return Person.from_dict(p)
        raise NotFound(f"person {person_id}")

    def find_person_by_email(self, email: str) -> Optional[Person]:
        email = email.strip().lower()
        for p in self._read()["people"]:
            if p["email"].lower() == email:
                return Person.from_dict(p)
        return None

    def add_person(self, name: str, email: str, role: Role = Role.UPLOADER) -> Person:
        name, email = name.strip(), email.strip()
        if not name or not email:
            raise ValueError("Name and email are required.")
        with self._lock:
            if self.find_person_by_email(email):
                raise ValueError(f"A person with email {email} already exists.")
            person = Person(name=name, email=email, role=role)
            db = self._read()
            db["people"].append(person.to_dict())
            self._write(db)
            return person

    def set_role(self, person_id: str, role: Role) -> Person:
        with self._lock:
            db = self._read()
            for p in db["people"]:
                if p["id"] == person_id:
                    p["role"] = role.value
                    self._write(db)
                    return Person.from_dict(p)
        raise NotFound(f"person {person_id}")

    def remove_person(self, person_id: str) -> None:
        with self._lock:
            db = self._read()
            before = len(db["people"])
            db["people"] = [p for p in db["people"] if p["id"] != person_id]
            if len(db["people"]) == before:
                raise NotFound(f"person {person_id}")
            for r in db["resumes"]:
                if r.get("person_id") == person_id:
                    r["person_id"] = None
            self._write(db)

    # ---- resumes --------------------------------------------------------
    def list_resumes(self) -> List[Resume]:
        resumes = [Resume.from_dict(r) for r in self._read()["resumes"]]
        return sorted(resumes, key=lambda r: r.uploaded_at, reverse=True)

    def get_resume(self, resume_id: str) -> Resume:
        for r in self._read()["resumes"]:
            if r["id"] == resume_id:
                return Resume.from_dict(r)
        raise NotFound(f"resume {resume_id}")

    def search_resumes(self, query: str, limit: int = 50) -> List[Resume]:
        resumes = self.list_resumes()
        words = [w for w in re.split(r"\s+", query.lower().strip()) if w]
        if not words:
            return resumes[:limit]
        # Whole-word match so short terms like "go", "r" or "c++" don't hit
        # inside other words ("google", "react").
        patterns = [re.compile(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])") for w in words]
        scored = []
        for r in resumes:
            hay = " ".join([r.candidate_name, r.headline, " ".join(r.skills), r.text]).lower()
            hits = [len(p.findall(hay)) for p in patterns]
            if all(hits):
                scored.append((sum(hits), r))
        # stable sort keeps newest-first among equal scores
        scored.sort(key=lambda t: t[0], reverse=True)
        return [r for _, r in scored[:limit]]

    def _write_file(self, resume_id: str, file: StoredFile) -> str:
        """Save the bytes exactly as given; returns the stored filename."""
        folder = os.path.join(self.files_dir, resume_id)
        os.makedirs(folder, exist_ok=True)
        safe = os.path.basename(file.filename) or "resume"
        if safe == "meta.json":
            safe = "resume-meta.json"
        with open(os.path.join(folder, safe), "wb") as f:
            f.write(file.data)
        with open(os.path.join(folder, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"filename": safe, "content_type": file.content_type}, f)
        return safe

    def add_resume(self, resume: Resume, file: Optional[StoredFile] = None) -> Resume:
        with self._lock:
            if file is not None:
                safe = self._write_file(resume.id, file)
                resume.filename = resume.filename or safe
            db = self._read()
            db["resumes"].append(resume.to_dict())
            self._write(db)
            return resume

    def delete_resume(self, resume_id: str) -> None:
        with self._lock:
            db = self._read()
            before = len(db["resumes"])
            db["resumes"] = [r for r in db["resumes"] if r["id"] != resume_id]
            if len(db["resumes"]) == before:
                raise NotFound(f"resume {resume_id}")
            self._write(db)
            shutil.rmtree(os.path.join(self.files_dir, resume_id), ignore_errors=True)

    def get_resume_file(self, resume_id: str) -> Optional[StoredFile]:
        folder = os.path.join(self.files_dir, resume_id)
        meta_path = os.path.join(folder, "meta.json")
        if not os.path.exists(meta_path):
            return None
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
        with open(os.path.join(folder, meta["filename"]), "rb") as f:
            data = f.read()
        return StoredFile(filename=meta["filename"], content_type=meta["content_type"], data=data)

    def set_resume_file(self, resume_id: str, file: StoredFile) -> None:
        with self._lock:
            db = self._read()
            for r in db["resumes"]:
                if r["id"] == resume_id:
                    break
            else:
                raise NotFound(f"resume {resume_id}")
            old = self.get_resume_file(resume_id)
            safe = self._write_file(resume_id, file)
            if old is not None and old.filename != safe:
                try:
                    os.remove(os.path.join(self.files_dir, resume_id, old.filename))
                except OSError:
                    pass
            r["filename"] = safe
            self._write(db)
