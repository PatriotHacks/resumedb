"""What a saved result may keep of a replacement engine's own wording."""
from __future__ import annotations

from app.data.models import SavedMatch

from .requirements import extract_requirements


def _words(value: str) -> set:
    return {w.strip(".,;:!?()[]{}\"'“”‘’") for w in value.casefold().split()}


def keep_erasable(match: SavedMatch, resumes: dict) -> None:
    """Drop a replacement engine's own wording wherever deleting a resume couldn't erase it. An engine can copy
    text from any resume into a label, and the same label is then repeated for every candidate. So a label is
    kept only if its words come from the job or, inside one candidate's explanation, from that candidate's
    own resume (which is erased with it). `resumes`: id -> Resume."""
    if match.engine_id == "builtin":                  # its labels are read from the job alone
        return
    found = extract_requirements(match.job_text).items()          # also allows the app's own names, e.g. "PostgreSQL"
    job_words = _words(" ".join([match.job_text, *(r.label for r in found)]))
    kept = [c for c in match.criteria if _words(c["label"]) <= job_words]
    dropped = len(kept) < len(match.criteria)
    match.criteria = kept
    for c in match.candidates:
        c.source_label = f"Scored by {match.engine_label}"
        own = resumes.get(c.resume_id)
        known = job_words | (_words(" ".join([own.headline, *own.skills, own.text])) if own else set())
        for reason in c.met + c.missing:
            if not _words(reason["requirement"]) <= known:
                reason.update(requirement="Other requirement", detail="the engine's wording is not kept")
                dropped = True
    if dropped:
        match.notes.append("Labels that the engine did not take from the job description are not kept.")
