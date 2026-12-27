# IT Support Agentic RAG Copilot

An IT help assistant for employees. It answers from the company's private knowledge base (KB) first. It checks whether that evidence is good enough, and uses web search only when it is not. Every answer shows the path it took.

Built with LangGraph, FastAPI, Pinecone, Groq, Tavily and Supabase.

## How the pieces fit

```
Browser pages (ui/)
   |  a question goes up; the steps and the answer come back live
   v
Web server: FastAPI (app/api/)      checks the sign-in and the question limit first
   |-- Supabase (app/supabase/)     accounts and each person's saved chats
   |-- Audit log (app/audit.py)     every question, how it went and how long it took: saved locally first, then copied to Supabase
   |-- Staff portal (app/control/)  the Overview, Sessions, Knowledge Base, Agent Studio, Evaluation and System Health pages: reads the audit log, saved answers, Pinecone and the saved evaluation runs, checks the services (staff and admin accounts)
   v
Agent: LangGraph (app/agent/)
   |-- Pinecone (app/rag/)          the company documents, found by meaning
   |-- Tavily (app/tools/)          public web search, only when the documents fall short
   '-- Groq (app/agent/llm.py)      the language models that route, grade and write
```

Staff open the Staff Portal (Overview, Sessions, Knowledge Base, Agent Studio, Evaluation, Health, and Users for admins) after signing in with a staff or admin account (admins also enter a two-step code). The Agent Studio page shows a map of the agent's steps and the path a question took, and changes how it answers without a code change: edit what a step is told, which model it asks and a few numbers, test the draft with the evaluation, publish it as a new version, and roll back. Each question records the version that answered it. Documents are added, replaced and deleted on the Knowledge Base page: an upload calls `POST /api/ingest`, which cuts the file into chunks and stores them in Pinecone (`app/rag/`), and the page lists what the assistant can really search, down to each document's chunks. The Overview shows how questions are going (confirmed answers, failures, token use and speed). The Sessions page lists every chat or question with filters; opening a chat shows each question, its answer, its flags and its trace, and a problem can be marked as reviewed. The System Health page asks each service a small question that costs nothing (no AI tokens, no search credits) to show whether it is working, and the Overview has a line of dots with the same answer. The Evaluation page shows how well the assistant scores, run after run, and its **Run evaluation** button starts a new check. The scoring itself is the separate command-line tool [`evals/`](evals/README.md) (`python -m evals`): the portal starts it as a process of its own and only reads what it saves.

## How one question flows

```
Question
  -> Router: IT question, or just chat? (chat -> direct answer)
     It also cleans the question into a search query, adds a second search when
     the question has two parts, and decides if public web pages could answer it at all.
  -> Search the private KB (Pinecone)
  -> Grade the evidence
       good -> answer from the KB
       weak -> public web pages could help?
                 yes -> search the web (Tavily) -> grade again
                          good -> answer from the web (with a notice that it is not from company documents)
                          weak -> rewrite the question once and try the KB again
                 no  -> (passwords, tickets, people, equipment: the web is not searched,
                         unless you turned on Web search for this question)
                        rewrite the question once and try the KB again
               still weak -> fallback answer that says what it could not confirm
```

**Follow-ups.** The agent keeps nothing between questions. For a saved chat, the server loads the chat's last few question-and-answer pairs from the database and hands them to the agent with the new question (`MEMORY_TURNS`, 3 by default). The router uses them only to restate a follow-up as a complete question ("what if it keeps dropping?" becomes "what should I do if the VPN keeps dropping?"), and every later step works on that. Evidence is always searched fresh.

**Live steps.** The chat page does not wait in silence. While the agent works, it shows each step as it happens ("Searching the company documents…", then "Not enough in the company documents, searching the public web…"). When the answer is ready, the steps fold into one line above the answer ("Searched company documents · 4 steps · 6.3s ›") that opens to the full decision path. The page calls `POST /api/conversations/{id}/messages/stream`, and the server sends each step down the open connection as it happens (Server-Sent Events: one-way live updates over a normal web connection). How the agent reports its steps is in `app/agent/README.md`.

**Web search button.** The chat box has a **Web search** button, off by default. Without it, the router alone decides whether the web may be used, and it keeps company-only questions (passwords, tickets, people, equipment) away from the web. Some public questions look company-only to it, for example the price of a fund. Turn the button on and the web may be used for your question anyway.
- The company documents are still searched first, and the web is used only if they fall short.
- The router still cleans the search text (no names, emails or secrets), and the answer says it comes from the web.
- The step list shows "Web search turned on by you" when the button made the difference.

## Words used in this repo

