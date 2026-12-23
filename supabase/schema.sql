-- Supabase schema for Resume DB. NOT applied anywhere yet — for the client to
-- run in their own Supabase project when implementing app/data/supabase_store.py.
-- Columns mirror the dataclasses in app/data/models.py.

create table if not exists people (
  id          text primary key,
  name        text not null,
  email       text not null unique,      -- as typed; look people up by email_key(), see supabase_store.py
  role        text not null check (role in ('uploader', 'recruiter', 'admin')),
  created_at  timestamptz not null default now()
);

-- A generated column may only use IMMUTABLE functions, and array_to_string() is only
-- STABLE, so the generated expression goes through this immutable wrapper (the usual
-- workaround; it is safe here because the inputs are plain text). NOTE: tests/test_schema.py applies this
-- file to a temporary PostgreSQL, but it has not been run on Supabase; validate it on an empty staging database.
create or replace function resume_search_text(candidate_name text, headline text, skills text[], body text)
returns text language sql immutable parallel safe as $$
  select coalesce(candidate_name, '') || ' ' || coalesce(headline, '') || ' ' ||
         coalesce(array_to_string(skills, ' '), '') || ' ' || coalesce(body, '')
$$;

create table if not exists resumes (
  id                text primary key,
  person_id         text references people(id) on delete set null,
  candidate_name    text not null,
  email             text not null default '',
  phone             text not null default '',
  location          text not null default '',
  headline          text not null default '',
  skills            text[] not null default '{}',
  years_experience  numeric,
  text              text not null,
  filename          text not null default '',
  file_type         text not null default '',
  source            text not null default 'upload',
  uploaded_at       timestamptz not null default now(),
  search            tsvector generated always as (
    to_tsvector('english', resume_search_text(candidate_name, headline, skills, text))
  ) stored
);

create index if not exists resumes_search_idx on resumes using gin (search);

-- SHA-256 of the original file, to find byte-identical uploads. Null when there is no file or it has not been
-- hashed yet. Not unique: the same file may be stored again on purpose with corrected details.
alter table resumes add column if not exists file_sha256 text check (file_sha256 ~ '^[0-9a-f]{64}$');
create index if not exists resumes_file_sha256_idx on resumes (file_sha256);

-- Recruiter tags and notes. They are kept out of `resumes` on purpose: matching engines are given
-- data built from that table only. Both go when the resume is deleted.
create table if not exists resume_tags (
  resume_id   text not null references resumes(id) on delete cascade,
  tag         text not null check (char_length(tag) between 1 and 40),
  tag_key     text not null,             -- the tag in case-folded form, set by the app
  created_at  timestamptz not null default now(),
  primary key (resume_id, tag_key)       -- no duplicate tags on a resume, whatever the letter case
);

create index if not exists resume_tags_key_idx on resume_tags (tag_key);

create table if not exists resume_notes (
  id          text primary key,
  resume_id   text not null references resumes(id) on delete cascade,
  body        text not null check (char_length(body) between 1 and 4000),
  author      text not null default '',  -- verified user id; '' = written in preview mode
  updated_by  text not null default '',
  created_at  timestamptz not null default now(),
  updated_at  timestamptz                -- null until the note is edited
);

create index if not exists resume_notes_resume_idx on resume_notes (resume_id, created_at desc);

-- Shortlists, shared by all recruiters and admins. Deleting a resume or a shortlist removes the
-- membership only. The app enforces the limit of 100 resumes per list.
create table if not exists shortlists (
  id          text primary key,
  name        text not null check (char_length(name) between 1 and 80),
  name_key    text not null unique,      -- the name in case-folded form, set by the app
  created_at  timestamptz not null default now()
);

create table if not exists shortlist_members (
  shortlist_id  text not null references shortlists(id) on delete cascade,
  resume_id     text not null references resumes(id) on delete cascade,
  added_at      timestamptz not null default now(),
  primary key (shortlist_id, resume_id)  -- a resume is in a list once
);

create index if not exists shortlist_members_resume_idx on shortlist_members (resume_id);

-- Saved job descriptions, shared by all recruiters and admins.
create table if not exists saved_jobs (
  id           text primary key,
  title        text not null check (char_length(title) between 1 and 120),
  description  text not null check (char_length(description) between 1 and 200000),
  created_by   text not null default '',  -- verified user id; '' = created in preview mode
  created_at   timestamptz not null default now(),
  updated_at   timestamptz                -- null until the job is edited
);

