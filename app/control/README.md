# control/

The staff portal's numbers. It reads the audit log (and Pinecone, for the document list, and the saved evaluation runs) and works out what the **Overview**, **Sessions** (and its chat view), **Knowledge Base** and **Evaluation** pages show, and it asks each service how it is doing for the **System Health** page and the Overview's health strip. It only reads, with two exceptions: `evalruns.start()` starts an evaluation and `evalruns.sync()` copies saved runs to Supabase. It never changes a record (marking a question as reviewed is `audit.set_reviewed`), and the routes that serve it (`app/api/control.py`) need a staff or admin account.

- `runs.py` - what the audit log says about the questions:
  - `overview(days, tz_minutes)` - the Overview page: how many questions and how they ended (`confirmed` = answered with evidence, AI busy, error), where the answers came from, the average and slowest answer time, a count for every day (answered, the not-confirmed part, failed), and the latest 8 questions.
  - `usage_since(moment, extra)` - the Groq tokens per model since then, plus `extra` (the evaluation runs), and the daily limit.
  - `outcome_of(status, source)` - the one word for how a question ended: `company_docs`, `web`, `chat`, `unconfirmed`, `busy` or `error`.
  - `match(...)` - the filters of every list as SQL (period or dates, person, words, outcome, tokens), so a filter means the same everywhere.
  - `executions(...)` - one page of questions, newest first. `total` counts every match, and `next` is where the page after this one starts (`None` at the end).
  - `execution(id)` - one question in full: its steps with their times, the router's decision, the evidence behind the answer, the sources, the error if there was one, its `flags` (weak evidence, rewritten, slow, web search on) and `recorded` (was it kept in detail, or is it an older row).
  - `log_facts()` - how much the log holds and how the copy to Supabase is doing. Only the audit check of System Health uses it.
  - `read`, `list_item`, `period_of`, `like_text` and `read_json` - the small helpers the other reports share.
- `sessions.py` - the chats. `sessions(...)` gives one page of chats, the one with the newest question first, with `attention` (problems not reviewed) and `tokens`, and `totals` for everything the filters match. `session(id)` gives one chat with each question's flags. `with_answers(chat)` adds each answer, read from the chat's saved messages.
- `people.py` - who asked: `users()` for the person filter, `named(items)` puts an email beside each user id, and `ids_for(text)` finds a person by part of their email.
- `failures.py` - the problem view of Sessions. `failures(days, tz_minutes, kind, ...)` gives one page of failures, newest first, how many there are of each kind (`counts`), and the most common reasons (`reasons`). Each failure also says where it stopped (`step`), or for a not-confirmed answer whether the web was searched and how often the search was rewritten.
- `kb.py` - the Knowledge Base page: `report()` gives the documents the assistant can search, the facts of the index, the latest 20 uploads and deletions, and how many uploads failed in the last 30 days. `chunks(name)` gives the pieces of one document. If Pinecone cannot be read, `problem` says why in one plain sentence.
- `evalruns.py` - the Evaluation page: `runs()` lists the saved evaluation runs, newest first and without their questions, with whether one is going now. `run(id)` gives one run in full. `status()` says whether an evaluation is running and how far, or how the last one ended. `start(level)` starts `python -m evals` as a process of its own (`search`, `agent`, `judge` or `followups`), and `start(level, draft=changes)` has it try unpublished Agent Studio changes. `draft_test()` gives the newest draft test beside the published settings' run of the same questions: what got worse and what got better. `sync()` runs `python -m evals --sync`. `tokens_since(moment)` adds up the tokens of saved runs.
- `agent_map.py` - the Agent Studio page: `agent_map()` gives the steps and arrows of the live graph, for each step what it does and the live models, prompts and numbers (from `app/studio.py`), and the published versions. The words for each step are written here (a test fails when the graph gets a step that is not described).
- `system.py` - the services:
  - `health(fresh)` - five checks side by side (Groq, Pinecone, Tavily, Supabase, the audit log). Each answers `ok`, `warn`, `bad` or `off` (not set up), one plain sentence, a few notes and how long it took. Open sign-ups are a `warn`. The report also says when this server started.

## How to read the numbers