- **KB (knowledge base)** - the company's IT documents (`data/kb/`), cut into chunks and stored in Pinecone. Chat reads only from Pinecone.
- **Chunk** - a small piece of a document (about 900 characters) that is stored and searched on its own.
- **Step** - one small function of the agent: route, search, grade, rewrite or answer. LangGraph calls these nodes.
- **Grade** - the check "is this evidence good enough to answer from?". The result is `good` or `weak`.
- **Decision path (trace)** - the lines the steps write about what they did. The chat page shows them above each answer.
- **Fallback** - the honest "I could not confirm this" answer, used when the evidence stays weak.
- **Staff Portal** - the staff pages: Overview (are questions being answered, and where do they fail), Sessions (every chat and question, with answers and traces), Knowledge Base (add, replace and delete documents), Evaluation (how well the assistant scores, and a button to run a check) and Health (are the services working). They open only for staff and admin accounts. An employee can ask for access there, and an admin approves it.
- **Role** - what an account may do: employee (chat only), IT staff (the Staff Portal) or admin (also delete documents, publish agent changes and manage accounts).
- **Session** - one saved chat, seen by staff: each question, its answer (read from the saved chat), its flags and its trace.
- **Outcome** - how a question ended: Company docs, Web, Chat only, **Not confirmed** (answered, but no good evidence was found), AI busy or Error. A problem (the last three) "needs attention" until staff mark it as reviewed.
- **Execution** - one question and everything that happened to it: the steps with their times, the router's decision, the evidence the grader saw, the tokens, and the error if it failed. The chat view shows it.
- **Evaluation (evals)** - scoring the assistant with a fixed list of questions: does the search find the right documents (Recall@K, Precision@K, MRR), does the agent take the right path and use the right facts, and, with the optional **AI judge**, is each answer faithful to its evidence, relevant and correct (scores from 1 to 5; a faithfulness of 2 or less is a possible hallucination). Run it with `python -m evals`, or with the **Run evaluation** button on the portal's Evaluation page. Each run is saved as a file and copied to a Supabase table, and the Evaluation page shows the history, so you can see whether the scores go up or down as the project changes.

## Project map