create index if not exists saved_jobs_recent_idx on saved_jobs ((coalesce(updated_at, created_at)) desc, id desc);

-- Matching results a recruiter chose to keep. They are snapshots: job title and text are copied, so a result
-- outlives its job, which only loses the link.
-- Every id a result was ever saved under. Rows are never deleted: a save inserts its id here first, so a copy
-- of a deleted result can't be saved again, and two saves of one result wait for each other.
create table if not exists saved_match_ids (
  id        text primary key,
  saved_at  timestamptz not null default now()
);

create table if not exists saved_matches (
  id              text primary key references saved_match_ids(id),
  title           text not null,
  job_text        text not null default '',  -- as matched, contact details removed; '' if it was not kept
  job_id          text references saved_jobs(id) on delete set null,
  engine_id       text not null,
  engine_label    text not null,
  engine_version  text not null default '',
  method          text not null default '',
  notes           jsonb not null default '[]',
  criteria        jsonb not null default '[]',  -- {label, importance, weight}; an engine's labels only if they quote the job
  considered      integer not null default 0,
  held_back       integer not null default 0,
  saved_by        text not null default '',
  matched_at      timestamptz not null,
  saved_at        timestamptz not null default now()
);

create index if not exists saved_matches_recent_idx on saved_matches (matched_at desc, id desc);
create index if not exists saved_matches_job_idx on saved_matches (job_id);

-- What stays of a candidate after the resume is deleted: rank and score, in the app's own words only. The link
-- to the resume is in saved_match_evidence and nowhere else, so the two can't name different resumes.
create table if not exists saved_match_candidates (
  match_id       text not null references saved_matches(id) on delete cascade,
  rank           integer not null,
  display_score  text not null,
  meter_value    numeric not null,
  "group"        text not null default '',
  group_note     text not null default '',
  score_kind     text not null default '',
  source         text not null default '',
  source_label   text not null default '',
  primary key (match_id, rank)
);

-- Which resume a candidate was, and the explanations that quote it: deleted with the resume. Text written by an
-- engine or AI is never stored, because it could quote another resume (app/services/matching/history.py). A candidate
-- without a row here is a deleted one.
create table if not exists saved_match_evidence (
  match_id   text not null,
  rank       integer not null,
  resume_id  text not null references resumes(id) on delete cascade,
  note       text not null default '',
  met        jsonb not null default '[]',
  missing    jsonb not null default '[]',
  primary key (match_id, rank),
  unique (match_id, resume_id),
  foreign key (match_id, rank) references saved_match_candidates (match_id, rank) on delete cascade
);

create index if not exists saved_match_evidence_resume_idx on saved_match_evidence (resume_id);

-- Recruiters' shared opinion of one candidate in a saved result: at most one row each, no free text. It hangs on the
-- evidence row, so it is deleted with the resume or the result, and a deleted candidate can't get any. Removing an
-- opinion sets it to '' and raises the revision, so a page opened earlier can't bring it back.
create table if not exists saved_match_feedback (
  match_id    text not null,
  rank        integer not null,
  assessment  text not null check (assessment in ('', 'appropriate', 'overrated', 'underrated', 'uncertain')),
  revision    integer not null check (revision > 0),
  updated_by  text not null default '',  -- verified user id; '' = preview mode
  updated_at  timestamptz,               -- null only when removed
  primary key (match_id, rank),
  foreign key (match_id, rank) references saved_match_evidence (match_id, rank) on delete cascade,
  check (case when assessment = '' then updated_by = '' and updated_at is null else updated_at is not null end)
);

-- Original files: create a PRIVATE storage bucket named "resumes".
-- Path convention: <resume_id>/<filename>
--
-- Row Level Security: enable RLS on every table and add policies once real
-- Supabase Auth is wired up (uploaders: insert/select own rows; recruiters:
-- select all; admins: all; tags, notes, shortlists, saved jobs
-- saved results and feedback: recruiters and admins only). Until then, only the server (service role key) should talk to the database.
alter table people  enable row level security;
alter table resumes enable row level security;
alter table resume_tags  enable row level security;
alter table resume_notes enable row level security;
alter table shortlists   enable row level security;
alter table shortlist_members enable row level security;
alter table saved_jobs    enable row level security;
alter table saved_match_ids enable row level security;
alter table saved_matches enable row level security;
alter table saved_match_candidates enable row level security;
alter table saved_match_evidence   enable row level security;
alter table saved_match_feedback   enable row level security;
