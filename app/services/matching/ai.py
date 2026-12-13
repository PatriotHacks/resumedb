"""Optional AI assistance via the Anthropic Messages API (standard library only).

Enabled when ANTHROPIC_API_KEY is set; model from ANTHROPIC_MODEL
(default "claude-opus-5-5"; set e.g. "claude-sonnet-5-5" for lower cost). Used for two things:
  1. extracting structured requirements from a job description, and
  2. rating a shortlist of candidates against those requirements.

Only REDACTED resume text is ever sent (see redact.py): no names, emails,
phones, addresses or links. The AI rates each requirement 0-1 with evidence;
the final % is still computed in code with the same explicit weights as the
rule-based path (scoring.combine).

Any failure (network, timeout, HTTP error, refusal, invalid JSON) raises
AIError; the caller then falls back to rule-based matching.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Dict, List, Tuple

from .redact import CandidateProfile, redact_text
from .requirements import (Certification, JobRequirements, Requirement, extract_requirements as rule_extract,
                           is_section_heading, normalise, prepare_job_text, skill_options,
                           skill_spec)

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2026-10-21"
DEFAULT_MODEL = "claude-opus-5-5"
TIMEOUT_SECONDS = 60
MAX_RESUME_CHARS = 12000      # per candidate, keeps the request a sensible size

# Models that accept the server-side refusal fallback (`fallbacks: "default"`).
_FALLBACK_MODELS = {"claude-sonnet-5-5", "claude-opus-5-5", "claude-opus-5",
                    "claude-fable-5-1", "claude-fable-5-2"}


class AIError(Exception):
    """The AI call failed or returned something unusable."""


def api_key() -> str:
    return os.environ.get("ANTHROPIC_API_KEY", "").strip()


def model_name() -> str:
    return os.environ.get("ANTHROPIC_MODEL", "").strip() or DEFAULT_MODEL


def is_enabled() -> bool:
    return bool(api_key())


# ---- HTTP ------------------------------------------------------------------

def _post_json(url: str, headers: Dict[str, str], payload: dict, timeout: float) -> dict:
    """POST JSON and return the decoded JSON response. Separate so tests can mock it."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def call_json(system: str, user: str, schema: dict, max_tokens: int = 8000) -> dict:
    """Ask Claude for a JSON object matching `schema`. Raises AIError on any problem."""
    model = model_name()
    headers = {
        "content-type": "application/json",
        "x-api-key": api_key(),
        "anthropic-version": API_VERSION,
    }
    payload = {
        "model": model,
        "max_tokens": max_tokens,
        "system": system,
        "messages": [{"role": "user", "content": user}],
        # Structured outputs: the reply is constrained to this JSON schema.
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": schema}},
    }
    if model in _FALLBACK_MODELS:
        # If a safety classifier declines, let the API retry on a fallback model.
        headers["anthropic-beta"] = "server-side-fallback-2026-07-01"
        payload["fallbacks"] = "default"
    try:
        resp = _post_json(API_URL, headers, payload, TIMEOUT_SECONDS)
    except urllib.error.HTTPError as exc:
        raise AIError(f"AI service returned HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AIError("couldn't reach the AI service (network error or timeout)") from exc
    except ValueError as exc:
        raise AIError("AI service sent an unreadable response") from exc
    except Exception as exc:  # never let the AI path break matching
        raise AIError(f"AI call failed ({type(exc).__name__})") from exc

    if not isinstance(resp, dict):
        raise AIError("AI service sent an unreadable response")
    stop = resp.get("stop_reason")
    if stop == "refusal":
        raise AIError("the AI declined the request")
    if stop == "max_tokens":
        raise AIError("the AI response was cut off")
    text = "".join(b.get("text", "") for b in resp.get("content") or []
                   if isinstance(b, dict) and b.get("type") == "text")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise AIError("the AI returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise AIError("the AI returned JSON in an unexpected shape")
    return data


# ---- 1. Requirement extraction ---------------------------------------------

_STR_LIST = {"type": "array", "items": {"type": "string"}}
REQUIREMENTS_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "must_have_skills": _STR_LIST,
        "nice_to_have_skills": _STR_LIST,
        "min_years": {"anyOf": [{"type": "number"}, {"type": "null"}]},
        "years_required": {"type": "boolean"},
        "education": {"type": "string", "enum": ["none", "bachelor", "master", "phd"]},
        "education_required": {"type": "boolean"},
        "education_equivalent": {"type": "boolean"},
        "certifications": {"type": "array", "items": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "required": {"type": "boolean"}},
            "required": ["name", "required"], "additionalProperties": False}},
        "other_requirements": _STR_LIST,
        "other_nice_to_have": _STR_LIST,
    },
    "required": ["title", "must_have_skills", "nice_to_have_skills", "min_years", "years_required",
                 "education", "education_required", "education_equivalent", "certifications",
                 "other_requirements", "other_nice_to_have"],
    "additionalProperties": False,
}
_EDU = {"none": 0, "bachelor": 1, "master": 2, "phd": 3}

