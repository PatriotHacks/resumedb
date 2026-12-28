"""Recruiter view: search and filter the resume library; open, tag, annotate, shortlist, compare, download and
delete resumes.

All routes require the recruiter role (admins are always allowed, see
`app.auth.require_role`). Data access goes through `get_store()` only.
"""
from __future__ import annotations

import io
import re
from collections import Counter
from itertools import islice
from typing import Dict, List, Optional, Tuple

from flask import (Blueprint, abort, flash, make_response, redirect, render_template,
                   request, send_file, url_for)
from markupsafe import Markup, escape

from app.auth import current_author, require_role
from app.data import EditedMeanwhile, NotFound, get_store
from app.data.models import SORTS, Resume, ResumeFilters, Role
from app.services.duplicates import is_version_of, possible_duplicates
from app.services.letters import same_letters, search_form, simple_letters
from app.services.matching import forget_prepared
from app.services.matching.redact import POSTAL_RE, STREET_FIRST_RE, STREET_RE, hide_contact_details, hide_personal_lines
from app.services.matching.text import skill_aliases
from app.services.resume_fields import find_education, find_roles, resume_sections, section_kinds, section_lines, unwrap, years_text
from app.validation import (MAX_COMPARE, MAX_NOTE, MAX_QUERY, MAX_SHORTLIST_NAME, MAX_TAG, MAX_TAGS, MAX_YEARS, clamp_query,
                            clean_label, clean_note, note_error, shortlist_error, tag_error)

bp = Blueprint("recruiter", __name__, url_prefix="/recruiter")

# Resumes per library page. Every match is reachable through the pager.
PAGE_SIZE = 50

# How many skills to show in a row of the library.
TOP_SKILLS = 5

# How many positions to list at the top of a profile.
SHOWN_ROLES = 4

# Headings marked in a resume's text. What follows the last one is still shown.
MAX_HEADINGS = 60

# How many candidates to name for each list in the shortlist overview.
SHOWN_MEMBERS = 3

# How many places of a word to try for one that can be shown in a list, each some 400 characters long.
MAX_EXCERPT_TRIES = 20

# Search words marked in a resume's text. The text after the last mark is still shown, unmarked.
MAX_MARKS = 1000


def _query_terms(query: str) -> List[str]:
    """The distinct words of a search query, in search_form()."""
    return list(dict.fromkeys(search_form(query).split()))


def _whole_words(terms: List[str]) -> "re.Pattern":
    # For a text in search_form(), like the store's whole-word matching. (?<!\w)/(?!\w)
    # are used instead of \b so terms like "c++" or "ci/cd" still match.
    return re.compile(r"(?<!\w)(" + "|".join(re.escape(t) for t in terms) + r")(?!\w)")


def highlight(text: str, query: str) -> Markup:
    """Return `text` HTML-escaped, with whole-word query matches in <mark>.

    Safety: the text is split around matches and every piece (matched or not)
    is passed through `escape()` before being joined, so resume content can
    never inject HTML. Only our own <mark> tags are left unescaped.
    """
    terms = _query_terms(query)
    if not terms:
        return escape(text)
    pattern, text = _whole_words(terms), same_letters(text)
    out, last = [], 0
    for m in islice(pattern.finditer(simple_letters(text)), MAX_MARKS):           # as long as the text, letter for letter
        out += [escape(text[last:m.start()]), Markup("<mark>"), escape(text[m.start():m.end()]), Markup("</mark>")]
        last = m.end()
    return Markup("").join([*out, escape(text[last:])])


def reading_text(text: str, query: str) -> List[Tuple[Markup, Markup]]:
    """The whole text for reading, as (heading, what follows it), with `query` marked by highlight(). Nothing is left out,
    added or moved, only sentences broken at the edge of a page are joined; the first part has no heading."""
    text = unwrap(text)
    parts = [(Markup(""), [])]
    # A search word can't contain a line break, so the marked text has the same lines.
    for kind, shown in zip(section_kinds(text.split("\n")), highlight(text, query).split("\n")):
        if len(parts) <= MAX_HEADINGS and kind:
            parts.append((shown.strip(), []))
        else:
            parts[-1][1].append(shown)
    return [(heading, Markup("\n").join(lines).strip("\n")) for heading, lines in parts]