- **They come from the local file** `data/audit.db` (see `app/audit.py`). It is complete the moment a record is written and needs no network. Supabase holds a copy for safekeeping and for SQL of your own (`supabase/audit_schema.sql`), but nothing here reads that copy. Reading it instead would be a change in `runs.py` only. With two servers, each portal would show only its own questions.
- **A day is the viewer's own day.** The page sends its time zone (minutes east of UTC), and a period is whole calendar days ending today: "30 days" is today and the 29 days before it. The list uses the same period as the numbers, so a count on the Overview matches the list. One fixed offset is used, so a period that crosses a daylight-saving change can be an hour off at its edges.
- **Outcome.** `busy` = the AI service said no (a rate limit). `error` = something broke. An answered run is `company_docs`, `web`, `chat` or `unconfirmed` (the `fallback` path: no good evidence was found, so the answer is "not confirmed"). A row from before the status column existed was answered, so an empty status counts as answered.
- **Needs attention** is a problem (not confirmed, busy or error) that no staff member has marked as reviewed. The marks are in the `reviews` table of `data/audit.db` (not copied to Supabase), and go when their question is cleaned up.
- **Time and tokens belong to one run.** A failed run shows how long it ran but no tokens (the agent does not hand back the tokens it used before it failed). An older row has neither. Both show as a dash, never as zero.
- **Only the newest 50,000 rows of a period are read** (`MAX_SCAN`) by the Overview and by the problem view. A bigger period is cut there and the report says so (`range.truncated`, `truncated`), so a number is never quietly wrong.
- **"Not recorded" is never guessed.** Damaged JSON, or JSON of an unexpected shape, in a stored row means "not recorded": the page shows a dash and never an error.
- **The connection cannot write** (`PRAGMA query_only`), so a report can never change the log. If the file does not exist yet, the reports are empty and no file is made just to look.

## How chats and answers work

- **A session is one saved chat**: the questions in the log that share a `conversation_id`. The log never holds answers (see `app/audit.py`), so answers are read from the chat's saved messages in Supabase when a chat is opened (`app/supabase/staff_reads.py`, read as the staff member looking).
- **Matching.** A question gets the answer saved with the same question words, closest in time (within 10 minutes), each answer used once. A failed run saved nothing. A chat its owner deleted keeps its questions and loses its answers.
- **Emails** come from the Supabase accounts, are kept in memory for 5 minutes and are never written to disk. A chat is shown by its first question.
- **A chat is listed when one of its questions matches the filters, and its numbers cover the whole chat.**
- **A question with no chat** (asked before accounts existed) belongs to no session. It is still in the Questions view.
- **The database does the counting**, in one query that groups the questions by chat, so a big log stays quick. A chat shows at most 500 questions (`SHOWN`), the first ones, and `truncated` says when it has more.

## How the problem view works

- **There are two kinds, the same two the Overview counts.** A failed response is a run that gave no answer (status `busy` or `error`). A failed retrieval is a run that was answered, but no good evidence was found (the `fallback` path). A test checks that the view's `counts` and the Overview's numbers agree.
- **`counts` ignore the kind filter** (they follow the other filters), so the view can always show every kind. `total` and `reasons` are for the kind asked for.
- **A reason is a short key.** `busy`, `unconfirmed`, or for an error the kind it names: an error is stored as "Kind: what it said", so "ValueError: boom" is grouped as `ValueError`. An error with no kind recorded is `unknown`. The most common 8 are listed (`REASONS`).
- **What each failure adds.** A failed response says the step it stopped at (`step`). A not-confirmed answer says whether the web was searched (`web_searched`) and how many times the search was rewritten (`rewrites`). A row from before the details were kept gives `None`: not recorded, never a guess.
- **Only the newest 50,000 failures of a period are read** (`MAX_SCAN`), and `truncated` says when there were more.
- **The words of an error are the log's own.** They are for staff, and the page shows them as text only.

## How the Knowledge Base page works

- **The documents come from Pinecone** (`store.inventory()`), so the list is what the assistant can really search, whoever loaded a file: the upload page or `python -m app.rag.ingest`. The chunks are grouped by file, and a file's name is read from its chunks, not guessed from an id. At most 20,000 chunks are read (`LIST_LIMIT`). A bigger index is cut there, and `truncated` says so. One document's chunks are read with `store.document_chunks()` (at most 200).
- **The record comes from the audit log** (`ingest_log`): every upload attempt, with its reason when it failed, and every deletion. It never depends on Pinecone, so it still shows when the index cannot be read.
- **"Last updated"** is the time stamped on the chunks (`ingested_at`). A file loaded before that existed has none, so the page uses its newest good upload record. It is never guessed, and the column is hidden when no file has a time.
- **"Last upload failed"** shows on a file whose newest attempt failed or was refused. The earlier version is still stored and searchable, because a failed replace changes nothing. An upload from before a deletion says nothing about what is stored now.
- **"Upload problems"** counts failed and refused attempts of the last 30 days (`PROBLEM_DAYS`). It is a count of what went wrong, so it does not go down when a later try works.
- **A problem with Pinecone is one plain sentence** (`problem`): the kind of error and what to check, never what the service wrote.