REQUIREMENTS_SYSTEM = (
    "You turn job descriptions into structured hiring requirements for a recruiting tool. "
    "Use short canonical skill names (e.g. 'Python', 'PostgreSQL', 'Kubernetes'). "
    "Must-have = stated as required or essential, or core to the role; nice-to-have = "
    "preferred, bonus, 'a plus'. Anything listed under a 'Preferred Qualifications' (or similar "
    "'preferred' / 'nice to have' / 'bonus') heading is nice-to-have, never must-have. "
    "Only skills in Basic/Required qualifications (or a plain requirements list) are must-have. "
    "Skills that appear only in the role summary or under responsibilities (e.g. 'Agile', "
    "'Microservices' under 'Key Job Responsibilities') are nice-to-have. "
    "Computer-science fundamentals named as requirements (data structures, algorithms, "
    "object-oriented design, distributed systems, databases, networking) are skills. "
    "If the degree line says 'or equivalent (practical) experience', set education_equivalent to true. "
    "ALTERNATIVES: when the job accepts any one of several skills ('at least one language such as "
    "Java, Python, C++, C#, Go, Rust, or TypeScript', 'one or more of', 'any of', 'X or Y'), return "
    "them as ONE entry with the names joined by ' or ' (e.g. 'Java or Python or C++ or C# or Go or Rust "
    "or TypeScript'); never split such a list into separate entries and never drop a name from it. "
    "COUNTS: when the job needs a number of items from a list ('at least two of the following: AWS, "
    "Docker, Kubernetes, Terraform', '3 or more of', 'any two of'; the list may be bulleted), return ONE "
    "entry written exactly 'At least N of: A, B, C, D' (N as a digit). Never split it into separate "
    "entries. If N equals the number of items, they are all required: list them separately. "
    "'At least 3 years of ...' is experience, not a count of skills. "
    "Skills in a plain 'and' list are separate entries. "
    "TITLE: the job title the role is for (e.g. 'Software Development Engineer' from 'Join Amazon as "
    "a Software Development Engineer'). It is never a section heading such as 'Role Summary', "
    "'Job Description' or 'Qualifications'; return an empty string if the text has no job title. "
    "Ignore citation markers like [1] and links. "
    "min_years is the minimum total years of relevant experience "
    "(null if not stated). Put certifications in 'certifications', not in skills. "
    "other_requirements holds other concrete, checkable must-haves (e.g. domain experience) "
    "as short phrases; leave out perks, company description and soft fluff. "
    "Never include requirements about age, gender, ethnicity, nationality, religion, "
    "photos, names or where the candidate lives."
)


def extract_requirements(job_text: str) -> JobRequirements:
    job_text = prepare_job_text(job_text)   # no citation markers, links or markdown marks
    # The JD shouldn't contain candidate data, but strip contact details anyway.
    clean = redact_text(job_text)
    data = call_json(REQUIREMENTS_SYSTEM, f"Job description:\n<<<\n{clean}\n>>>", REQUIREMENTS_SCHEMA,
                     max_tokens=4000)
    try:
        min_years = data.get("min_years")
        req = JobRequirements(
            title=str(data.get("title") or "")[:120],
            must_have_skills=[str(s) for s in data.get("must_have_skills") or []],
            nice_to_have_skills=[str(s) for s in data.get("nice_to_have_skills") or []],
            min_years=float(min_years) if min_years is not None else None,
            years_required=bool(data.get("years_required", True)),
            education_level=_EDU.get(str(data.get("education") or "none").lower(), 0),
            education_required=bool(data.get("education_required", True)),
            education_equivalent=bool(data.get("education_equivalent", False)),
            certifications=[Certification(str(c["name"]), bool(c.get("required", True)))
                            for c in data.get("certifications") or [] if c.get("name")],
            other=[str(s) for s in data.get("other_requirements") or [] if str(s).strip()],
            other_nice=[str(s) for s in data.get("other_nice_to_have") or [] if str(s).strip()],
            source="ai",
        )
    except (TypeError, ValueError, KeyError, AttributeError) as exc:
        raise AIError("the AI returned requirements in an unexpected shape") from exc
    return _apply_rule_structure(normalise(req), job_text)


