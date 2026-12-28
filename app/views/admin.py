"""Admin tab (inside the recruiter view): manage people and their roles.

Admins can list people, add a person, change a person's role and remove a
person. Every POST follows the Post/Redirect/Get pattern: it does its work,
flashes a message and redirects back to the people list.

Safety rule: the system must always keep at least one admin, so removing or
demoting the last admin is refused.
"""
from __future__ import annotations

from collections import Counter

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from app.auth import require_role
from app.data import LastAdminError, NotFound, get_store
from app.data.models import Role
from app.services.letters import search_form
from app.validation import MAX_EMAIL, MAX_NAME, clamp_query, email_error, name_error

bp = Blueprint("admin", __name__, url_prefix="/recruiter/admin")

# Messages shown after a redirect wait in the session cookie, which its browser can read: no names or emails in them.


def _admin_count(people) -> int:
    return sum(1 for p in people if p.role == Role.ADMIN)


def _get_person_or_404(person_id):
    try:
        return get_store().get_person(person_id)
    except NotFound:
        abort(404)


def _back():
    """Redirect to the people list, keeping any active filters."""
    args = {k: v for k, v in (("role", request.args.get("role")),
                              ("q", clamp_query(request.args.get("q", "")))) if v}
    return redirect(url_for("admin.index", **args))


@bp.route("/", methods=["GET"])
@require_role()  # admin only
def index():
    return _people_page({"name": "", "email": "", "role": Role.UPLOADER.value})


def _people_page(form, adding=False):
    store = get_store()
    people = store.list_people()
    admin_count = _admin_count(people)

    # Number of resumes linked to each person.
    resume_counts = Counter(r.person_id for r in store.list_resumes() if r.person_id)

    # Optional filters: ?role=<role> and ?q=<text in name or email>.
    role_filter = request.args.get("role", "")
    if role_filter not in {r.value for r in Role}:
        role_filter = ""
    q = clamp_query(request.args.get("q", ""))
    shown = people
    if role_filter:
        shown = [p for p in shown if p.role.value == role_filter]
    if q:
        needle = search_form(q)
        shown = [p for p in shown if needle in search_form(p.name) or needle in search_form(p.email)]

    return render_template(
        "admin/index.html",
        title="People & roles",
        people=shown,
        total=len(people),
        admin_count=admin_count,
        resume_counts=resume_counts,
        roles=[r.value for r in Role],
        role_filter=role_filter,
        q=q,
        form=form,
        adding=adding,          # a refused form stays open
    )


@bp.route("/people", methods=["POST"])
@require_role()
def add_person():
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip()
    role_value = request.form.get("role", Role.UPLOADER.value)

    errors = [e for e in (
        name_error(name),
        email_error(email, invalid_message="Email doesn't look valid (expected something like name@example.com)."),
    ) if e]
    try:
        role = Role.parse(role_value)
    except ValueError:
        errors.append("Please choose a valid role.")
        role_value = Role.UPLOADER.value

    if not errors:
        try:
            get_store().add_person(name, email, role)
        except ValueError as exc:  # e.g. duplicate email
            errors.append(str(exc))

    if errors:
        for e in errors:
            flash(e, "error")
        # Shown directly, not after a redirect: what was typed doesn't belong in the session cookie.
        return _people_page({"name": name[:MAX_NAME], "email": email[:MAX_EMAIL], "role": role_value}, adding=True), 400

    flash(f"Person added as {role.value}.", "success")
    return _back()


@bp.route("/people/<person_id>/role", methods=["POST"])
@require_role()
def set_role(person_id):
    person = _get_person_or_404(person_id)
    try:
        new_role = Role.parse(request.form.get("role", ""))
    except ValueError:
        flash("Please choose a valid role.", "error")
        return _back()

    if new_role == person.role:
        flash(f"That person is already {new_role.value}.", "info")
        return _back()

    store = get_store()
    if person.role == Role.ADMIN and _admin_count(store.list_people()) <= 1:
        flash("The last admin can't be demoted. Make someone else an admin first.", "error")
        return _back()

    try:
        store.set_role(person.id, new_role)
    except LastAdminError:               # someone else changed admins since the check above
        flash("The last admin can't be demoted. Make someone else an admin first.", "error")
        return _back()
    except NotFound:                     # someone else removed that person since the check above
        abort(404)
    flash(f"Role changed to {new_role.value}.", "success")
    return _back()


@bp.route("/people/<person_id>/delete", methods=["POST"])
@require_role()
def remove_person(person_id):
    person = _get_person_or_404(person_id)
    store = get_store()
    if person.role == Role.ADMIN and _admin_count(store.list_people()) <= 1:
        flash("The last admin can't be removed. Make someone else an admin first.", "error")
        return _back()

    try:
        store.remove_person(person.id)
    except LastAdminError:
        flash("The last admin can't be removed. Make someone else an admin first.", "error")
        return _back()
    except NotFound:
        abort(404)
    flash("Person removed. Their resumes are still in the library.", "success")
    return _back()
