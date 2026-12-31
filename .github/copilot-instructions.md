# Instructions for Copilot

This is an IT help assistant (LangGraph, FastAPI, Pinecone, Groq, Tavily, Supabase, plain HTML/JS).

**Read first:** `handover/CURRENT_SESSION.md`, then `docs/SYSTEM_ARCHITECTURE.md`. Open problems: `docs/KNOWN_ISSUES.md`.

## How to answer

- Plain, simple words. Short sentences. The main point first. Explain any technical term.

## Rules

- Do not commit unless asked.
- Never print or commit keys. `.env` is private; `.env.example` holds no real values.
- Keep code small and clear. Reuse what exists. Comment only to say why.
- `app/` calls only go downhill (see `app/README.md`).
- `mcp_servers/` never imports `app/`, and `app/` never imports it. The model only drafts; writes happen after the person confirms.
- Web pages: `textContent`, never `innerHTML`. No inline scripts or `<style>` blocks (`app/headers.py`).
- In the agent: never send the raw message or company information to web search.
- If `supabase/*.sql` changes, tell the user to run it again in the Supabase SQL editor.

## Testing

- `pytest` needs no keys. With conda, use the `agentic-rag` environment with `PYTHONNOUSERSITE=1`.
- After changing the agent, try a few real questions, including two-part ones. It spends free Groq tokens, so say how many.

## Keep the docs current

At the end of a task, update `handover/CURRENT_SESSION.md` and `docs/DEVELOPMENT_PROGRESS.md`. Update `DECISIONS.md`, `KNOWN_ISSUES.md` or `SYSTEM_ARCHITECTURE.md` when they change. Keep every page short.
