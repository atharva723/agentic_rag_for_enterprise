# Current session

**Last updated:** 31 December 2026

## Where we stopped

The last work before this (audit fixes, two-part questions, study docs) is committed (`8921a42`).

**Built, tested and not committed:** the two MCP servers and their use in the app, then a clean-up.

- `mcp_servers/tickets/` and `mcp_servers/documents/` (no `list_documents`; files live 24 hours).
- The app: `app/mcp_client/` (connection, tickets, documents), agent steps `tickets.py` and `files.py`, `app/api/actions.py`, chat cards and file attach, the staff Tickets page.
- Docs rewritten as a study path: `README.md` → `docs/` pages 1 to 6. Short folder READMEs. Removed the KB prompt, troubleshooting, `future-feature.md` (now in DEVELOPMENT_PROGRESS) and `notebooks/`.
- Checks: all `pytest` tests pass; real questions and a browser run (with Supabase stood in for) passed.

## Next steps

1. Set `MCP_TICKETS_KEY` and `MCP_DOCUMENTS_KEY` in `.env`, start both servers, try it with your real sign-in, and commit.
2. Optional: run `python -m evals --agent --all` to score all 38 questions. It uses a large part of one day's free Groq budget.
3. Optional ideas: PDF downloads; keep the Confirm card after a reload; other MCP clients (needs OAuth).

## Set-up reminders

If not done yet: run `supabase/access_schema.sql` again in Supabase and make your first admin (`supabase/README.md`).