- [`app/`](app/README.md) - all Python code. Start reading at `app/agent/graph.py`.
- [`supabase/`](supabase/README.md) - the database side of accounts and saved chats (SQL only): the two tables and the rules that keep each user's chats private. People sign in with email and password, and their chats are saved on the server, one list per user. Set-up steps are in `supabase/README.md`.
- [`ui/`](ui/README.md) - the web pages (plain HTML, CSS and JavaScript, no build step). Each page has a folder of its own, with its page, script and styles together: `landing/` (the front page), `login/`, `chat/` (a list of your saved chats) and `staff/` (the Staff Portal, one folder per page), and `shared/` holds what several pages use. The Staff Portal has Overview (the state of the services, confirmed answers, failures, token use and the latest questions), Sessions (every chat and question with filters, and a chat view with answers and traces), Knowledge Base (add, replace and delete documents, and see their chunks), Agent Studio (a map of the agent and the path a question took; edit its prompts, models and numbers, test, publish and roll back), Evaluation (how well the assistant scores over time, and a button to run a check) and Health (are the services working). The portal pages open only for staff and admin accounts, and Users only for admins. `account/` is where a person manages their sign-ins and can delete their account.
- [`data/`](data/README.md) - the knowledge base documents (`data/kb/`). Uploads, the audit log and the saved evaluation runs appear here when the app or the tools run.
- [`evals/`](evals/README.md) - scores the assistant (`python -m evals`, or the Run button on the portal's Evaluation page): does the search find the right documents, does the agent answer well, and, with the optional AI judge, are the answers faithful, relevant and correct. It has its own question files, saves each run as a file and copies it to Supabase. It calls the app, and the app never calls it: the portal only starts it and reads what it saves.
- [`tests/`](tests/README.md) - tests. They need no API keys.
- `BRD/` - the customer's problem statement (PDF), the architecture picture and the prototype notebook.
- [`docs/`](docs/README.md) - our own notes: the prompts that made the knowledge base.
- [`notebooks/`](notebooks/README.md) - empty for now: a place for experiments.
- Root files: `requirements.txt` (the app), `requirements-dev.txt` (adds the test tool), `.env.example`, `Dockerfile`, `pytest.ini`, and the usual `.gitignore`, `.gitattributes` and `.dockerignore`.

Every code folder has its own short README, and so does each area of `ui/` (`landing/`, `login/`, `chat/`, `staff/` and `shared/`; the staff pages are described in `ui/staff/README.md`). The folders without one are `BRD/` (the customer's files), `ui/assets/` (only images) and `data/kb/` (on purpose: see `data/README.md`).

## Run it

You need Python 3.11 or newer (tested on 3.11) and free accounts at Pinecone, Tavily, Groq and Supabase (each step below says where). Sign-up emails also need an email service such as Mailjet (step 8).

1. Make an isolated environment that has its own Python: `python -m venv .venv`, then activate it. Using conda instead? See the box below.
2. `pip install -r requirements.txt` (the first install is big: it includes PyTorch for the embedding model).
3. Copy `.env.example` to `.env` and add your keys there. The app reads only `.env`. Never put real keys in `.env.example`.
4. Make a free Pinecone account and key (steps in `app/rag/README.md`), then load the knowledge base: `python -m app.rag.ingest`
5. Check it: `python -m app.rag.store "How do I connect to the VPN from home?"`
6. Make a free Tavily key (steps in `app/tools/README.md`) and put it in `.env` as `TAVILY_API_KEY=...`. Then check web search (it uses 1 free credit): `python -m app.tools.web_search "latest Microsoft Teams outage"`
7. Make a free Groq key at https://console.groq.com and put it in `.env` as `GROQ_API_KEY=...`
8. Set up accounts and the audit tables (free): make a Supabase project, run `supabase/schema.sql`, then `supabase/access_schema.sql` (roles and sign-ins: the app refuses signed-in requests without it) and `supabase/audit_schema.sql`, put the keys in `.env` (the secret key too: the server uses it for the audit tables and to delete or suspend accounts), and set the site address and the email service, all in `supabase/README.md`. Then `python -m app.supabase.check --full` proves it works (no AI tokens spent). The chat needs a sign-in, so without this step it says "Accounts are not set up". Without the audit tables the chat still works: audit records wait in `data/audit.db` until the tables exist. If you ran `supabase/audit_schema.sql` before staff could delete documents, run it once more (it is safe to run again): it lets the audit table keep the `deleted` records. Optional: run `supabase/eval_schema.sql` too, to keep the evaluation history in Supabase (without it, the runs stay in `data/evals/` and the Evaluation page reads them there).
9. `uvicorn app.main:app --reload`, then open http://127.0.0.1:8000. That is the landing page: click **Open the Chat**, create an account (or sign in), and ask a question. The server is ready at once and loads the embedding model in the background, so a question asked in the first half minute may wait a little.
10. Staff tools: there are three kinds of account. Everyone who signs up is an **employee** (chat only). **IT staff** can open the **Staff Portal** (`/staff/overview/` and the pages beside it), review questions, add documents and run evaluations. **Admins** can also delete documents, publish Agent Studio changes and manage accounts on the **Users** page. An employee who opens the portal can press **Request staff access**, and an admin approves or rejects it on the Users page. Only admins use two-step sign-in: the first time, the portal shows a QR code to scan with an authenticator app. Make yourself the first admin with the one SQL line in `supabase/README.md`. Optional emergency backup: set `ADMIN_API_KEY` in `.env` (`python -c "import secrets; print(secrets.token_urlsafe(32))"`) and use **Use Emergency Key** on the staff gate when accounts cannot be used. It is off while empty. (Old addresses such as `/overview.html` or `/executions.html` still work: they go to the new ones.)
11. `pip install -r requirements-dev.txt`, then `pytest` (uses no keys and no tokens). A few checks of the pages' own code (the live reply, the staff gate and the portal helpers) run under Node.js and are skipped if Node.js is not installed.
12. Optional, with the real services: `python -m evals` checks that the search finds the right documents for every company question (Recall@K, Precision@K, MRR). It spends no Groq tokens and takes about a minute. `python -m evals --agent` asks the real agent a sample of 10 questions and checks the path, the sources, the facts and the tokens used (about 30,000 Groq tokens, roughly 8% of one day's free budget). Add `--judge` and an AI judge also scores each answer for faithfulness, relevance and correctness (about 40,000 tokens in all). `python -m evals --agent --followups` does the same for 11 follow-up questions that come with the earlier messages of their chat (about 35,000 tokens). Each run is saved in `data/evals/` and copied to Supabase (`python -m evals --sync` copies any that are missing). The same three checks start from the **Run evaluation** button on the Staff Portal's Evaluation page, which asks first when a check spends tokens. More in `evals/README.md`.

**Using conda?** Create the env with Python in it, and switch off the shared "user" packages (a conda env still sees the ones in `AppData\Roaming\Python`, and they win over the env's own):

```
conda create -n agentic-rag python=3.11 -y
conda activate agentic-rag
conda env config vars set PYTHONNOUSERSITE=1
conda deactivate
conda activate agentic-rag
python -c "import sys; print(sys.executable)"
```

The last line must print a path inside the env (`...\envs\agentic-rag\python.exe`). Then do step 2 onward.

**Using Docker (optional)?** Load the knowledge base once (step 4), then:

```
docker build -t it-support-copilot .
docker run --env-file .env -p 8000:8000 it-support-copilot
```

- The keys come from `.env` at run time and are never copied into the image. The image uses CPU-only PyTorch, and the model downloads on the first start.
- The audit log and uploads live inside the container, so they disappear when the container is removed: mount a volume on `/app/data` to keep them.
- When the container is stopped, the app waits up to 30 seconds for an answer that is still being made, but `docker stop` kills the container after 10 seconds unless you give it longer (`docker stop -t 40`).
- This Dockerfile has not been test-built yet, so build it once before relying on it.

## Troubleshooting

- The page looks old or broken after an update: press Ctrl+F5 once. The server now tells browsers to re-check the page files, but a copy cached earlier can linger.
- The icons show as words (`add_circle`, `folder_open`) and the fonts look plain: the pages load their fonts and icons from Google Fonts, so the browser must be able to reach `fonts.googleapis.com`. Everything still works without it.
- A new script, font, image or link on a page does nothing, and the browser console says "violates the following Content Security Policy": the pages may only load their own files, Google Fonts and your Supabase project (`app/headers.py`). Put the file in `ui/`, or add the host to the policy on purpose. `pytest` also checks the pages for inline scripts, event handlers and `<style>` blocks.
- Chat says "You are asking too fast" or "You have asked N questions in the last 24 hours": the per-person question limit (`RATE_LIMIT_PER_MINUTE` and `RATE_LIMIT_PER_DAY` in `.env`, 0 = no limit). The message says how long to wait. The counters live in the server's memory, so a restart clears them.
- The steps appear all at once, after the answer, instead of one by one: something between the browser and the server (a proxy, a firewall or an antivirus that scans web traffic) is holding the reply back until it ends. The server already asks for no buffering (`Cache-Control: no-cache, no-transform` and `X-Accel-Buffering: no`). If you put nginx in front, also set `proxy_buffering off;` for `/api/`.
- You need the Staff Portal but see "Your account is an employee account": press **Request staff access**, then an admin approves it on the Users page (the first admin uses the SQL line in `supabase/README.md`).
- "Sign-in is not fully set up": run `supabase/access_schema.sql` in the Supabase SQL editor.
- "The emergency admin key is switched off": `ADMIN_API_KEY` is empty in `.env`. That is normal: sign in with a staff account instead.
- Lost your authenticator app: another admin presses **Reset two-step** on the Users page, or follow the SQL line at the top of `supabase/access_schema.sql`.
- The System Health page (or the Overview's line of dots) shows a service as **Problem**, **Needs attention** or **Not set up**: its sentence says what to change, usually a key in `.env` (then restart the app) or `supabase/schema.sql` (step 8). The checks only read. A service that does not answer within 10 seconds shows "No answer within 10 seconds". Pinecone, for one, can take that long to give up when the internet is down. A free Supabase project that has been paused shows as unreachable: open the Supabase dashboard to wake it.
- The System Health page says Tavily's credits "could not be counted": Tavily lets that count be read only 10 times in 10 minutes. Web searches are not affected. The page keeps the count for 5 minutes, so this only happens after many restarts in a short time. Wait a few minutes.
- The Knowledge Base page says "The documents could not be read": the note above the list says why, usually `PINECONE_API_KEY` or the index name in `.env`. The record of uploads under the list still shows. Fix it, then press **Refresh**.
- After a delete, System Health says "1 record refused by Supabase": the audit table in Supabase does not allow the `deleted` record yet. Run `supabase/audit_schema.sql` once more in the Supabase SQL editor (it is safe to run again), then restart the app: the record is sent again. It is kept in `data/audit.db` meanwhile.
- The Evaluation page says "The history table (eval_runs) does not exist in Supabase yet": run `supabase/eval_schema.sql` once in the Supabase SQL editor, then press **Sync now** to copy the runs saved so far. Until then the page lists the runs in `data/evals/`, so nothing is lost.
- The Evaluation page says "An evaluation is already running" when you press **Run evaluation**: only one goes at a time, because each spends free Groq tokens. Wait for it, or, if it was killed, wait 10 minutes (a run with no news for that long is no longer counted).
- An evaluation ends with "stopped": a Groq limit or an error ended it early. The answers it already had are kept in the run, and its message says why. Wait for the limit to reset (the free plan allows 8,000 tokens a minute and 200,000 a day for each model, and the chat shares them), then run it again.
- The chat says "Accounts are not set up": the Supabase keys are missing in `.env`, or `SUPABASE_PUBLISHABLE_KEY` holds a secret key. Follow `supabase/README.md`, then restart the app.
- Sign-up says "Emails can only go to the project's team members" or "Too many emails were sent": Supabase's built-in email sender is only for testing. Add your own email service (Mailjet steps in `supabase/README.md`), or make the users yourself in the Supabase dashboard under Authentication > Users.
- The link in the confirmation email opens a page that does not exist (`localhost:3000`): set the Site URL and Redirect URLs in Supabase (see `supabase/README.md`).
- `data/audit.db` is missing: the file is created when the first question is asked, not when the app starts. It is a SQLite file, so it will not open as text. Read it in the Staff Portal: the Overview for the numbers, and Sessions for each question.
- The Overview and Sessions show nothing, or fewer questions than you expect: they read the `data/audit.db` of the server you are using (`AUDIT_DB` in `.env`), not the copy in Supabase. A question asked before the audit log recorded detail shows only its path, and "Not recorded" for its time and tokens. A failed question has no tokens, because the agent does not report what it spent before it failed. A question asked before accounts existed has no chat, so it shows in the Questions view but in no chat.
- A chat view shows no answers or a person shows as a short id: the note on the page says why. Usually `SUPABASE_SECRET_KEY` is missing in `.env` (restart the app after adding it), or the chat's owner deleted the chat.
- The log says "Audit copy to Supabase is paused": records are safe in `data/audit.db` and wait there. The message says why. "The audit tables are missing" means `supabase/audit_schema.sql` has not been run yet (step 8). "Supabase refused SUPABASE_SECRET_KEY" means the key in `.env` is wrong. "Supabase could not be reached" means a network problem or a paused free project: open the Supabase dashboard to wake it. The records are copied by themselves once it works, and `python -m app.supabase.check` shows how many are waiting.
- `PyTorch >= 2.6 is required but found 2.5.0`, then `NameError: name 'nn' is not defined`: the embedding library found an old PyTorch. Usually the environment is empty or shares packages with another project. Check which Python runs with `python -c "import sys; print(sys.executable)"` (it must be inside your env), then run `pip install -r requirements.txt` again.
- Chat says "The AI service is busy or its daily limit is used up": Groq's free limit was reached (8,000 tokens a minute and 200,000 a day, per model). Wait a minute for the per-minute limit. For the daily limit, wait until tomorrow, or point the busy model's setting (`GROQ_MODEL` or `GROQ_FAST_MODEL` in `.env`) at the other `openai/gpt-oss-*` model, which has its own budget. Only those two models give the strict JSON replies the decisions need. See `app/agent/README.md`.
- Every answer comes from the web, or says it could not confirm anything: the KB is empty or ingest and chat use different index names. Run `python -m app.rag.store` to see how many chunks are stored.
- A question about something public (a share price, a product) ends with "I could not confirm this from the company documents", and its steps say "company-only question, so no web search": the router took it for a company question. Turn on **Web search** in the chat box and ask again.

## Where do I change...?

- the flow or the retry rules: `app/agent/graph.py`
- when the web may be used: what counts as a public question is the router's wording in `app/agent/prompts.py`. What the Web search button changes is in `app/agent/nodes/router.py`. The button itself is in `ui/chat/index.html` and `ui/chat/chat.js`
- what the LLM is told: `app/agent/prompts.py`, or, without a code change, the Staff Portal's Agent Studio page (a published version wins over the file)
- what one step does: its file in `app/agent/nodes/`
- the wording of the live status lines ("Searching the company documents…"): `app/agent/progress.py`. How they travel to the page: `app/api/streaming.py` (server) and `stream()` in `ui/shared/common.js` (page)
- a new source (tickets, HR docs, SQL): add a file in `app/tools/`
- file types or chunking: `app/rag/ingest.py`
- which folder of documents to load: `kb_dir` in `app/config.py` (or pass a folder to the ingest command)
- which embedding model: `EMBEDDING_MODEL` in `.env`. A model with a different vector size needs a new `PINECONE_INDEX_NAME` and a fresh ingest (see `app/rag/README.md`)
- a setting: `.env` (the full list is in `app/config.py`). `TOP_K`, `MAX_RETRIES` and `MEMORY_TURNS` can also be published on the Agent Studio page, which then wins
- how much of a chat a follow-up remembers: `MEMORY_TURNS` in `.env` (`0` answers every question on its own)
- how many questions one person may ask: `RATE_LIMIT_PER_MINUTE` and `RATE_LIMIT_PER_DAY` in `.env` (`0` = no limit). The code is `app/ratelimit.py`, and `app/api/limits.py` joins it to the routes
- how long the audit log is kept: `AUDIT_RETENTION_DAYS` in `.env` (90 by default, `0` keeps everything). It applies to the local file and to Supabase
- whether audit records are copied to Supabase: `AUDIT_SYNC` in `.env` (on by default, and it needs `SUPABASE_SECRET_KEY` and `supabase/audit_schema.sql`). What a record holds, and how it is copied: `app/audit.py`. The Supabase side: `app/supabase/audit_store.py`
- what the pages may load and run (the Content-Security-Policy and the other security headers): `app/headers.py`
- the chat tables or their privacy rules: `supabase/schema.sql` (then run it again in the Supabase SQL Editor)
- how a login token is checked: `app/supabase/auth.py`. To make a route need a sign-in, add `user: User = Depends(current_user)` (from `app/api/account.py`)
- how saved chats work: the database calls are in `app/supabase/conversations.py`, the routes in `app/api/conversations.py`
- how sign-in, roles and the emergency key work: `app/api/account.py` (`current_user`, `require_staff`, `require_admin`), `app/supabase/access.py` and `supabase/access_schema.sql` (the database checks the role itself). The staff gate is `ui/shared/staff.js`, and managing accounts is `app/api/users.py` with `ui/staff/users/`
- what the Overview shows: the numbers are worked out in `app/control/runs.py` and served by `app/api/control.py` (`/api/staff/...`). The page is `ui/staff/overview/` (with `ui/staff/portal.js` for what the staff pages share). A new number needs a column in `app/audit.py` first (see `app/control/README.md`)
- what the Sessions page and the chat view show: the chats are worked out in `app/control/sessions.py`, the problem view in `app/control/failures.py` and the emails in `app/control/people.py`; answers come from `app/supabase/staff_reads.py`. The pages are `ui/staff/sessions/` and `ui/staff/sessions/view/`. What counts as each outcome and filter is in `app/control/runs.py` (`OUTCOMES`)
- what the Agent Studio page says about each step: `app/control/agent_map.py` (the map itself comes from `app/agent/graph.py`). What can be changed there, what Publish refuses and how versions are kept: `app/studio.py`. The safety lines are `LOCKED` in `app/agent/prompts.py`. The page is `ui/staff/studio/`
- what the Knowledge Base page shows and does: the list and the record of uploads are worked out in `app/control/kb.py` (from Pinecone and the audit log) and served by `GET /api/staff/kb`. Upload and delete are `POST /api/ingest` and `DELETE /api/documents/{name}` in `app/api/admin.py`, and the work on Pinecone is in `app/rag/store.py`. The page is `ui/staff/kb/`
- what the System Health page and the Overview's line of dots check: `app/control/system.py` (one small function for each service, listed in `CHECKS`). The pages are `ui/staff/health/` (and the strip in `ui/staff/overview/`). To change a setting itself, edit `.env` and restart
- how the browser signs in: `ui/shared/auth.js` is the only file that talks to Supabase Auth. The login page is `ui/login/`, and the chat page shows its list of chats from `ui/chat/chat.js`
- how the assistant is scored: `evals/` (the rules are in `evals/metrics.py`, the AI judge's question is in `evals/judge.py`, and the questions and the right answers to look for are in `evals/questions.json` and `evals/followups.json`)
- what the Evaluation page shows and its Run button: the list, the history and the progress are worked out in `app/control/evalruns.py` (from the Supabase table `eval_runs`, or from the files in `data/evals/`), served by `/api/staff/evals...` in `app/api/control.py`. The page is `ui/staff/evals/` (`index.html` and `evals.js`). The table is made by `supabase/eval_schema.sql`. What a run saves is written at the top of `evals/results.py`

## Status

All the MVP parts work: settings, the knowledge base (`app/rag/`), web search (`app/tools/`), the agent (`app/agent/`), accounts and saved chats (`app/supabase/`), the API, the audit log (a local SQLite file, copied to Supabase for SQL), the Staff Portal's Overview, Sessions, Knowledge Base, Agent Studio, Evaluation and Health pages (`app/control/`), the web pages, the evaluation tool with its AI judge (`evals/`) and the tests. `pytest` passes without any key. `python -m evals` and `python -m app.supabase.check --full` check the real services. What is planned next is in [`future-feature.md`](future-feature.md).

### What the Staff Portal covers

The portal does six things, and shows the evaluation results and the Agent Studio next to them. Anything else was left out on purpose, to keep it small.

- Manage the knowledge base: the **Knowledge Base** page (add, replace and delete documents, see what failed).
- Failed retrievals and failed responses: counted on the **Overview**, and listed with the reason under **Sessions → Questions**.
- Execution traces and agent workflows: the chat view under **Sessions**.
- Basic system health: the **Health** page and the dots on the Overview.
- User sessions and conversation history: the **Sessions** page (each chat's questions, answers and how each one went).
- Application logs and errors: **Sessions → Questions** is the log of every question, with the errors' words and the step they stopped at. The server's own log lines (what it prints in the terminal) are not shown in the portal.

Scoring the quality of retrieval and answers (Recall@K, Precision@K, MRR, and the AI judge's faithfulness, relevance and correctness) is a separate component, [`evals/`](evals/README.md), run with `python -m evals` or with the **Run evaluation** button on the **Evaluation** page. It calls the app, and the app never calls it: the portal starts it as a process of its own, and only reads what it saves. Each run is saved as a file in `data/evals/` and copied to the Supabase table `eval_runs`, and the Evaluation page shows the latest scores, how each moved since the run before, a chart of each score over time, and every run with its questions. It never writes or changes a run.

### Known limits

- A question that needs facts from three different documents may only get part of them. The agent then says so, or falls back and says what it could not confirm.
- Web answers are only as good as what the search finds, and the results change from day to day. The search cannot show live status, only what pages said when they were saved. For a "now" or "latest" question, the answer gets a "Heads up" line if even the newest page is more than a week old.
- No checker can tell look-alike names apart (a test accepted a page about "NovaERA" for "NovaERP"). That is why the router keeps passwords, tickets, people, stores and equipment questions away from the web. This guard is a model's judgement, not a guarantee: keep the answer prompt's rule that credentials are never written out.
- The free Groq plan allows about 3,000 tokens per question from the knowledge base and 4,000 to 5,000 with web search, so roughly 60 to 90 questions a day (each model has its own 200,000-token daily limit).
- The chat page shows plain text, and only the steps are live: the words of the answer still arrive all at once, when it is complete.
- If the connection drops while an answer is being made, the server still finishes and saves it (and a server that is stopped meanwhile waits up to 30 seconds for it). But the page says no reply came back: reload the chat to see it. Try again would ask twice.
- People sign in with a Supabase account (email and password), with a forgot-password link. A session list, sign-out everywhere and account deletion are on the **Account** page. A sign-out or suspension takes up to 10 seconds to apply, because the server keeps each sign-in check for that long.
- Staff accounts are protected by their password only (admins also need a two-step code). A stolen staff password opens every person's chats until an admin removes the role or suspends the account. Approve only people you know, and keep "Confirm email" on in Supabase, or anyone can sign up as any address. Whoever first signs in to a new admin account sets its authenticator up.
- The optional emergency key (`ADMIN_API_KEY`) is one shared key with admin powers except managing accounts, with no two-step code and no limit on guesses. Leave it empty unless you need it, make it long and random, and use HTTPS.
- The staff pages are hidden in the browser until the sign-in is checked, but their page files are public, like every file in `ui/`. What protects the knowledge base and the question log is the server and the database: without the right role they answer 401 or 403, no request over 11 MB is taken in, and the `.md` files in `ui/` are not served.
- Deleting a document on the Knowledge Base page takes its chunks out of Pinecone. It does not delete the original file in `data/uploads/` or `data/kb/`, so `python -m app.rag.ingest` would load a file from `data/kb/` again. A document's "last updated" time is known only for files loaded since the time was kept. The list reads at most 20,000 chunks and says so when it cuts it.
- Chats made in a browser before accounts existed stay in that browser's local storage (`rag.threads`), are not shown, and go only when the site data is cleared.
- The pages load fonts and icons from Google Fonts. On a network that blocks it, icons show as words and the look is plainer. Everything still works.
- Every question needs a sign-in, and each person has a question limit (5 a minute and 20 in any 24 hours by default), because every question spends free Groq tokens. The limit counts in the server's memory: a restart clears it, and several server processes would each count on their own. That is fine for the single process this app runs as.
- Sign-ups are open (Supabase's own limits and email confirmation are the only guard), so keep the app inside the company network before a production rollout. A request without a sign-in is refused with 401 before it costs anything, but there is no limit on those.
- Audit records made before the control plane hold only the question, the path and the source (and who asked, once accounts existed): the time, tokens and evidence are recorded from the first question asked after this change. A record saved while the server is hard-killed (not stopped normally) before the copy ran stays in `data/audit.db` and is copied at the next start.
- The Overview and Sessions pages read the audit file of the server they run on (`data/audit.db`), not the copy in Supabase. That file is always complete and needs no network, but two servers would each show only their own questions, and "reviewed" marks stay on the server that made them. A day on these pages is the viewer's own day, using the browser's current time zone offset, so a period that crosses a daylight-saving change can be an hour off at its edges. The Overview and the problem views read at most the newest 50,000 rows of a period and say so when they cut one. Tokens of a question that failed are not counted, because the agent does not report them.
- Versions published on the Agent Studio page are kept in `data/studio.db` on the server that published them, not in Supabase: a new container without a kept `data/` folder starts from the code again. Only an admin can publish, and it applies to every new question at once. Publish refuses a prompt that lost a safety line or a `{blank}`, but it cannot judge other wording: press **Test draft** first. That test asks a sample of questions, so it cannot prove a change is safe. Only the follow-up check exercises the follow-up prompt and memory, and no check tests the switch to the other model. A draft run is saved marked "not published" and left out of the Evaluation page's scores. The small model's replies are capped shorter than the big one's, and with the "use the other one" switch on, an answer can come from either model.
- Staff can see every person's chats, answers and email, so give the staff role with care. The emergency key cannot read them. A chat its owner deleted shows its questions without answers. A question asked before accounts existed has no chat.
- The System Health page shows what each service said a moment ago, not a live feed: a check is kept for 30 seconds (Tavily's credit count for 5 minutes, because Tavily lets it be read only 10 times in 10 minutes). It shows that the keys work and the services answer. It does not send a question through the agent.
- The scores from `python -m evals` come from 33 questions that were written together with the knowledge base, and the rule checks are plain text matches, so a right answer in other words can fail a check. The search check scores each question as typed, and the agent does better on a question full of typos or about two topics, because it tidies the question and may search twice. The optional AI judge reads the meaning, but it is a model's opinion: it is the same bigger model that writes the answers, it only sees the evidence the agent had, and it can be wrong, so read its reasons.
- The **Run evaluation** button on the Evaluation page starts a check on the machine that runs the server, and the three levels spend Groq tokens (none, about 30,000 and about 40,000). It asks before the paid ones, runs only one check at a time, and cannot be cancelled: a started run finishes (or stops itself at a limit or an error). Like every staff action it needs a staff account. The Evaluation page's history lives in the Supabase table `eval_runs` when it exists, and in `data/evals/` always. A run that could not be copied is marked "only on this computer" until **Sync now** (or `python -m evals --sync`) copies it.

### How some things work

- Chats are saved on the server, one list per user, so they follow a person to another browser or computer.
- The Web search button is a choice for each question. The page sends it as `"web": true` with the question, and the server remembers nothing about it. The page remembers the button in the browser (not per account), and it starts off in a new browser.
- Follow-ups work because the server loads the chat's earlier questions and answers from the database with each new question, so they survive a new sign-in, another browser and a restart. The agent reads only the last `MEMORY_TURNS` of them, cut short. A new chat starts fresh. A follow-up that changes topic is searched as a new question.
- Pages are served with a strict Content-Security-Policy (our own files, Google Fonts and the Supabase project only), plus `nosniff`, no-referrer and anti-framing headers (`app/headers.py`). Inline `style="..."` attributes are allowed because the landing and staff pages use a few. There is no HSTS header: that belongs on the HTTPS proxy you put in front.
- The audit log keeps every question as typed. For a question asked in a saved chat it also records who asked (the user id) and in which chat. Rows older than `AUDIT_RETENTION_DAYS` (90 days by default) are deleted when the server starts and each time a question is saved. Deleting a chat does not delete its audit rows: they expire with the rest. Deleting an account deletes all of that person's rows. Treat the file as private.
- Every question leaves one audit record, whatever happens: the result (answered, the AI service was busy, or it crashed), how long it took, the tokens each model used, the router's decision, the time of each step, the evidence the grader saw (where from, how close, the first 200 characters) and the sources cited. A failed run also keeps the steps that ran, and the reason. It does not hold the answer: that stays in the person's own chat (the local file keeps only a fingerprint of it, so staff see the real one). Every document upload attempt is recorded too, with the reason when it failed, and so is every deletion of a document. Writing the record never slows or fails a question: a problem with the log is only a warning.
- A record is saved to `data/audit.db` first, then a background worker copies it to two locked tables in Supabase (`supabase/audit_schema.sql`), where you can read them with SQL in the Supabase SQL editor. The staff portal reads the local file instead, which is always complete. If Supabase is down or paused, records wait in the local file and are copied when it answers, so nothing is lost. Sending a record twice never doubles it (each has its own id), and one record Supabase refuses is set aside (and tried again when the server next starts) so it cannot hold up the others.
- Those two tables are closed to every browser and every signed-in user: row-level security is on, and there is no policy. Only the server can use them, with the Supabase secret key, which skips the database's privacy rules. So the server holds that key, and three files read it (`app/supabase/audit_store.py`, `app/supabase/accounts.py` to suspend and delete accounts, and the check command). A test fails if any other file reads it. Keep `.env` private.