def excerpt(resume: Resume, query: str, skills: List[str]) -> Markup:
    """The words around the first search word that the resume's row in the library doesn't show, so that every
    result says why it was found. Empty if the row shows them all. Contact details stay out: a list shows many
    people at once, and they are one click away in the profile."""
    row = search_form(" ".join([resume.candidate_name, resume.headline, *skills[:TOP_SKILLS]]))
    text = same_letters(" ".join(hide_personal_lines(resume.text).split()))
    plain = simple_letters(text)                                # as long as the text, letter for letter
    for pattern in (_whole_words([t]) for t in _query_terms(query)):
        if pattern.search(row):
            continue
        seen = 0
        for _ in range(MAX_EXCERPT_TRIES):
            found = pattern.search(plain, seen)
            if not found:
                break
            # Hidden before it is cut to length, or half a phone number would be left at the edge.
            start = max(0, found.start() - 200)
            around = hide_contact_details(text[start:found.end() + 200])
            again = pattern.search(simple_letters(around))
            if again:
                before, after = around[:again.start()], around[again.end():]
                if start or len(before) > 60:
                    before = "…" + before[-60:].partition(" ")[2]
                if len(after) > 90:
                    after = after[:90].rpartition(" ")[0] + "…"
                return highlight(before + around[again.start():again.end()] + after, query)
            seen = found.end() + 100                            # what comes before was in `around`
        if seen or pattern.search(search_form(" ".join(resume.text.split()))):
            return Markup("Only in the contact details")
    return Markup("")


def row_skills(resume: Resume) -> List[str]:
    """The skills to show in a list. The app recognises a fixed set of skill names, which says little about many
    professions; where it found fewer than three, those the resume itself lists under "Skills" come first, without any
    contact details that stand there."""
    if len(resume.skills) > 2:
        return resume.skills
    # shortcut: only the first 20,000 characters (some seven pages) are read, because a page lists up to 50 resumes.
    lines = section_lines(resume_sections(resume.text[:20_000]), "skills")
    listed = re.sub(r"((?:https?://|www\.)\S+?)(?=[,;|](?:\s|$))", r"\1 ", "\n".join(lines))           # the comma isn't part of the address
    own = [part.strip(" .(/-–—") for part in re.split(r"[,;|•·\n]", hide_contact_details(hide_personal_lines(listed)))]
    # Six digits are a short phone number ("555-01-23"), four a year or a postal code.
    shown = {s.lower(): s for s in own if s and len(s) <= 50 and not re.search(r"@|\d{4}|(?:\d\D*){6}|…", s)}
    return list({**shown, **{s.lower(): s for s in resume.skills if s.lower() not in shown}}.values())


@bp.app_template_filter("place")
def place(location: str) -> str:
    """Town and region of a location, for lists of people: the street, unit and postal code are left out."""
    text = re.sub(r"\b([A-Z]{2}) \d{5}(?:-\d{4})?\b", r"\1", location)              # "IL 62704" keeps its state
    parts = [part.strip(" .") for part in POSTAL_RE.sub("", text).split(",")]
    # "10115 Berlin" is a town, "10115 Berlin Road" a street.
    parts = [part if STREET_RE.search(part) or STREET_FIRST_RE.search(part)
             else re.sub(r"^(?:[A-Z]{1,2}-)?\d{5,6} (?=\D+$)|(?<=\D) \d{5,6}$", "", part) for part in parts]
    kept = [part for part in parts if part and not re.search(r"\d", part)]
    return ", ".join(kept) or ("See profile" if parts != [""] else "")


bp.add_app_template_filter(years_text, "years")
# A headline in a list of several people. Also for records stored before headlines read from a file were checked.
bp.add_app_template_filter(hide_contact_details, "listed")


