"""What a saved result may keep of the wording of a replacement engine or an AI."""
from __future__ import annotations

from app.data.models import SavedMatch

from .builtin_engine import AI_ONLY
from .pipeline import LONG_RESUME_NOTE
from .requirements import extract_requirements


def _words(value: str) -> list:
    return [w for w in (w.strip(".,;:!?()[]{}\"'“”‘’") for w in value.casefold().split()) if w]


def keep_erasable(match: SavedMatch) -> None:
    """Drop everything a replacement engine or an AI wrote about candidates. Both see many resumes at once, so
    text about one can sit in another's explanation, where deleting the first resume couldn't erase it, and no
    check can tell. Which requirements were met, the scores and the weights stay. A replacement engine's labels
    stay only if they quote the job. Two sentences of the app's own stay: that a resume was cut, and that only the AI
    credits a requirement. Explanations by the built-in rules stay: the app writes them from one resume."""
    found = [r.label for r in extract_requirements(match.job_text).items()]   # the app's own names, e.g. "PostgreSQL"
    quotable = [f" {' '.join(_words(text))} " for text in [*match.job_text.splitlines(), *found]]

    def from_job(label: str) -> bool:
        words = " ".join(_words(label))
        return bool(words) and any(f" {words} " in text for text in quotable)

    if match.engine_id != "builtin":                  # the built-in matcher's labels are read from the job alone
        kept = [c for c in match.criteria if from_job(c["label"])]
        if len(kept) < len(match.criteria):
            match.notes.append("Requirement labels that don't quote the job description are not kept.")
        match.criteria = kept
    written = [c for c in match.candidates if c.source != "rules"]
    for c in written:
        c.note = LONG_RESUME_NOTE if LONG_RESUME_NOTE in c.note else ""
        if match.engine_id != "builtin":
            c.source_label = f"Scored by {match.engine_label}"
        for reason in c.met + c.missing:
            reason["detail"] = AI_ONLY if match.engine_id == "builtin" and AI_ONLY in reason["detail"] else ""
            if match.engine_id != "builtin" and not from_job(reason["requirement"]):
                reason["requirement"] = "Other requirement"
    if written:
        match.notes.append(f"Only which requirements were met is kept, not what {'the AI' if match.engine_id == 'builtin' else match.engine_label} "
                           "wrote about them: that text could mention another candidate and outlive their resume.")
