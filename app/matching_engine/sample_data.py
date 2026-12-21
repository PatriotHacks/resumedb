"""Synthetic inputs and an example output for developing and testing an engine.

EVERYTHING here is invented: no real person, company or contact detail. Candidate ids are
opaque, as in a real request. Use `EXAMPLE_REQUEST` to try your engine and
`EXAMPLE_RESPONSE` as a picture of a valid answer.
"""
from __future__ import annotations

from .types import CandidateInput, CandidateResult, Criterion, EngineResponse, JobInput, MatchReason, MatchRequest

JOB_TEXT = """Senior Backend Engineer

Basic Qualifications
- 5+ years of experience
- Python and PostgreSQL
- Experience with at least two of the following: AWS, Docker, Kubernetes, Terraform.

Preferred Qualifications
- Redis
"""

CANDIDATES = (
    CandidateInput("cand-0001", "Senior Backend Engineer", ("Python", "PostgreSQL", "AWS", "Docker", "Redis"), 9.0,
                   "Senior Backend Engineer with 9 years of experience building APIs.\n"
                   "Python, PostgreSQL, AWS, Docker, Redis. Led a migration to containers."),
    CandidateInput("cand-0002", "Backend Developer", ("Python", "PostgreSQL", "Docker", "Kubernetes"), 6.0,
                   "Backend Developer, 6 years of experience. Python services on PostgreSQL, deployed with "
                   "Docker and Kubernetes."),
    CandidateInput("cand-0003", "Junior Python Developer", ("Python", "SQL"), 1.0,
                   "Junior Python Developer, 1 year of experience. Python scripts and SQL reports."),
    CandidateInput("cand-0004", "Backend Engineer", ("Python", "PostgreSQL"), 7.0,
                   "Backend Engineer, 7 years of experience. Python and PostgreSQL. "
                   "No professional AWS experience. No Docker, Kubernetes or Terraform."),
    CandidateInput("cand-0005", "Frontend Developer", ("JavaScript", "TypeScript", "React"), 6.0,
                   "Frontend Developer, 6 years of experience. JavaScript, TypeScript and React."),
    CandidateInput("cand-0006", "Accountant", ("Excel", "Budgeting"), 8.0,
                   "Accountant with 8 years of experience in budgeting and forecasting."),
    CandidateInput("cand-0007", "", (), None, ""),                       # an empty profile must not crash an engine
    CandidateInput("cand-0008", "Mechanical Engineer", (), 12.0,
                   "Mechanical Engineer, 12 years of experience. CAD and thermodynamics. Ünïcödé naïve café résumé."),
)

EXAMPLE_REQUEST = MatchRequest(job=JobInput(JOB_TEXT), candidates=CANDIDATES, top_n=5)

EXAMPLE_RESPONSE = EngineResponse(
    summary="Skills, years and role fit against the job's requirements.",
    notes=["cand-0007 had no resume text and was not scored."],
    criteria=[Criterion("Python", "must", 3.0), Criterion("PostgreSQL", "must", 3.0),
              Criterion("5+ years of experience", "must", 3.0),
              Criterion("At least 2 of: AWS, Docker, Kubernetes, Terraform", "must", 3.0), Criterion("Redis", "nice", 1.0)],
    ranking="by_score",
    results=[
        CandidateResult("cand-0001", 100.0, method="example",
                        reasons=[MatchReason("Python", "listed in skills", 1.0, "must"),
                                 MatchReason("PostgreSQL", "listed in skills", 1.0, "must"),
                                 MatchReason("5+ years of experience", "9 years", 1.0, "must"),
                                 MatchReason("At least 2 of: AWS, Docker, Kubernetes, Terraform",
                                             "has AWS and Docker (needs 2)", 1.0, "must"),
                                 MatchReason("Redis", "listed in skills", 1.0, "nice")]),
        CandidateResult("cand-0002", 91.7, method="example",
                        reasons=[MatchReason("Python", "listed in skills", 1.0, "must"),
                                 MatchReason("PostgreSQL", "listed in skills", 1.0, "must"),
                                 MatchReason("5+ years of experience", "6 years", 1.0, "must"),
                                 MatchReason("At least 2 of: AWS, Docker, Kubernetes, Terraform",
                                             "has Docker and Kubernetes (needs 2)", 1.0, "must")],
                        missing=[MatchReason("Redis", "not found", 0.0, "nice")]),
        CandidateResult("cand-0004", 60.0, method="example",
                        reasons=[MatchReason("Python", "listed in skills", 1.0, "must"),
                                 MatchReason("PostgreSQL", "listed in skills", 1.0, "must"),
                                 MatchReason("5+ years of experience", "7 years", 1.0, "must")],
                        missing=[MatchReason("At least 2 of: AWS, Docker, Kubernetes, Terraform",
                                             "the resume says it has none of these", 0.0, "must"),
                                 MatchReason("Redis", "not found", 0.0, "nice")]),
        CandidateResult("cand-0003", 23.0, method="example",
                        reasons=[MatchReason("Python", "listed in skills", 1.0, "must"),
                                 MatchReason("5+ years of experience", "1 year (partly)", 0.2, "must")],
                        missing=[MatchReason("PostgreSQL", "only SQL found", 0.0, "must")]),
    ],
)


# A two-candidate request/response small enough to print in docs/matcher-integration.md
# (tests/test_engine_docs.py keeps that page in sync with these).
DOC_EXAMPLE_REQUEST = MatchRequest(
    job=JobInput("Backend Engineer\n\nBasic Qualifications\n- Python and PostgreSQL\n- 5+ years of experience\n"),
    candidates=(
        CandidateInput("cand-0001", "Senior Backend Engineer", ("Python", "PostgreSQL"), 9.0,
                       "Senior Backend Engineer with 9 years of experience. Python and PostgreSQL."),
        CandidateInput("cand-0002", "Junior Python Developer", ("Python",), 1.0,
                       "Junior Python Developer, 1 year of experience. Python scripts."),
    ),
    top_n=5)

DOC_EXAMPLE_RESPONSE = EngineResponse(
    summary="Skills and years against the job's requirements.",
    notes=[],
    ranking="by_score",
    criteria=[Criterion("Python", "must", 3.0), Criterion("PostgreSQL", "must", 3.0),
              Criterion("5+ years of experience", "must", 3.0)],
    results=[
        CandidateResult("cand-0001", 100.0, method="My algorithm",
                        reasons=[MatchReason("Python", "listed in skills", 1.0, "must"),
                                 MatchReason("PostgreSQL", "listed in skills", 1.0, "must"),
                                 MatchReason("5+ years of experience", "9 years", 1.0, "must")]),
        CandidateResult("cand-0002", 41.7, method="My algorithm",
                        reasons=[MatchReason("Python", "listed in skills", 1.0, "must"),
                                 MatchReason("5+ years of experience", "1 year (partly)", 0.2, "must")],
                        missing=[MatchReason("PostgreSQL", "not found in the resume", 0.0, "must")]),
    ])
