# app/

All the Python of the web app. Start at `main.py`, then `agent/graph.py`.

| Folder | Its job |
|---|---|
| [`agent/`](agent/README.md) | Decides what to do with each question |
| [`api/`](api/README.md) | The web routes |
| [`rag/`](rag/README.md) | Loads documents and searches them |
| [`tools/`](tools/README.md) | Web search |
| [`mcp_client/`](mcp_client/README.md) | Talks to the ticket and document servers |
| [`supabase/`](supabase/README.md) | Accounts, saved chats, locked tables |
| [`control/`](control/README.md) | The numbers behind the Staff Portal |

| File | What it does |
|---|---|
| `main.py` | Starts the app, serves the API and pages, limits request size, warms up, copies audit records |
| `config.py` | Every setting, read from `.env` |
| `studio.py` | Prompts, models and numbers staff can change without code, with versions |
| `audit.py` | One record per question, in SQLite, then copied to Supabase. Never stores answers |
| `ratelimit.py` | Per-person limits, kept in memory |
| `headers.py` | Security headers for the pages |

**Calls only go downward.** `api` may call anything below it. `agent` calls `rag`, `tools` and `mcp_client`. `control` reads `audit`, `rag`, `tools` and `supabase`. `config` and `studio` may be read by all. Nothing calls back up (except `app/supabase/check.py`, a command-line check), and `app/` never imports `evals/` or `mcp_servers/`.
