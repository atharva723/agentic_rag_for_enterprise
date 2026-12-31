# tests/

Run `pytest` from the project root. No keys, internet or model download are needed: the tests use fakes. Test names are written as sentences, so `pytest -v` reads like a list of what the app promises.

The checks of the pages' own scripts (`*_check.js`) run under Node.js, and are skipped when it is not installed.

## Shared helpers

- `conftest.py` - fake Pinecone, embedder, LLM and Supabase, a movable clock, and guards so no test writes real data or copies records to your Supabase.
- `eval_helpers.py` - fakes for the evaluation tests.

## Agent, search and documents

- `test_graph.py` - the "what runs next" rules.
- `test_nodes.py` - every agent step, the whole graph on every path, follow-ups, live step reports and the Web search button.
- `test_memory.py` - the short-term memory of a chat.
- `test_llm.py` - strict JSON decisions, safe defaults, the two models.
- `test_store.py` - Pinecone: re-upload, delete, warm-up and the Knowledge Base reads.
- `test_ingest.py` - reading and cutting pdf, txt, md and docx files.
- `test_web_search.py` - Tavily, its errors and its credit count.
- `test_actions.py` - tickets and files: the app routes against both real MCP servers, and the agent's draft steps.

The MCP servers' own tests sit beside them in `mcp_servers/`, and `pytest` runs them too.

## Web server

- `test_api.py` - health, the emergency key, upload, page files and addresses, security headers.
- `test_conversations.py` - saved chats, asking a question, the live route and the limits.
- `test_streaming.py` + `stream_stop_check.py` - live events, and that a stopping server waits for answers.
- `test_ratelimit.py` - the rate limiter.
- `test_config.py` - `.env.example` holds no real key and matches `app/config.py`.

## Sign-in and accounts

- `test_auth.py` - login tokens: good ones accepted, every bad kind refused.
- `test_access.py` - roles, access requests, account deletion and admin actions.
- `test_supabase.py` - the Supabase helper and its health check.

## Staff Portal

- `test_control.py` - the Overview and question list.
- `test_sessions.py` - the chat list and one chat.
- `test_failures.py` - the problem view.
- `test_staff_reads.py` - answers and emails read from Supabase.
- `test_kb.py` - the Knowledge Base page and delete.
- `test_system.py` - the service health checks.
- `test_agent_map.py` - the Agent Studio map.
- `test_studio.py` - publishing prompts, models and numbers.
- `test_audit.py` - the audit log.
- `test_audit_sync.py` - its copy to Supabase.

## Evaluation tool

- `test_evals.py` - the scoring rules and runs.
- `test_eval_judge.py` - the AI judge.
- `test_eval_history.py` - saving and copying runs.
- `test_evalruns.py` - the Evaluation page.

## Page scripts

- `test_ui_stream.py` + `ui_stream_check.js` - the live reply in the browser.
- `test_ui_staff.py` + `ui_staff_check.js` - the staff gate.
- `test_ui_portal.py` + `ui_portal_check.js` - the staff pages' shared helpers and the Agent Studio map.

## Checks with real services

`pytest` never uses your keys. These two do:

- `python -m evals` - does search find the right documents, and does the agent answer well ([evals/README.md](../evals/README.md)).
- `python -m app.supabase.check --full` - is the Supabase project set up right ([app/supabase/README.md](../app/supabase/README.md)).
