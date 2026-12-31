# IT Support Agentic RAG Copilot

An IT help assistant for a company's employees. It answers from the company's own documents first, checks whether that is good enough, and searches the web only when it isn't. It can also raise support tickets and write or check documents, after the person confirms.

Built with LangGraph, FastAPI, Pinecone, Groq, Tavily, Supabase and two MCP servers. Plain HTML, CSS and JavaScript pages.

## Learn the project (for interviews too)

Read these in order. Together they tell the whole story.

| # | Page | You will know |
|---|---|---|
| 1 | [Project overview](docs/PROJECT_OVERVIEW.md) | The problem, what it does, how to demo it |
| 2 | [System architecture](docs/SYSTEM_ARCHITECTURE.md) | How the parts work and how one question flows |
| 3 | [Tech stack](docs/TECH_STACK.md) | Each tool and why it was chosen |
| 4 | [Decisions](docs/DECISIONS.md) | The "why" answers an interviewer asks for |
| 5 | [Known issues](docs/KNOWN_ISSUES.md) | Limits and what you would do next |
| 6 | [Development progress](docs/DEVELOPMENT_PROGRESS.md) | How it was built, bugs found and fixed |

Then read the code, starting at [`app/agent/graph.py`](app/agent/graph.py). Every folder has a short README. Picking up work? Read [handover/CURRENT_SESSION.md](handover/CURRENT_SESSION.md).

## Run it

You need Python 3.11+ and free accounts at Pinecone, Tavily, Groq and Supabase.

1. `python -m venv .venv`, activate it, then `pip install -r requirements.txt` (big the first time: it includes PyTorch).
2. Copy `.env.example` to `.env` and add your keys. The app reads only `.env`.
3. Set up [Pinecone](app/rag/README.md) and load the documents: `python -m app.rag.ingest`
4. Add keys for [Tavily](app/tools/README.md) (`TAVILY_API_KEY`) and Groq (`GROQ_API_KEY`, from https://console.groq.com).
5. Set up [Supabase](supabase/README.md), then check it: `python -m app.supabase.check --full`
6. `uvicorn app.main:app --reload`, open http://127.0.0.1:8000 and create an account. Make yourself admin with the SQL line in the Supabase guide.
7. For tickets and files, set `MCP_TICKETS_KEY` and `MCP_DOCUMENTS_KEY` in `.env` and start the two [MCP servers](mcp_servers/README.md) in two more terminals.

**Tests:** `pip install -r requirements-dev.txt`, then `pytest`. No keys or tokens needed.

**Using conda?** Also run `conda env config vars set PYTHONNOUSERSITE=1` in your environment, so shared packages don't override its own.

**Docker:** load the documents once, then `docker build -t it-support-copilot .` and `docker run --env-file .env -p 8000:8000 -v data:/app/data it-support-copilot`. Not test-built yet.

## If something breaks

- **"Accounts are not set up" or "Sign-in is not fully set up":** check the Supabase keys in `.env` and run `supabase/access_schema.sql`.
- **"The AI service is busy":** Groq's free limit. Wait a minute, or until tomorrow.
- **Every answer is "could not confirm":** the documents aren't loaded. Check with `python -m app.rag.store`.
- **No paperclip or ticket button:** the MCP keys are missing. **"Server is not available":** start that server.
- **Staff Portal says employee account:** press **Request staff access**, or make yourself admin (step 6).

The System Health page in the Staff Portal shows what is wrong with each service.

## Where to change things

| To change | Look in |
|---|---|
| The agent's flow and retries | `app/agent/graph.py` |
| What the AI is told | `app/agent/prompts.py`, or the Agent Studio page |
| One step of the agent | `app/agent/nodes/` |
| Tickets and files | `app/mcp_client/`, `app/api/actions.py`, `mcp_servers/` |
| Loading and searching documents | `app/rag/` |
| Sign-in, roles, saved chats | `app/api/`, `app/supabase/`, `supabase/` |
| Staff pages | `ui/staff/`, numbers in `app/control/` |
| Scoring the answers | `evals/` |