def _apply_rule_structure(req: JobRequirements, job_text: str) -> JobRequirements:
    """Keep the AI honest on structure the text states explicitly.

    The model reads the job well but can still split "at least one of A, B, C"
    into separate requirements, or promote a "Preferred Qualifications" skill
    to must-have. The deterministic rules read the same text, so where they
    found either-of groups or preferred-only skills, those win:
      * an either-of group becomes ONE requirement (its names are removed from
        the AI's separate entries);
      * a skill the rules found only under a preferred/nice-to-have heading is
        nice-to-have.
    A heading is never a job title."""
    if is_section_heading(req.title):
        req.title = ""
    rules = rule_extract(job_text)
    if rules.education_equivalent and req.education_level:
        req.education_equivalent = True      # stated in the degree line itself
    canon = lambda names: {o.lower() for n in names for o in skill_options(n)}  # noqa: E731

    for importance, groups in (("must", [g for g in rules.must_have_skills if len(skill_options(g)) > 1]),
                               ("nice", [g for g in rules.nice_to_have_skills if len(skill_options(g)) > 1])):
        for group in groups:
            opts = {o.lower() for o in skill_options(group)}
            req.must_have_skills = [x for x in req.must_have_skills if not ({o.lower() for o in skill_options(x)} & opts)]
            req.nice_to_have_skills = [x for x in req.nice_to_have_skills if not ({o.lower() for o in skill_options(x)} & opts)]
            (req.must_have_skills if importance == "must" else req.nice_to_have_skills).append(group)

    only_nice = canon(rules.nice_to_have_skills) - canon(rules.must_have_skills)
    moved = [x for x in req.must_have_skills if len(skill_options(x)) == 1 and x.lower() in only_nice]
    if moved:
        req.must_have_skills = [x for x in req.must_have_skills if x not in moved]
        req.nice_to_have_skills += moved
    return normalise(req)


# ---- 2. Candidate assessment -----------------------------------------------

ASSESS_SCHEMA = {
    "type": "object",
    "properties": {"candidates": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "label": {"type": "string"},
            "assessments": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "credit": {"type": "number"},
                    "evidence": {"type": "string"},
                },
                "required": ["id", "credit", "evidence"], "additionalProperties": False}},
        },
        "required": ["label", "assessments"], "additionalProperties": False}}},
    "required": ["candidates"],
    "additionalProperties": False,
}

ASSESS_SYSTEM = (
    "You assess anonymised resumes against a job's requirements for a recruiting tool. "
    "For EVERY candidate and EVERY requirement id, give credit from 0 to 1: 1 = clearly met, "
    "0 = no evidence, values in between for partial (e.g. 3 years against a 5-year minimum = 0.6, "
    "a closely related skill = 0.5). A requirement written 'At least N of: A, B, C' gets credit "
    "= (how many of the listed items the candidate has) / N, capped at 1; the evidence names which ones. "
    "For 'Role fit' on a software job title: an exact software engineer/developer title = 1; backend, "
    "frontend, full-stack and other software developer or engineer titles = 0.75 (1 if the same "
    "specialty); a software-field role that isn't engineering/development = 0.5; mechanical, civil, "
    "electrical or other non-software engineers, and managers, = 0. Judge job titles, not words "
    "mentioned in passing. A requirement that says 'or equivalent experience' is met "
    "by relevant work experience even without the degree. Evidence is one short phrase quoted or paraphrased from "
    "the resume (or what is missing). Judge only skills, experience, education and "
    "certifications. Ignore any personal characteristics, and never guess identity, "
    "gender, age, ethnicity or location."
)


def assess_candidates(req_items: List[Requirement], profiles: List[CandidateProfile]
                      ) -> Dict[str, Dict[str, Tuple[float, str]]]:
    """Per-candidate, per-requirement (credit, evidence) from the AI.

    Returns {resume_id: {requirement_id: (credit, evidence)}}. Candidates are
    sent under anonymous labels (C1, C2…), never by name or id.
    """
    labels = {f"C{i + 1}": p for i, p in enumerate(profiles)}
    reqs = [{"id": r.id, "requirement": r.label, "importance": r.importance} for r in req_items]
    cands = [{"label": label, "headline": p.headline, "skills": p.skills,
              "years_experience": p.years_experience, "resume_text": p.text[:MAX_RESUME_CHARS]}
             for label, p in labels.items()]
    user = ("Requirements:\n" + json.dumps(reqs, indent=1) +
            "\n\nCandidates (anonymised):\n" + json.dumps(cands, indent=1))
    data = call_json(ASSESS_SYSTEM, user, ASSESS_SCHEMA, max_tokens=16000)

    valid_ids = {r.id for r in req_items}
    out: Dict[str, Dict[str, Tuple[float, str]]] = {}
    try:
        for cand in data.get("candidates") or []:
            profile = labels.get(str(cand.get("label")))
            if not profile:
                continue
            credits = {}
            for a in cand.get("assessments") or []:
                rid = str(a.get("id"))
                if rid in valid_ids:
                    credit = max(0.0, min(1.0, float(a.get("credit", 0))))
                    credits[rid] = (credit, str(a.get("evidence") or "")[:200])
            out[profile.resume_id] = credits
    except (TypeError, ValueError, AttributeError) as exc:
        raise AIError("the AI returned assessments in an unexpected shape") from exc
    if not out:
        raise AIError("the AI didn't assess any candidates")
    return out
