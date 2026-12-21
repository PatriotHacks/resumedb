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

-- Original files: create a PRIVATE storage bucket named "resumes".
-- Path convention: <resume_id>/<filename>
--
-- Row Level Security: enable RLS on both tables and add policies once real
-- Supabase Auth is wired up (uploaders: insert/select own rows; recruiters:
-- select all; admins: all). Until then, only the server (service role key)
-- should talk to the database.
alter table people  enable row level security;
alter table resumes enable row level security;
