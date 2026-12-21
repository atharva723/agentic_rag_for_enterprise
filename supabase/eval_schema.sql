-- NovaRetail IT Support Copilot: the evaluation runs. One row for each run of `python -m evals`, so you can see how the quality of the assistant
-- changes over time. Read them with SQL in the Supabase SQL editor, or on the Staff Portal's Evaluation page.
--
-- How to use: Supabase dashboard > SQL Editor > New query > paste this whole file > Run.
-- The last line shows the table with rls_on = true and policies = 0. It is safe to run again: it only creates what is missing and
-- replaces its own grants. The runs are copied here by `python -m evals` (and `python -m evals --sync` copies the ones still missing).
-- Without this table everything still works: each run is also saved as a file in data/evals/, and the page reads those files.
--
-- Who may touch this table (the same rules as the audit tables, see audit_schema.sql):
--   anon           = nobody signed in (the publishable key alone)      -> no access at all
--   authenticated  = a signed-in user (publishable key + their token)  -> no access at all
--   service_role   = the secret key, used only by app/supabase/audit_store.py on our server and by the evaluation tool -> select, insert
-- Row-level security is on and there is NO policy on purpose, so even a grant added by mistake could not open the table to a browser.
-- Nothing updates or deletes a run: the history only grows. (You can delete rows yourself in the SQL editor.)

create table if not exists public.eval_runs (
  id             text primary key,   -- the saved run's file name without .json, e.g. agent-20261221T151100Z, so sending a run twice never doubles it
  kind           text not null check (kind in ('retrieval', 'agent')),  -- retrieval = does the search find the right documents. agent = the whole agent answers
  started_at     timestamptz not null,
  seconds        numeric,            -- how long the run took
  note           text not null default '',   -- the --note label: what you changed before this run
  questions      integer not null default 0, -- how many questions were scored

  -- the search check (kind = retrieval): each number is between 0 and 1, and higher is better
  k              integer,            -- how many chunks of each search were scored
  recall_at_k    numeric,            -- how many of the right files were found
  precision_at_k numeric,            -- how many of the chunks came from a right file
  mrr            numeric,            -- how early the first right chunk came (1 = always first)

  -- the agent check (kind = agent): counts of questions
  passed         integer,            -- questions that broke no rule
  right_path     integer,            -- questions that took the expected path
  right_files    integer,            -- company questions that cited every expected file...
  facts_present  integer,            -- ...and whose answer held every expected fact
  kb_questions   integer,            -- how many questions right_files and facts_present are counted over
  clean          integer,            -- questions with nothing in the answer that must not be there
  tokens         integer,            -- all the tokens the run used, every model together

  -- the AI judge (python -m evals --agent --judge): the mean of the scores, each from 1 to 5, over the answers it judged
  judged         integer,
  faithfulness   numeric,            -- is every claim supported by the evidence?
  relevance      numeric,            -- does the answer address the question?
  correctness    numeric,            -- does it state the expected facts?
  hallucinated   integer,            -- answers with a faithfulness of 1 or 2: possibly made up

  -- everything, as the run was saved
  config         jsonb not null default '{}'::jsonb,   -- the models, top_k, the index and how many chunks it held
  scores         jsonb not null default '{}'::jsonb,
  cases          jsonb not null default '[]'::jsonb,   -- one entry for each question
  stopped        text,               -- why the run ended early, if it did
  not_run        jsonb not null default '[]'::jsonb,
  created_at     timestamptz not null default now()    -- when the row was added (started_at is when the run began)
);

comment on table public.eval_runs is 'One row for each run of the evaluation tool (python -m evals). Written by the tool and read by our server with the secret key; no other role can touch it.';

create index if not exists eval_runs_kind_started_idx on public.eval_runs (kind, started_at desc);

-- Who may do what ------------------------------------------------------------------------------------------------------
alter table public.eval_runs enable row level security;

-- Start from nothing, whatever this project's defaults were, then give the server only what it needs.
revoke all on public.eval_runs from anon, authenticated, service_role;
grant select, insert on public.eval_runs to service_role;

-- The API learns about new tables by itself, but this makes it certain.
notify pgrst, 'reload schema';

-- Check: the table should show rls_on = true and policies = 0 ----------------------------------------------------------
select c.relname as "table",
       c.relrowsecurity as rls_on,
       (select count(*) from pg_policies p where p.schemaname = 'public' and p.tablename = c.relname) as policies
from pg_class c
where c.relnamespace = 'public'::regnamespace and c.relname = 'eval_runs';
