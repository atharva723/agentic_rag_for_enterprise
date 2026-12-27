-- NovaRetail IT Support Copilot: the audit tables. Read them with SQL in the Supabase SQL editor. (The staff portal reads the local file.)
--
-- How to use: Supabase dashboard > SQL Editor > New query > paste this whole file > Run.
-- The last line shows both tables with rls_on = true and policies = 0. It is safe to run again: it only creates what is
-- missing and replaces its own grants. Then, from the project folder:  python -m app.supabase.check
--
-- Who may touch these tables (this is different from schema.sql, where each user owns their own rows):
--   anon           = nobody signed in (the publishable key alone)      -> no access at all
--   authenticated  = a signed-in user (publishable key + their token)  -> no access at all, not even to their own questions
--   service_role   = the secret key, used only by app/supabase/audit_store.py on our server -> select, insert, delete
-- Row-level security is on and there is NO policy on purpose. So even if a grant were added by mistake, a browser could not read or
-- change the audit trail. Nothing can update a record: the trail is add-only. Records are deleted when they expire, and when their
-- person deletes their account.

-- One row per question the agent was asked ----------------------------------------------------------------------------
create table if not exists public.query_audit (
  id              uuid primary key,   -- made by the app (the same id the record has in data/audit.db), so sending a record twice never doubles it
  created_at      timestamptz not null,
  question        text not null,      -- as typed
  source_used     text not null,      -- private_kb | web_search | direct | fallback, or none when the run failed
  status          text not null default 'ok' check (status in ('ok', 'busy', 'error')),  -- busy = the AI service said no
  trace           jsonb not null default '[]'::jsonb,  -- the decision path, a list of lines
  user_id         uuid,               -- no foreign key: the app deletes a person's rows itself when their account is deleted
  conversation_id uuid,
  latency_ms      integer,
  tokens          jsonb,              -- {"model name": tokens used}
  detail          jsonb,              -- {"steps": [...], "decision": {...}, "evidence": [...], "citations": [...]}
  error           text,
  web_requested   boolean not null default false  -- the person had the Web search button on
);

-- One row per document upload attempt, and per document deleted from the knowledge base --------------------------------------
create table if not exists public.ingest_log (
  id          uuid primary key,
  created_at  timestamptz not null,
  file_name   text not null,
  size_bytes  bigint,
  status      text not null check (status in ('ok', 'rejected', 'failed', 'deleted')),  -- rejected = refused before reading it (type, size). deleted = staff removed it
  chunks      integer,
  error       text,
  duration_ms integer
);

-- A table made by an earlier version of this file only allows ok, rejected and failed. Allow "deleted" as well. Safe to run again.
do $$
declare found record;
begin
  for found in
    select conname from pg_constraint
    where conrelid = 'public.ingest_log'::regclass and contype = 'c' and pg_get_constraintdef(oid) like '%status%'
  loop
    execute format('alter table public.ingest_log drop constraint %I', found.conname);
  end loop;
end $$;
alter table public.ingest_log add constraint ingest_log_status_check check (status in ('ok', 'rejected', 'failed', 'deleted'));

comment on table public.query_audit is 'Every question the agent was asked and how it went. Written by our server with the secret key; no other role can touch it.';
comment on table public.ingest_log is 'Every document upload attempt, and every document deleted from the knowledge base, with the reason when it failed. Written by our server with the secret key; no other role can touch it.';

create index if not exists query_audit_created_idx on public.query_audit (created_at desc);
create index if not exists query_audit_user_idx    on public.query_audit (user_id, created_at desc);
create index if not exists ingest_log_created_idx  on public.ingest_log (created_at desc);

-- Who may do what ------------------------------------------------------------------------------------------------------
alter table public.query_audit enable row level security;
alter table public.ingest_log  enable row level security;

-- Start from nothing, whatever this project's defaults were, then give the server only what it needs.
revoke all on public.query_audit, public.ingest_log from anon, authenticated, service_role;
grant select, insert, delete on public.query_audit, public.ingest_log to service_role;  -- delete: retention, and account deletion

-- The API learns about new tables by itself, but this makes it certain.
notify pgrst, 'reload schema';

-- Check: both tables should show rls_on = true and policies = 0 ---------------------------------------------------------
select c.relname as "table",
       c.relrowsecurity as rls_on,
       (select count(*) from pg_policies p where p.schemaname = 'public' and p.tablename = c.relname) as policies
from pg_class c
where c.relnamespace = 'public'::regnamespace and c.relname in ('query_audit', 'ingest_log')
order by c.relname;
