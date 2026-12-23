"""Descriptive figures about saved jobs, saved results and recruiter feedback. Nothing here is read by matching."""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from typing import List

from app.data.models import ASSESSMENTS, Feedback, SavedJob, SavedMatch

SCORE_RANGES = ("0 to under 20", "20 to under 40", "40 to under 60", "60 to under 80", "80 to 100")
MONTHS = 12


def share(part: int, whole: int) -> str:
    """"43%"; never "0%" for some or "100%" for not quite all, and "" when there is nothing to divide by."""
    if not whole:
        return ""
    if 0 < part < whole:
        percent = 100 * part / whole
        return "<1%" if percent < 1 else ">99%" if percent > 99 else f"{int(percent + 0.5)}%"
    return "100%" if part else "0%"


def bars(counts) -> List[dict]:
    """Rows for a bar table: the share of the total as text, and a bar relative to the longest one."""
    counts = list(counts)
    total, longest = sum(n for _, n in counts), max((n for _, n in counts), default=0)
    return [{"label": label, "count": n, "share": share(n, total), "width": 100 * n / longest if longest else 0} for label, n in counts]


def scale_of(m: SavedMatch, source: str) -> tuple:
    """Whose scale a score is on, from what the result recorded. Names don't count: two engines can share one."""
    model = re.fullmatch(r"AI-assisted \((.+)\)", m.method) if source == "ai" else None      # set by matching._snapshot
    return source, m.engine_id, m.engine_version, model[1] if model else ""


def describe_scale(scale: tuple, engine: str) -> dict:
    """The heading of a score table. What a result didn't record is called that, never guessed."""
    source, engine_id, version, model = scale
    details = [engine or "Engine not recorded", f"ID {engine_id or 'not recorded'}", f"version {version or 'not recorded'}"]
    if source == "ai":
        details.append(f"AI model {model or 'not recorded'}")
    scorer = {"ai": "Scored by AI", "rules": "Scored by rules", "engine": f"Scored by {engine or 'an engine'}"}.get(source, "Scorer not recorded")
    return {"scorer": scorer, "details": ", ".join(details)}


def summarise(jobs: List[SavedJob], matches: List[SavedMatch], feedback: List[Feedback], now: datetime) -> dict:
    """The unit is a candidate in one saved result: a resume in two results counts twice. Candidates whose resume
    was deleted can't be reviewed, so they are in the scores (which history keeps) but not in the coverage."""
    given = {(f.match_id, f.rank): f.assessment for f in feedback if f.assessment}
    titles = {j.id: j.title for j in jobs}
    by_job, scales, names, months, reviews = {}, {}, {}, Counter(), Counter()
    deleted = 0
    for m in sorted(matches, key=lambda m: m.matched_at):            # so that the latest name of an engine is shown
        job_id = m.job_id if m.job_id in titles else ""
        row = by_job.setdefault(job_id, {"id": job_id, "title": titles.get(job_id, ""), "results": 0, "candidates": 0, "reviews": Counter()})
        row["results"] += 1
        months[m.matched_at[:7]] += 1
        for c in m.candidates:
            scale = scale_of(m, c.source)
            names[scale] = m.engine_label
            scales.setdefault(scale, [0] * len(SCORE_RANGES))[min(4, max(0, int(c.meter_value // 20)))] += 1
            if not c.resume_id:
                deleted += 1
                continue
            row["candidates"] += 1
            if (m.id, c.rank) in given:
                row["reviews"][given[m.id, c.rank]] += 1
    for row in by_job.values():
        row["reviewed"] = sum(row["reviews"].values())
        reviews += row["reviews"]
    recent = [divmod(now.year * 12 + now.month - 1 - i, 12) for i in reversed(range(MONTHS))]
    activity = [(f"{year}-{month + 1:02}", months[f"{year}-{month + 1:02}"]) for year, month in recent]
    candidates, reviewed = sum(r["candidates"] for r in by_job.values()), sum(reviews.values())
    return {
        "jobs": len(jobs), "results": len(matches), "candidates": candidates, "reviewed": reviewed, "deleted": deleted,
        "coverage": share(reviewed, candidates),
        "feedback": bars((label, reviews[key]) for key, label in ASSESSMENTS.items()),
        "activity": bars(activity), "outside": len(matches) - sum(n for _, n in activity),
        "scales": [{**describe_scale(k, names[k]), "total": sum(v), "ranges": bars(zip(SCORE_RANGES, v))}
                   for k, v in sorted(scales.items())],
        "jobs_used": sum(1 for i in by_job if i),
        # Most reviewed first; results without a saved job come last.
        "by_job": sorted(by_job.values(), key=lambda r: (not r["id"], -r["reviewed"], -r["results"], r["title"].casefold(), r["id"])),
    }
