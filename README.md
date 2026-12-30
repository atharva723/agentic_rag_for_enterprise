# IT Support Agentic RAG Copilot

An IT help assistant for employees. It answers from the company's private documents first, checks whether they are good enough, and searches the web only when they are not. Every answer shows its sources and the path it took.

Built with LangGraph, FastAPI, Pinecone, Groq, Tavily and Supabase. The pages are plain HTML, CSS and JavaScript.

## Study this project

Read in this order:

1. [Project overview](docs/PROJECT_OVERVIEW.md) - the problem and what was built (3 minutes).
2. [System architecture](docs/SYSTEM_ARCHITECTURE.md) - the parts, the agent and one question's journey (5 minutes).
3. [Tech stack](docs/TECH_STACK.md) - the tools and versions.
4. The code: start at `app/agent/graph.py`, then the files in `app/agent/nodes/`. Every folder has a short README.
5. [Decisions](docs/DECISIONS.md) - why it is built this way.
6. [Known issues](docs/KNOWN_ISSUES.md) and [progress](docs/DEVELOPMENT_PROGRESS.md) - what is missing and what was done.

Picking up where someone left off? Read [handover/CURRENT_SESSION.md](handover/CURRENT_SESSION.md).

## Run it

You need Python 3.11 or newer and free accounts at Pinecone, Tavily, Groq and Supabase.

1. Make a virtual environment and activate it: `python -m venv .venv` (with conda, see below).
2. `pip install -r requirements.txt` (big the first time: it includes PyTorch).
3. Copy `.env.example` to `.env` and put your keys there. The app reads only `.env`.
4. **Pinecone:** make a key ([steps](app/rag/README.md)), then load the documents: `python -m app.rag.ingest`
5. **Tavily:** make a key ([steps](app/tools/README.md)) and set `TAVILY_API_KEY`.
6. **Groq:** make a key at https://console.groq.com and set `GROQ_API_KEY`.
7. **Supabase:** follow [`supabase/README.md`](supabase/README.md) (project, SQL files, keys, sign-up email). Check it: `python -m app.supabase.check --full`
8. `uvicorn app.main:app --reload`, open http://127.0.0.1:8000, click **Open the Chat** and create an account.
9. Make yourself the first admin with the one SQL line in `supabase/README.md`. Others can then press **Request staff access** in the portal, and you approve them on the Users page.

**Test it:** `pip install -r requirements-dev.txt`, then `pytest` (no keys or tokens). `python -m evals` checks search quality with the real services. Adding `--agent` or `--agent --judge` spends Groq tokens ([details](evals/README.md)).

**Emergency key (optional):** `ADMIN_API_KEY` in `.env` opens the Staff Portal when accounts cannot be used. Leave it empty otherwise.

**Using conda?** Switch off the shared "user" packages, which would otherwise win over the environment's own:

```
conda create -n agentic-rag python=3.11 -y
conda activate agentic-rag
conda env config vars set PYTHONNOUSERSITE=1
conda deactivate
conda activate agentic-rag
```

**Using Docker?** Load the documents once (step 4), then `docker build -t it-support-copilot .` and `docker run --env-file .env -p 8000:8000 it-support-copilot`. Keys are never copied into the image. Mount a volume on `/app/data` to keep the audit log and uploads, and stop with `docker stop -t 40` so answers in progress can finish. The image has not been test-built yet.

## Where do I change...?

- the flow or retry rules: `app/agent/graph.py`
- what the AI is told: `app/agent/prompts.py` (a version published on Agent Studio wins)
- what one step does: its file in `app/agent/nodes/`
- the live status words: `app/agent/progress.py`
- a new source (tickets, HR docs): a new file in `app/tools/`
- file types or chunking: `app/rag/ingest.py`
- settings: `.env` (the full list is in `app/config.py`)
- sign-in and roles: `app/api/account.py`, `app/supabase/access.py`, `supabase/access_schema.sql`
- saved chats: `app/api/conversations.py`, `app/supabase/conversations.py`
- question limits: `app/ratelimit.py`, `app/api/limits.py`
- the audit log: `app/audit.py`
- security headers: `app/headers.py`
- a staff page: `ui/staff/<page>/`, with its numbers in `app/control/` ([guide](app/control/README.md))
- the chat page: `ui/chat/`; sign-in in the browser: `ui/shared/auth.js`
- how answers are scored: `evals/`

Something looks wrong? See [troubleshooting](docs/troubleshooting.md).
