# app/

All the Python code. Each sub-folder has one job.

- [`agent/`](agent/README.md) - the brain. Decides what to do next for each question.
- [`rag/`](rag/README.md) - the knowledge base. Puts documents in and searches them.
- [`tools/`](tools/README.md) - things the agent can use besides the knowledge base (web search).
- [`supabase/`](supabase/README.md) - accounts, saved chats and the locked audit tables (Supabase). Nothing else in the app talks to Supabase directly.
- [`control/`](control/README.md) - the staff portal's numbers: it reads the audit log for the Overview and Sessions pages (answers from saved chats, emails from Supabase), reads Pinecone for the Knowledge Base page, reads the saved evaluation runs (a Supabase table, or the files in `data/evals/`) for the Evaluation page, and asks each service how it is doing for the System Health page and the Overview's health strip. It only reads, except that the Evaluation page's buttons start the evaluation tool as a process of its own.
- [`api/`](api/README.md) - the web endpoints. No logic, it just hands work to the others.

Files here:

- `main.py` - starts the web app. Serves the API and the web pages (each page file with the security headers), trims the audit log, starts the background copy of audit records to Supabase, and warms up the knowledge base in the background. When the server stops, it first waits (up to 30 seconds) for answers that are still being made, then copies the last audit records.
- `config.py` - reads every setting from `.env`.
- `audit.py` - the audit trail. Every question leaves one record in a small SQLite file (`data/audit.db`): the question, who asked and in which chat, the decision path, the result (answered, busy or failed), how long it took, the tokens each model used, the router's decision, the time of each step, the evidence the grader saw and the sources cited (not the answer). Every document upload attempt is recorded too, with the reason when it failed, and so is every deletion of a document. `Run` collects it while the agent works (it times the live step events and passes them on untouched), and writing is best effort, so a problem with the log never costs a person their answer. A background worker then copies each record to the locked audit tables in Supabase (through `supabase/audit_store.py`), and keeps the record in the local file if Supabase cannot be reached. Rows older than `AUDIT_RETENTION_DAYS` (90) are deleted, in both places, at start-up and whenever a question is saved. `connect()` opens the file (and upgrades an older one in place): the staff portal's reports read through it too, on a connection that cannot write. A record also holds a fingerprint of the answer (never the answer), which is how staff see only what the assistant really said.
- `ratelimit.py` - the per-person rate limiter: sliding windows kept in memory, no extra service. It knows nothing about the web. `api/limits.py` joins it to the routes.
- `headers.py` - the security headers for the pages, mainly the Content-Security-Policy: what a page may load and run.

One rule: calls only go downhill. `api` can call `agent`, `rag`, `supabase`, `control` and `audit`. `control` can call `audit` (it reads the log) and `rag`, `tools` and `supabase` (to ask a service how it is doing, with calls that only read). `audit` can call `supabase` (to copy its records). `agent` can call `rag` and `tools`. Nothing calls back up (the one exception is `supabase/check.py`, a command-line check that runs our own routes to prove they work). So `control` never imports `api`. The [`evals/`](../evals/README.md) folder next to `app/` is a user of this code and not a part of it: it calls `agent`, `rag`, `supabase` and `config` to score them, and nothing in `app/` imports it. The portal only starts it as a process of its own (`control/evalruns.py`) and reads the files and the Supabase table it writes.
