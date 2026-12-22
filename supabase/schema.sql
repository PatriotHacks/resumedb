-- Supabase schema for Resume DB. NOT applied anywhere yet — for the client to
-- run in their own Supabase project when implementing app/data/supabase_store.py.
-- Columns mirror the dataclasses in app/data/models.py.

create table if not exists people (
  id          text primary key,
  name        text not null,
  email       text not null unique,
  role        text not null check (role in ('uploader', 'recruiter', 'admin')),
  created_at  timestamptz not null default now()
);

-- A generated column may only use IMMUTABLE functions, and array_to_string() is only
-- STABLE, so the generated expression goes through this immutable wrapper (the usual
-- workaround; it is safe here because the inputs are plain text). NOTE: this file has
-- not been run against a PostgreSQL instance yet; validate it on an empty staging database.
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

-- Original files: create a PRIVATE storage bucket named "resumes".
-- Path convention: <resume_id>/<filename>
--
-- Row Level Security: enable RLS on every table and add policies once real
-- Supabase Auth is wired up (uploaders: insert/select own rows; recruiters:
-- select all; admins: all; tags, notes and
-- shortlists: recruiters and admins only). Until then, only the server (service role key) should talk to the database.
alter table people  enable row level security;
alter table resumes enable row level security;
alter table resume_tags  enable row level security;
alter table resume_notes enable row level security;
alter table shortlists   enable row level security;
alter table shortlist_members enable row level security;
