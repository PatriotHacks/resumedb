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
    to_tsvector('english',
      coalesce(candidate_name, '') || ' ' || coalesce(headline, '') || ' ' ||
      array_to_string(skills, ' ') || ' ' || coalesce(text, ''))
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