def _get_resume_or_404(resume_id: str) -> Resume:
    try:
        return get_store().get_resume(resume_id)
    except NotFound:
        abort(404)


# Filter fields of the library form, besides the search box, tags and sort order.
FILTER_FIELDS = ("title", "location", "skills", "min_years", "max_years")
SORT_LABELS = dict(zip(SORTS, ("Name matches first", "Newest first", "Oldest first", "Name (A to Z)", "Most experience",
                               "Least experience")))


def _library_args() -> dict:
    """The library's search, filters, order and page from the URL, the resumes picked for comparison, and the
    shortlist the user came from; cleaned and without empty ones. Every recruiter page passes them on in its
    links, so going back returns to the same list with the same picks."""
    args = {k: clamp_query(request.args.get(k, "")) for k in ("q", "sort", "page", "shortlist")}
    # Filters are never cut: a shortened one would match more people than asked for. _filters() refuses them.
    args.update((k, request.args.get(k, "").strip()) for k in FILTER_FIELDS)
    if not args["skills"].strip(" ,"):
        args["skills"] = ""
    if args["sort"] not in SORTS:
        args["sort"] = ""
    tags = [clean_label(t) for t in request.args.getlist("tag")]
    args["tag"] = list({t.casefold(): t for t in tags if t}.values())
    args["compare"] = list(dict.fromkeys(i for i in request.args.getlist("compare") if i))
    return {k: v for k, v in args.items() if v}


def _origin(args: dict):
    """The shortlist named in `args`, or None. One that no longer exists is dropped from `args`."""
    try:
        return get_store().get_shortlist(args["shortlist"]) if "shortlist" in args else None
    except NotFound:
        del args["shortlist"]
        return None


def _filters(args: dict) -> Tuple[ResumeFilters, str]:
    """(the filters in `args`, "" or what is wrong with them)."""
    if any(len(args.get(k, "")) > MAX_QUERY for k in FILTER_FIELDS):
        return ResumeFilters(), f"Each filter can have at most {MAX_QUERY} characters."
    if len(args.get("tag", ())) > MAX_TAGS:
        return ResumeFilters(), f"Choose at most {MAX_TAGS} tags. {len(args['tag'])} are ticked."
    years = {}
    for key, label in (("min_years", "Minimum"), ("max_years", "Maximum")):
        if key in args:
            try:
                years[key] = float(args[key])
            except ValueError:
                years[key] = -1.0
            if not 0 <= years[key] <= MAX_YEARS:                 # also refuses "nan"
                return ResumeFilters(), f"{label} years must be a number from 0 to {MAX_YEARS}."
    if len(years) == 2 and years["min_years"] > years["max_years"]:
        return ResumeFilters(), "Minimum years can't be more than maximum years."
    skills = [s.strip() for s in args.get("skills", "").split(",") if s.strip()]
    return ResumeFilters(title=args.get("title", ""), location=args.get("location", ""),
                         skills=tuple((s, *skill_aliases(s)) for s in skills), tags=tuple(args.get("tag", ())),
                         **years), ""


def _applied(args: dict) -> List[Tuple[str, str]]:
    """Each filter in `args` in words, with the library's address without it."""
    def without(key, rest=None):
        return url_for("recruiter.library", **{**args, "page": None, key: rest or None})
    skills = [s.strip() for s in args.get("skills", "").split(",") if s.strip()]
    tags = args.get("tag", [])
    return ([(f"{label}: {args[key]}", without(key)) for key, label in
             (("title", "Job title"), ("location", "Location"), ("min_years", "Minimum years"), ("max_years", "Maximum years")) if key in args]
            + [(f"Skill: {s}", without("skills", ", ".join(skills[:i] + skills[i + 1:]))) for i, s in enumerate(skills)]
            + [(f"Tag: {t}", without("tag", [x for x in tags if x != t])) for t in tags])


