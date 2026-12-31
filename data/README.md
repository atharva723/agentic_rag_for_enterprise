# data/

| Item | What it is |
|---|---|
| `kb/` | The company IT documents, made up for NovaRetail. `python -m app.rag.ingest` loads them |
| `uploads/` | Documents staff uploaded |
| `audit.db` | Every question and upload (a SQLite file) |
| `studio.db` | Published Agent Studio versions |
| `tickets.db`, `documents.db` | Made by the MCP servers. Files are forgotten after 24 hours |
| `evals/` | One file per evaluation run |

Everything except `kb/` is created while running and is not in git. Once loaded, the app answers from Pinecone and never reads `kb/` again. `kb/` has no README on purpose: it would be loaded as a company document.
