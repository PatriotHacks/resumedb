"""Local mock backend: one JSON file plus a folder of uploaded files.

Good for development and demos. Not for production: no concurrency beyond a
process-local lock, no encryption, no access control.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
from dataclasses import asdict
from typing import Dict, List, Optional, Tuple

from app.services.duplicates import is_same_upload, is_version_of
from app.services.letters import search_form
from app.validation import MAX_SHORTLIST, MAX_TAGS, valid_unicode

from .interface import DataStore, DuplicateFile, EditedMeanwhile, FeedbackChanged, LastAdminError, NotFound, ResultDeleted
from .models import (ASSESSMENTS, Feedback, Note, Person, Resume, ResumeFilters, Role, SavedCandidate, SavedJob, SavedMatch, Shortlist, StoredFile,
                     utc_now, email_key, name_key)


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
        self._repair_text()
        self.purge_orphans()
        self._hash_older_files()

    # ---- storage helpers ------------------------------------------------
    def _read(self) -> dict:
        with self._lock, open(self.db_path, "r", encoding="utf-8") as f:
            db = json.load(f)
        db.setdefault("resume_tags", [])                 # files written before these existed
        db.setdefault("resume_notes", [])
        db.setdefault("shortlists", [])
        db.setdefault("saved_jobs", [])
        db.setdefault("saved_matches", [])
        db.setdefault("deleted_matches", [])             # ids only
        db.setdefault("match_feedback", [])
        db.setdefault("file_hashes", {})                 # resume id -> SHA-256; apart from the resume, like tags
        return db

    def _write(self, db: dict) -> None:
        with self._lock:
            tmp = self.db_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(db, f, indent=2)
            os.replace(tmp, self.db_path)

    def _repair_text(self) -> None:
        """Mend text stored before extraction replaced lone surrogates: one such record broke every page that
        listed it. Runs at startup, so it needs no page to work; does nothing once all is well."""
        with self._lock:
            stored = json.dumps(self._read(), ensure_ascii=False)
            mended = valid_unicode(stored)
            if mended != stored:
                self._write(json.loads(mended))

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
        key = email_key(email)
        for p in self._read()["people"]:
            if email_key(p["email"]) == key:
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

    @staticmethod
    def _admins(db: dict) -> int:
        return sum(1 for p in db["people"] if p["role"] == Role.ADMIN.value)

    def set_role(self, person_id: str, role: Role) -> Person:
        with self._lock:
            db = self._read()
            for p in db["people"]:
                if p["id"] == person_id:
                    if p["role"] == Role.ADMIN.value and role != Role.ADMIN and self._admins(db) <= 1:
                        raise LastAdminError("the last admin can't be demoted")
                    p["role"] = role.value
                    self._write(db)
                    return Person.from_dict(p)
        raise NotFound(f"person {person_id}")

    def remove_person(self, person_id: str) -> None:
        with self._lock:
            db = self._read()
            before = len(db["people"])
            target = next((p for p in db["people"] if p["id"] == person_id), None)
            if target and target["role"] == Role.ADMIN.value and self._admins(db) <= 1:
                raise LastAdminError("the last admin can't be removed")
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
        return sorted(resumes, key=lambda r: (r.uploaded_at, r.id), reverse=True)

    def get_resume(self, resume_id: str) -> Resume:
        for r in self._read()["resumes"]:
            if r["id"] == resume_id:
                return Resume.from_dict(r)
        raise NotFound(f"resume {resume_id}")

    @staticmethod
    def _word_patterns(query: str) -> List[re.Pattern]:
        """One pattern per query word, for a text in search_form(), so accents don't matter. Whole words only, so short terms like "go", "r" or
        "c++" don't hit inside other words ("google", "react")."""
        return [re.compile(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])") for w in search_form(query).split()]

    @staticmethod
    def _page(found: list, page: int, page_size: int) -> tuple:
        page = min(max(1, page), max(1, -(-len(found) // page_size)))
        return found[(page - 1) * page_size:page * page_size], len(found), page

    def _filtered(self, resumes: List[Resume], f: ResumeFilters) -> List[Resume]:
        title, location = search_form(f.title), search_form(f.location)
        skills = [{s.casefold() for s in spellings} for spellings in f.skills]
        tags = {t.casefold() for t in f.tags}
        tagged: Dict[str, set] = {}
        for t in self._read()["resume_tags"] if tags else ():
            tagged.setdefault(t["resume_id"], set()).add(t["tag"].casefold())

        def keep(r: Resume) -> bool:
            if f.min_years is not None or f.max_years is not None:
                if r.years_experience is None or not (
                        (f.min_years or 0) <= r.years_experience <= (float("inf") if f.max_years is None else f.max_years)):
                    return False
            has = {s.casefold() for s in r.skills}
            return (title in search_form(r.headline) and location in search_form(r.location)
                    and all(has & spellings for spellings in skills) and tags <= tagged.get(r.id, set()))
        return [r for r in resumes if keep(r)]

    def _matching(self, query: str, filters: Optional[ResumeFilters] = None, sort: str = "") -> List[Resume]:
        """Every resume matching the query and filters, in one total, stable order."""
        resumes = self.list_resumes()                    # newest first, ties broken by id
        if filters is not None:
            resumes = self._filtered(resumes, filters)
        # Python's sort is stable, so equal names or years stay newest first.
        if sort == "oldest":
            resumes.reverse()
        elif sort == "name":
            resumes.sort(key=lambda r: search_form(r.candidate_name))
        elif sort in ("most_experience", "least_experience"):
            sign = -1 if sort == "most_experience" else 1
            resumes.sort(key=lambda r: (r.years_experience is None, sign * (r.years_experience or 0)))
        patterns = self._word_patterns(query)
        if not patterns:
            return resumes
        scored = []
        for r in resumes:
            hay = search_form(" ".join([r.candidate_name, r.headline, " ".join(r.skills), r.text]))
            hits = [len(p.findall(hay)) for p in patterns]
            if all(hits):
                named = sum(bool(p.search(search_form(r.candidate_name))) for p in patterns)
                scored.append(((named, sum(hits)), r))
        # stable sort keeps newest-first (then id) among equal scores
        if not sort:
            scored.sort(key=lambda t: t[0], reverse=True)
        return [r for _, r in scored]

    def get_resumes(self, resume_ids: List[str]) -> List[Resume]:
        if not resume_ids:
            return []
        wanted = set(resume_ids)
        found = {r["id"]: Resume.from_dict(r) for r in self._read()["resumes"] if r["id"] in wanted}
        return [found[i] for i in resume_ids if i in found]

    def get_resumes_named(self, names: List[str]) -> List[Resume]:
        wanted = {name_key(n) for n in names}
        if not wanted:
            return []
        found = [Resume.from_dict(r) for r in self._read()["resumes"] if name_key(r["candidate_name"]) in wanted]
        return sorted(found, key=lambda r: (r.uploaded_at, r.id))

    def count_resumes(self, query: str = "", filters: Optional[ResumeFilters] = None) -> int:
        return len(self._matching(query, filters))

    def search_resumes(self, query: str, limit: int = 50, offset: int = 0,
                       filters: Optional[ResumeFilters] = None, sort: str = "") -> List[Resume]:
        return self._matching(query, filters, sort)[max(0, offset):max(0, offset) + limit]

    def search_page(self, query: str, page: int, page_size: int, filters: Optional[ResumeFilters] = None,
                    sort: str = "") -> Tuple[List[Resume], int, int]:
        with self._lock:
            found = self._matching(query, filters, sort)
        return self._page(found, page, page_size)

    def _write_file(self, resume_id: str, file: StoredFile) -> str:
        """Save the bytes exactly as given; returns the stored filename."""
        folder = os.path.join(self.files_dir, resume_id)
        os.makedirs(folder, exist_ok=True)
        safe = os.path.basename(file.filename) or "resume"
        if safe == "meta.json":
            safe = "resume-meta.json"
        stem, ext = os.path.splitext(safe)           # file systems allow 255 bytes, and a letter can take four
        safe = stem.encode()[:255 - len(ext.encode())].decode(errors="ignore") + ext
        with open(os.path.join(folder, safe), "wb") as f:
            f.write(file.data)
        with open(os.path.join(folder, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"filename": safe, "content_type": file.content_type}, f)
        return safe

    def add_resume(self, resume: Resume, file: Optional[StoredFile] = None) -> Resume:
        """All or nothing: if the record can't be written, the file written for it
        is removed too, so a failed submission leaves nothing visible or downloadable."""
        with self._lock:
            return self._save_resume(self._read(), resume, file)

    def add_upload(self, resume: Resume, file: StoredFile, unique_file: bool = False,
                   headline_typed: bool = True) -> Resume:
        with self._lock:
            copies = self.resumes_with_file(hashlib.sha256(file.data).hexdigest())
            # A headline left blank corrects nothing: what was read from the file can differ from what was typed before.
            same = is_same_upload if headline_typed else is_version_of
            if copies and (unique_file or any(same(resume, c) for c in copies)):
                raise DuplicateFile("this file is already stored")
            db = self._read()
            person = self.find_person_by_email(resume.email)
            if person is None:                       # saved by the same write as the resume, so never on its own
                person = Person(name=resume.candidate_name.strip(), email=resume.email.strip())
                db["people"].append(person.to_dict())
            resume.person_id = person.id
            return self._save_resume(db, resume, file)

    def _save_resume(self, db: dict, resume: Resume, file: Optional[StoredFile]) -> Resume:
        """Write the file and then `db` with the resume added. The caller holds the lock."""
        try:
            if file is not None:
                safe = self._write_file(resume.id, file)
                resume.filename = resume.filename or safe
                db["file_hashes"][resume.id] = hashlib.sha256(file.data).hexdigest()
            db["resumes"].append(resume.to_dict())
            self._write(db)
        except BaseException:
            shutil.rmtree(os.path.join(self.files_dir, resume.id), ignore_errors=True)
            raise
        return resume

    def file_hash(self, resume_id: str) -> str:
        return self._read()["file_hashes"].get(resume_id, "")

    def resumes_with_file(self, sha256: str) -> List[Resume]:
        hashes = self._read()["file_hashes"]
        ids = [i for i, h in hashes.items() if h == sha256]
        return sorted(self.get_resumes(ids), key=lambda r: (r.uploaded_at, r.id), reverse=True)

    def _hash_older_files(self) -> None:
        """Hash files stored before hashes were kept. Runs at startup; does nothing once all are done."""
        with self._lock:
            db = self._read()
            found = {}
            for r in db["resumes"]:
                if r["id"] in db["file_hashes"]:
                    continue
                try:
                    file = self.get_resume_file(r["id"])
                except (OSError, ValueError, KeyError):    # an unreadable file must not stop the app
                    continue
                if file is not None:
                    found[r["id"]] = hashlib.sha256(file.data).hexdigest()
            if found:
                db["file_hashes"].update(found)
                self._write(db)

    def delete_resume(self, resume_id: str) -> None:
        with self._lock:
            db = self._read()
            before = len(db["resumes"])
            db["resumes"] = [r for r in db["resumes"] if r["id"] != resume_id]
            if len(db["resumes"]) == before:
                raise NotFound(f"resume {resume_id}")
            for key in ("resume_tags", "resume_notes"):
                db[key] = [x for x in db[key] if x["resume_id"] != resume_id]
            for s in db["shortlists"]:
                s["resume_ids"] = [i for i in s["resume_ids"] if i != resume_id]
            for m in db["saved_matches"]:
                self._forget(m, lambda i: i == resume_id)
            self._drop_loose_feedback(db)
            db["file_hashes"].pop(resume_id, None)
            self._write(db)                       # the record goes first: nothing can reach the file now
            self._remove_files(resume_id)

    def _remove_files(self, resume_id: str) -> None:
        """Delete a resume's folder. If that fails the file is already unreachable
        (files are served only for existing records) and purge_orphans() retries."""
        try:
            shutil.rmtree(os.path.join(self.files_dir, resume_id))
        except FileNotFoundError:
            pass
        except OSError:
            pass

    def purge_orphans(self) -> int:
        """Remove file folders that have no resume record (left by a crash or a
        failed delete). Returns how many were removed. Runs at startup."""
        with self._lock:
            known = {r["id"] for r in self._read()["resumes"]}
            removed = 0
            for name in os.listdir(self.files_dir):
                path = os.path.join(self.files_dir, name)
                if os.path.isdir(path) and name not in known:
                    shutil.rmtree(path, ignore_errors=True)
                    removed += 1
            return removed

    def _file_meta(self, resume_id: str):
        """meta.json for a resume that exists and has a file, else None. A file
        whose record is gone is never served."""
        if not any(r["id"] == resume_id for r in self._read()["resumes"]):
            return None
        meta_path = os.path.join(self.files_dir, resume_id, "meta.json")
        if not os.path.exists(meta_path):
            return None
        with open(meta_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def get_resume_file_info(self, resume_id: str):
        """(filename, content_type) of the stored file without reading its bytes, or None."""
        meta = self._file_meta(resume_id)
        return (meta["filename"], meta["content_type"]) if meta else None

    def get_resume_file(self, resume_id: str) -> Optional[StoredFile]:
        meta = self._file_meta(resume_id)
        if meta is None:
            return None
        try:
            with open(os.path.join(self.files_dir, resume_id, meta["filename"]), "rb") as f:
                data = f.read()
        except FileNotFoundError:                        # the folder was changed by hand, or the resume deleted just now
            return None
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
            db["file_hashes"][resume_id] = hashlib.sha256(file.data).hexdigest()
            self._write(db)

    # ---- tags -------------------------------------------------------------
    @staticmethod
    def _require_resume(db: dict, resume_id: str) -> None:
        if not any(r["id"] == resume_id for r in db["resumes"]):
            raise NotFound(f"resume {resume_id}")

    def list_tags(self) -> List[str]:
        return sorted({t["tag"] for t in self._read()["resume_tags"]}, key=str.casefold)

    def get_tags(self, resume_ids: List[str]) -> Dict[str, List[str]]:
        found: Dict[str, List[str]] = {i: [] for i in resume_ids}
        for t in sorted(self._read()["resume_tags"], key=lambda t: t["tag"].casefold()):
            if t["resume_id"] in found:
                found[t["resume_id"]].append(t["tag"])
        return found

    def add_tag(self, resume_id: str, tag: str) -> str:
        with self._lock:
            db = self._read()
            self._require_resume(db, resume_id)
            same = [t for t in db["resume_tags"] if t["tag"].casefold() == tag.casefold()]
            if any(t["resume_id"] == resume_id for t in same):
                raise ValueError("This candidate already has that tag.")
            if sum(t["resume_id"] == resume_id for t in db["resume_tags"]) >= MAX_TAGS:
                raise ValueError(f"A candidate can have at most {MAX_TAGS} tags.")
            tag = same[0]["tag"] if same else tag
            db["resume_tags"].append({"resume_id": resume_id, "tag": tag, "created_at": utc_now()})
            self._write(db)
            return tag

    def remove_tag(self, resume_id: str, tag: str) -> None:
        with self._lock:
            db = self._read()
            kept = [t for t in db["resume_tags"]
                    if t["resume_id"] != resume_id or t["tag"].casefold() != tag.casefold()]
            if len(kept) == len(db["resume_tags"]):
                raise NotFound(f"tag on resume {resume_id}")
            db["resume_tags"] = kept
            self._write(db)

    # ---- notes ------------------------------------------------------------
    def list_notes(self, resume_id: str) -> List[Note]:
        notes = [Note.from_dict(n) for n in self._read()["resume_notes"] if n["resume_id"] == resume_id]
        return sorted(notes, key=lambda n: (n.created_at, n.id), reverse=True)

    def add_note(self, resume_id: str, body: str, author: str = "") -> Note:
        with self._lock:
            db = self._read()
            self._require_resume(db, resume_id)
            note = Note(resume_id=resume_id, body=body, author=author)
            db["resume_notes"].append(note.to_dict())
            self._write(db)
            return note

    @staticmethod
    def _edit(row: dict, seen: Optional[str], **texts) -> bool:
        """Put `texts` into the row if it is still the version that was seen. False if it already has them."""
        if seen is not None and seen != row.get("updated_at", ""):
            if all(row[k] == v for k, v in texts.items()):          # the same form sent twice
                return False
            raise EditedMeanwhile("This was changed meanwhile.")
        row.update(texts, updated_at=utc_now("microseconds"))
        return True

    def update_note(self, resume_id: str, note_id: str, body: str, updated_by: str = "", seen: Optional[str] = None) -> Note:
        with self._lock:
            db = self._read()
            for n in db["resume_notes"]:
                if n["id"] == note_id and n["resume_id"] == resume_id:
                    if self._edit(n, seen, body=body):
                        n["updated_by"] = updated_by
                        self._write(db)
                    return Note.from_dict(n)
        raise NotFound(f"note {note_id}")

    def delete_note(self, resume_id: str, note_id: str) -> None:
        with self._lock:
            db = self._read()
            kept = [n for n in db["resume_notes"] if n["id"] != note_id or n["resume_id"] != resume_id]
            if len(kept) == len(db["resume_notes"]):
                raise NotFound(f"note {note_id}")
            db["resume_notes"] = kept
            self._write(db)

    # ---- shortlists ---------------------------------------------------------
    @staticmethod
    def _shortlist(db: dict, shortlist_id: str) -> dict:
        for s in db["shortlists"]:
            if s["id"] == shortlist_id:
                return s
        raise NotFound(f"shortlist {shortlist_id}")

    @staticmethod
    def _require_free_name(db: dict, name: str, shortlist_id: str = "") -> None:
        if any(s["name"].casefold() == name.casefold() and s["id"] != shortlist_id for s in db["shortlists"]):
            raise ValueError("There is already a shortlist with that name.")

    def list_shortlists(self) -> List[Shortlist]:
        return sorted((Shortlist.from_dict(s) for s in self._read()["shortlists"]), key=lambda s: s.name.casefold())

    def get_shortlist(self, shortlist_id: str) -> Shortlist:
        return Shortlist.from_dict(self._shortlist(self._read(), shortlist_id))

    def add_shortlist(self, name: str) -> Shortlist:
        with self._lock:
            db = self._read()
            self._require_free_name(db, name)
            shortlist = Shortlist(name=name)
            db["shortlists"].append(shortlist.to_dict())
            self._write(db)
            return shortlist

    def rename_shortlist(self, shortlist_id: str, name: str) -> None:
        with self._lock:
            db = self._read()
            shortlist = self._shortlist(db, shortlist_id)
            self._require_free_name(db, name, shortlist_id)
            shortlist["name"] = name
            self._write(db)

    def delete_shortlist(self, shortlist_id: str) -> None:
        with self._lock:
            db = self._read()
            db["shortlists"].remove(self._shortlist(db, shortlist_id))
            self._write(db)

    def add_to_shortlist(self, shortlist_id: str, resume_id: str) -> None:
        with self._lock:
            db = self._read()
            shortlist = self._shortlist(db, shortlist_id)
            self._require_resume(db, resume_id)
            if resume_id in shortlist["resume_ids"]:
                raise ValueError("This candidate is already in that shortlist.")
            if len(shortlist["resume_ids"]) >= MAX_SHORTLIST:
                raise ValueError(f"A shortlist can have at most {MAX_SHORTLIST} candidates.")
            shortlist["resume_ids"].append(resume_id)
            self._write(db)

    def remove_from_shortlist(self, shortlist_id: str, resume_id: str) -> None:
        with self._lock:
            db = self._read()
            shortlist = self._shortlist(db, shortlist_id)
            if resume_id not in shortlist["resume_ids"]:
                raise NotFound(f"resume {resume_id} in shortlist {shortlist_id}")
            shortlist["resume_ids"].remove(resume_id)
            self._write(db)

    # ---- saved jobs -----------------------------------------------------------
    def job_page(self, query: str, page: int, page_size: int) -> Tuple[List[SavedJob], int, int]:
        patterns = self._word_patterns(query)
        jobs = [SavedJob.from_dict(j) for j in self._read()["saved_jobs"]
                if all(p.search(search_form(f"{j['title']} {j['description']}")) for p in patterns)]
        jobs.sort(key=lambda j: (j.updated_at or j.created_at, j.id), reverse=True)
        return self._page(jobs, page, page_size)

    @staticmethod
    def _job(db: dict, job_id: str) -> dict:
        for j in db["saved_jobs"]:
            if j["id"] == job_id:
                return j
        raise NotFound(f"job {job_id}")

    def get_job(self, job_id: str) -> SavedJob:
        return SavedJob.from_dict(self._job(self._read(), job_id))

    def add_job(self, job: SavedJob) -> SavedJob:
        with self._lock:
            db = self._read()
            db["saved_jobs"].append(job.to_dict())
            self._write(db)
            return job

    def update_job(self, job_id: str, title: str, description: str, seen: Optional[str] = None) -> None:
        with self._lock:
            db = self._read()
            if self._edit(self._job(db, job_id), seen, title=title, description=description):
                self._write(db)

    def delete_job(self, job_id: str) -> None:
        with self._lock:
            db = self._read()
            db["saved_jobs"].remove(self._job(db, job_id))
            for m in db["saved_matches"]:
                if m["job_id"] == job_id:
                    m["job_id"] = ""
            self._write(db)

    # ---- matching history -------------------------------------------------------
    @staticmethod
    def _forget(match: dict, gone) -> None:
        """Forget the candidates of a stored result whose resume id is `gone`."""
        for i, c in enumerate(match["candidates"]):
            if c["resume_id"] and gone(c["resume_id"]):
                candidate = SavedCandidate(**c)
                candidate.forget()
                match["candidates"][i] = asdict(candidate)

    def saved_match_page(self, query: str, page: int, page_size: int) -> Tuple[List[SavedMatch], int, int]:
        patterns = self._word_patterns(query)
        found = [SavedMatch.from_dict(m) for m in self._read()["saved_matches"]
                 if all(p.search(search_form(f"{m['title']} {m['job_text']}")) for p in patterns)]
        found.sort(key=lambda m: (m.matched_at, m.id), reverse=True)
        return self._page(found, page, page_size)

    @staticmethod
    def _saved_match(db: dict, match_id: str) -> dict:
        for m in db["saved_matches"]:
            if m["id"] == match_id:
                return m
        raise NotFound(f"saved result {match_id}")

    def get_saved_match(self, match_id: str) -> SavedMatch:
        return SavedMatch.from_dict(self._saved_match(self._read(), match_id))

    def add_saved_match(self, match: SavedMatch) -> SavedMatch:
        with self._lock:
            db = self._read()
            try:
                return SavedMatch.from_dict(self._saved_match(db, match.id))
            except NotFound:
                if match.id in db["deleted_matches"]:
                    raise ResultDeleted("This saved result was deleted.") from None
            row = {**match.to_dict(), "saved_at": utc_now("microseconds")}
            resumes = {r["id"] for r in db["resumes"]}
            self._forget(row, lambda i: i not in resumes)
            if not any(j["id"] == match.job_id for j in db["saved_jobs"]):
                row["job_id"] = ""
            db["saved_matches"].append(row)
            self._write(db)
            return SavedMatch.from_dict(row)

    def delete_saved_match(self, match_id: str) -> None:
        with self._lock:
            db = self._read()
            db["saved_matches"].remove(self._saved_match(db, match_id))
            db["deleted_matches"].append(match_id)
            self._drop_loose_feedback(db)
            self._write(db)

    # ---- recruiter feedback -----------------------------------------------------
    @staticmethod
    def _drop_loose_feedback(db: dict) -> None:
        """Erase feedback on candidates that are gone: their resume or the whole result was deleted."""
        there = {(m["id"], c["rank"]) for m in db["saved_matches"] for c in m["candidates"] if c["resume_id"]}
        db["match_feedback"] = [f for f in db["match_feedback"] if (f["match_id"], f["rank"]) in there]

    def get_feedback(self, match_id: str) -> Dict[int, Feedback]:
        return {f["rank"]: Feedback.from_dict(f) for f in self._read()["match_feedback"] if f["match_id"] == match_id}

    def set_feedback(self, match_id: str, rank: int, assessment: str, revision: Optional[int], updated_by: str = "") -> Feedback:
        if assessment and assessment not in ASSESSMENTS:
            raise ValueError("unknown assessment")
        with self._lock:
            db = self._read()
            if not any(c["rank"] == rank and c["resume_id"] for c in self._saved_match(db, match_id)["candidates"]):
                raise NotFound(f"candidate {rank} in saved result {match_id}")
            row = next((f for f in db["match_feedback"] if f["match_id"] == match_id and f["rank"] == rank), None)
            now = Feedback.from_dict(row) if row else Feedback(match_id, rank)
            if now.assessment == assessment:
                return now
            if now.revision != revision:
                raise FeedbackChanged("This feedback was changed meanwhile.")
            if row:
                db["match_feedback"].remove(row)
            now = Feedback(match_id, rank, assessment, now.revision + 1)
            if assessment:                               # a removal keeps no trace of who or when
                now.updated_by, now.updated_at = updated_by, utc_now("microseconds")
            db["match_feedback"].append(now.to_dict())
            self._write(db)
            return now

    def history_snapshot(self) -> Tuple[List[SavedJob], List[SavedMatch], List[Feedback]]:
        db = self._read()
        return ([SavedJob.from_dict(j) for j in db["saved_jobs"]], [SavedMatch.from_dict(m) for m in db["saved_matches"]],
                [Feedback.from_dict(f) for f in db["match_feedback"]])