## How the Evaluation page works

- **The runs come from the Supabase table `eval_runs`** (made by `supabase/eval_schema.sql`) when copying is on and the table works, plus any run that is only on this computer (a copy that failed): it is marked, a notice says so and the page offers **Sync now**. When the table is off or cannot be read, the page lists the files in `data/evals/` and the notice says why. A saved file is read first for one run's detail (no network), then the table.
- **Nothing here imports `evals/`.** The portal and the tool share only the layout of a saved run (top of `evals/results.py`) and of the status file (top of `evals/status.py`). A test checks that `app/` never imports `evals/`.
- **The Run button starts a process, not a thread.** An evaluation takes minutes, spends the free Groq tokens and loads its own copy of the embedding model, so it must not live in the web server. `start(level)` runs a fixed command (`python -m evals`, plus `--agent` or `--agent --judge` for the other two levels). Nothing from the request goes into the command. Its output goes to `data/evals/last-run.log`. A started run goes on if the server stops.
- **One run at a time.** The tool's status file is the lock. A second request is a 409 while a run goes, and two clicks at the same moment start one run. A run with no news for 10 minutes (it was killed) is no longer counted.
- **The status says how a run really ended.** A process this server started that died without saying why shows as failed, with the last lines of the log (only staff see them). A run started from a terminal shows here too. How the last run ended is shown for one hour.
- **A bad file or row is skipped, never an error.** A saved file that is damaged, or is not a run, or a table row of the wrong shape, is left out. A run's id must be of the exact form `agent-20250601T123005Z` before it is used as a file name or a filter.

## How the health checks work

- **They only read, and cost nothing.** Groq is asked for its list of models (no tokens), Pinecone to describe the index and count its chunks, Tavily for its credit count (no credit) and Supabase for its public settings. Nothing is written or searched. The embedding model is never loaded just to check it (that takes about 20 seconds): it is compared with the index only if it has already loaded in the background.
- **They run side by side**, and `health()` waits at most `DEADLINE` (10 seconds) for all of them. A service that does not answer in time is reported as such, and the others still arrive. (Pinecone's own client retries for about 15 seconds when it cannot connect, which is why there is a deadline.) They run in daemon threads, so a hung call can never hold up stopping the server.
- **An answer is kept 30 seconds**, so every page can ask as often as it likes. Refresh asks for a new one, but never more often than every 5 seconds. Several visitors at once cause only one set of checks.
- **Tavily's answer is kept 5 minutes.** Tavily lets its usage page be read only 10 times in 10 minutes. We found this with the real service: a few page loads in a few minutes made it answer 429. That 429 shows as a warning that says web searches are not affected. Whatever Tavily answered is kept, even an error (a refused key, asked again every half minute, would use up the 10 reads and then hide behind the limit). No answer at all (no internet) is asked again next time. A kept answer over a minute old says how old it is.
- **The words are ours.** A check turns what happened into a status and a sentence it wrote itself. What a service said is never passed on, so a service cannot put its own text, or a key it echoes back, on the page. Keys are never in a sentence, and the log gets the kind of error and the file and line, never its message.
- **A check never raises.** A problem inside a check is a `bad` answer that says so, never an error for the page.

## Adding a check

1. Write a function in `system.py` that returns `_result(status, sentence, *notes)`, and add it to `CHECKS`. It must only read.
2. Test it in `tests/test_system.py`, with the fake network there (every service is faked, so a test can never reach a real one).
3. The pages need nothing: they draw whatever `health()` returns.

## Adding a number

1. Work it out in `overview()` (or add a field to `list_item()` or `execution()`) from columns the log already has. A new fact needs a new column in `app/audit.py` first (`ADDED_LATER`).
2. Show it in `ui/staff/overview/overview.js` (or the trace in `ui/staff/sessions/view/view.js`).
3. Add a test in `tests/test_control.py`: make records with the real writer and check the number by hand. A number about chats goes in `sessions.py` (and `tests/test_sessions.py`), and one about failures in `failures.py` (and `tests/test_failures.py`).