@bp.route("/", methods=["GET"])
@require_role(Role.RECRUITER)
def library():
    args = _library_args()
    args.pop("shortlist", None)
    q = args.get("q", "")
    filters, error = _filters(args)
    store = get_store()
    try:
        page = int(request.args.get("page", "1"))
    except ValueError:
        page = 1
    resumes, total, page = ([], 0, 1) if error else store.search_page(q, page, PAGE_SIZE, filters, args.get("sort", ""))
    pages = max(1, -(-total // PAGE_SIZE))
    args["page"] = page
    if page == 1:
        del args["page"]
    selected = args.get("tag", [])
    known = store.list_tags()
    # A selected tag nobody has any more stays listed, so it can be seen and unticked.
    known_keys = {k.casefold() for k in known}
    all_tags = known + [t for t in selected if t.casefold() not in known_keys]
    first = (page - 1) * PAGE_SIZE + 1 if resumes else 0
    # Without search words the default order is "Newest first", so it is offered once, under that name.
    sort_labels = SORT_LABELS if q else {k: v for k, v in SORT_LABELS.items() if k != ("" if args.get("sort") == "newest" else "newest")}
    if "" in sort_labels and not q:
        sort_labels[""] = SORT_LABELS["newest"]
    skills = {r.id: row_skills(r) for r in resumes}
    return render_template("recruiter/library.html", title="Resume library", q=q, resumes=resumes, skills=skills,
                           args=args, error=error, filtered=bool(args.keys() & {*FILTER_FIELDS, "tag"}),
                           sort_labels=sort_labels, all_tags=all_tags,
                           applied=_applied(args), excerpts={r.id: excerpt(r, q, skills[r.id]) for r in resumes} if q else {},
                           selected_tags={t.casefold() for t in selected},
                           resume_tags=store.get_tags([r.id for r in resumes]), max_compare=MAX_COMPARE,
                           picked=store.get_resumes(args.get("compare", [])),
                           max_years=MAX_YEARS, max_tags=MAX_TAGS,
                           versions=_versions(resumes),
                           top_skills=TOP_SKILLS, total=total, page=page, pages=pages,
                           first=first, last=first + len(resumes) - 1 if resumes else 0), 400 if error else 200


# The raw file is only ever downloaded or fetched as bytes by the viewer; if a
# browser is ever tricked into rendering it, it gets no scripts and no origin.
FILE_CSP = "default-src 'none'; sandbox; frame-ancestors 'none'"

VIEWABLE = {"pdf": "pdf", "docx": "docx"}


def _newer_version(resume: Resume, everyone):
    """The newest *other* version (same email and name) that was uploaded after this
    one, or None. Used only to offer a clearly labelled link: a record's text,
    preview and download always belong to that record's own submission."""
    newer = [r for r in everyone
             if is_version_of(resume, r) and r.id != resume.id and r.uploaded_at > resume.uploaded_at]
    return max(newer, key=lambda r: r.uploaded_at) if newer else None


def _versions(shown: List[Resume]) -> Dict[str, Tuple[int, int]]:
    """Resume id -> (which version, of how many), oldest first, for each of `shown` whose candidate has several."""
    named = get_store().get_resumes_named([r.candidate_name for r in shown])      # versions have the same name
    found = {}
    for r in shown:
        same = [o.id for o in named if o.id == r.id or is_version_of(r, o)]
        if len(same) > 1 and r.id in same:                  # not if it was deleted since the page read it
            found[r.id] = same.index(r.id) + 1, len(same)
    return found


def _viewer_kind(filename: str, content_type: str) -> str:
    name = (filename or "").lower()
    ext = name.rsplit(".", 1)[-1] if "." in name else ""
    if ext in VIEWABLE:
        return VIEWABLE[ext]
    if content_type == "application/pdf":
        return "pdf"
    return ""


@bp.route("/resumes/<resume_id>", methods=["GET"])
@require_role(Role.RECRUITER)
def resume_detail(resume_id):
    return _detail_page(_get_resume_or_404(resume_id))


def _detail_page(resume: Resume, status: int = 200, **form_state):
    """The detail page. `form_state` shows a refused tag or note again, with the reason."""
    # The library's arguments are carried over: `q` for highlighting, all of them for the way back.
    args = _library_args()
    q = args.get("q", "")
    store = get_store()
    # Only the file's name and type are needed to render this page; the viewer
    # fetches the bytes on demand from the file route.
    info = store.get_resume_file_info(resume.id)
    lists = store.list_shortlists()
    everyone = store.list_resumes()
    duplicates = possible_duplicates(resume, everyone)
    listed = {resume.id} | {other.id for other, _ in duplicates}
    duplicates += [(r, "identical file") for r in store.resumes_with_file(store.file_hash(resume.id))
                   if r.id not in listed and not is_version_of(resume, r)]
    doc_kind, doc_reason = "", ""
    if info is None:
        doc_reason = "No original file was stored for this resume, so its text is shown instead."
    else:
        doc_kind = _viewer_kind(*info)
        if not doc_kind:
            doc_reason = (f"“{info[0]}” can't be shown in the browser (only PDF and Word .docx "
                          "files can), so its text is shown instead. You can still download it.")
    sections = resume_sections(resume.text)
    roles = find_roles(sections)
    resp = make_response(render_template(
        "recruiter/detail.html", title=resume.candidate_name,
        resume=resume, q=q, has_file=info is not None,
        doc_file={"filename": info[0]} if info else None, doc_kind=doc_kind, doc_reason=doc_reason,
        newer_version=_newer_version(resume, everyone), duplicates=duplicates,
        reading=reading_text(resume.text, q), roles=roles[:SHOWN_ROLES], more_roles=len(roles[SHOWN_ROLES:]),
        education=find_education(resume.text), credentials=section_lines(sections, "credentials"),
        own_skills=section_lines(sections, "skills"), args=args, origin=_origin(args),
        tags=store.get_tags([resume.id])[resume.id], all_tags=store.list_tags(), notes=store.list_notes(resume.id),
        shortlists=lists, member_of=[s.id for s in lists if resume.id in s.resume_ids], max_tag=MAX_TAG, max_note=MAX_NOTE, **form_state), status)
    return resp


@bp.route("/resumes/<resume_id>/file", methods=["GET"])
@require_role(Role.RECRUITER)
def resume_file(resume_id):
    """The stored file, byte for byte as it was submitted (always a download)."""
    stored = get_store().get_resume_file(resume_id)
    if stored is None:
        abort(404)
    resp = send_file(io.BytesIO(stored.data),
                     mimetype=stored.content_type or "application/octet-stream",
                     as_attachment=True,
                     download_name=stored.filename or "resume")
    resp.headers["Content-Security-Policy"] = FILE_CSP
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


@bp.route("/resumes/<resume_id>/delete", methods=["POST"])
@require_role(Role.RECRUITER)
def resume_delete(resume_id):
    store = get_store()
    try:
        store.delete_resume(resume_id)
        forget_prepared(resume_id)
    except NotFound:
        abort(404)
    flash("Deleted the resume.", "success")
    args = _library_args()
    args["compare"] = [i for i in args.get("compare", []) if i != resume_id]
    return redirect(url_for("recruiter.library", **args))


# ---- Tags and notes: shared by everyone with the recruiter role, never given to a matching engine ----------

def _back_to_detail(resume_id: str, anchor: str):
    return redirect(url_for("recruiter.resume_detail", resume_id=resume_id, _anchor=anchor, **_library_args()))


@bp.route("/resumes/<resume_id>/tags", methods=["POST"])
@require_role(Role.RECRUITER)
def tag_add(resume_id):
    resume = _get_resume_or_404(resume_id)
    tag = clean_label(request.form.get("tag", ""))
    error = tag_error(tag)
    if not error:
        try:
            get_store().add_tag(resume_id, tag)
        except ValueError as exc:
            error = str(exc)
        except NotFound:                        # deleted by someone else a moment ago
            abort(404)
    if error:
        return _detail_page(resume, 400, tag_error=error, tag_draft=tag[:MAX_TAG])
    return _back_to_detail(resume_id, "tags")


@bp.route("/resumes/<resume_id>/tags/remove", methods=["POST"])
@require_role(Role.RECRUITER)
def tag_remove(resume_id):
    try:
        get_store().remove_tag(resume_id, clean_label(request.form.get("tag", "")))
    except NotFound:
        abort(404)
    return _back_to_detail(resume_id, "tags")


@bp.route("/resumes/<resume_id>/notes", methods=["POST"])
@bp.route("/resumes/<resume_id>/notes/<note_id>", methods=["POST"])
@require_role(Role.RECRUITER)
def note_save(resume_id, note_id: Optional[str] = None):
    """Add a note, or replace the text of an existing one."""
    resume = _get_resume_or_404(resume_id)
    store = get_store()
    if note_id and not any(n.id == note_id for n in store.list_notes(resume_id)):
        abort(404)
    body = clean_note(request.form.get("body", ""))
    error = note_error(body)
    if error:
        return _detail_page(resume, 400, note_error=error, note_draft=body, note_id=note_id, note_version=request.form.get("version"))
    try:
        if note_id:
            store.update_note(resume_id, note_id, body, current_author(), seen=request.form.get("version"))
        else:
            store.add_note(resume_id, body, current_author())
    except EditedMeanwhile:                     # the page shows both texts, and saving again replaces the other one
        return _detail_page(resume, 409, note_draft=body, note_id=note_id,
                            note_error="Someone else changed this note after you opened it, so your text is not saved yet. "
                                       "Saving it now replaces theirs, which is shown above.")
    except NotFound:
        abort(404)
    return _back_to_detail(resume_id, "notes")


@bp.route("/resumes/<resume_id>/notes/<note_id>/delete", methods=["POST"])
@require_role(Role.RECRUITER)
def note_delete(resume_id, note_id):
    try:
        get_store().delete_note(resume_id, note_id)
    except NotFound:
        abort(404)
    return _back_to_detail(resume_id, "notes")


# ---- Shortlists: shared like tags and notes, and never given to a matching engine either ---------------------

def _get_shortlist_or_404(shortlist_id: str):
    try:
        return get_store().get_shortlist(shortlist_id)
    except NotFound:
        abort(404)


def _list_args() -> dict:
    """The URL state without the originating shortlist: the shortlist pages set that themselves."""
    return {k: v for k, v in _library_args().items() if k != "shortlist"}


def _shortlists_page(status: int = 200, **form_state):
    store = get_store()
    lists = store.list_shortlists()
    names = {r.id: r.candidate_name for r in store.get_resumes([i for s in lists for i in s.resume_ids[:SHOWN_MEMBERS]])}
    return render_template("recruiter/shortlists.html", title="Shortlists", shortlists=lists, args=_list_args(),
                           members={s.id: [names[i] for i in s.resume_ids[:SHOWN_MEMBERS] if i in names] for s in lists},
                           max_name=MAX_SHORTLIST_NAME, **form_state), status


def _shortlist_page(shortlist, status: int = 200, **form_state):
    store = get_store()
    resumes = store.get_resumes(shortlist.resume_ids)
    args = _list_args()
    return render_template("recruiter/shortlist.html", title=shortlist.name, shortlist=shortlist, resumes=resumes,
                           skills={r.id: row_skills(r) for r in resumes},
                           resume_tags=store.get_tags([r.id for r in resumes]), top_skills=TOP_SKILLS,
                           args=args, max_compare=MAX_COMPARE, max_name=MAX_SHORTLIST_NAME,
                           versions=_versions(resumes),
                           picked=store.get_resumes(args.get("compare", [])),
                           **form_state), status


@bp.route("/shortlists", methods=["GET"])
@require_role(Role.RECRUITER)
def shortlists():
    return _shortlists_page()


@bp.route("/shortlists", methods=["POST"])
@require_role(Role.RECRUITER)
def shortlist_add():
    name = clean_label(request.form.get("name", ""))
    error = shortlist_error(name)
    if not error:
        try:
            return redirect(url_for("recruiter.shortlist", shortlist_id=get_store().add_shortlist(name).id, **_list_args()))
        except ValueError as exc:
            error = str(exc)
    return _shortlists_page(400, error=error, draft=name[:MAX_SHORTLIST_NAME])


@bp.route("/shortlists/<shortlist_id>", methods=["GET"])
@require_role(Role.RECRUITER)
def shortlist(shortlist_id):
    return _shortlist_page(_get_shortlist_or_404(shortlist_id))


@bp.route("/shortlists/<shortlist_id>/rename", methods=["POST"])
@require_role(Role.RECRUITER)
def shortlist_rename(shortlist_id):
    current = _get_shortlist_or_404(shortlist_id)
    name = clean_label(request.form.get("name", ""))
    error = shortlist_error(name)
    if not error:
        try:
            get_store().rename_shortlist(shortlist_id, name)
        except ValueError as exc:
            error = str(exc)
        except NotFound:                        # deleted by someone else a moment ago
            abort(404)
    if error:
        return _shortlist_page(current, 400, error=error, draft=name[:MAX_SHORTLIST_NAME])
    return redirect(url_for("recruiter.shortlist", shortlist_id=shortlist_id, **_list_args()))


@bp.route("/shortlists/<shortlist_id>/delete", methods=["POST"])
@require_role(Role.RECRUITER)
def shortlist_delete(shortlist_id):
    try:
        get_store().delete_shortlist(shortlist_id)
    except NotFound:
        abort(404)
    flash("Deleted the shortlist. Its resumes are still in the library.", "success")
    return redirect(url_for("recruiter.shortlists", **_list_args()))


@bp.route("/resumes/<resume_id>/shortlists", methods=["POST"])
@require_role(Role.RECRUITER)
def shortlist_member_add(resume_id):
    resume = _get_resume_or_404(resume_id)
    try:
        get_store().add_to_shortlist(request.form.get("shortlist", ""), resume_id)
    except ValueError as exc:
        return _detail_page(resume, 400, shortlist_error=str(exc))
    except NotFound:
        abort(404)
    return _back_to_detail(resume_id, "shortlists")


@bp.route("/resumes/<resume_id>/shortlists/remove", methods=["POST"])
@require_role(Role.RECRUITER)
def shortlist_member_remove(resume_id):
    shortlist_id = request.form.get("shortlist", "")
    try:
        get_store().remove_from_shortlist(shortlist_id, resume_id)
    except NotFound:
        abort(404)
    if "stay" in request.form:                  # removed on the shortlist page
        flash("Removed from this shortlist. The resume is still in the library.", "success")
        return redirect(url_for("recruiter.shortlist", shortlist_id=shortlist_id, **_list_args()))
    return _back_to_detail(resume_id, "shortlists")


# ---- Comparison: the picked resumes are in the URL, nothing is stored ------------------------------------------

@bp.route("/compare", methods=["GET"])
@require_role(Role.RECRUITER)
def compare():
    """Stored facts side by side, in the order picked. No score and no ranking."""
    args = _library_args()
    ids = args.get("compare", [])
    resumes = get_store().get_resumes(ids)
    too_many = len(resumes) > MAX_COMPARE
    # Skills at least two of them have, the most common first. The letter case is that of the first resume.
    named = {s.lower(): s for r in reversed(resumes) for s in reversed(r.skills)}
    counts = Counter(s for r in resumes for s in dict.fromkeys(s.lower() for s in r.skills))
    return render_template("recruiter/compare.html", title="Compare candidates", args=args, origin=_origin(args), resumes=resumes,
                           education={} if too_many else {r.id: find_education(r.text) for r in resumes},
                           shared_skills=[named[s] for s, n in counts.most_common() if n > 1],
                           missing=len(ids) - len(resumes), too_many=too_many, max_compare=MAX_COMPARE,
                           without=lambda r: dict(args, compare=[i for i in args["compare"] if i != r.id])
                           ), 400 if too_many else 200
