# 3. Tech stack

Exact versions are in `requirements.txt`. All services have a free plan.

## The main pieces

| Tool | Used for | Why this one |
|---|---|---|
| **LangGraph** 1.2.21 | The agent's steps and routing | The flow has loops and choices; a graph shows them clearly and can report each step |
| **FastAPI** 0.162.5 | The web server | Small, fast, checks input for you |
| **Groq** (`gpt-oss-20b`, `gpt-oss-120b`) | The language models | Free, fast, strict JSON replies, and each model has its own daily limit |
| **bge-small-en-v1.5** | Turning text into numbers (384 per chunk) | Free, runs on this computer. Beat `all-MiniLM-L6-v2` on our questions (95% vs 86% first hit) |
| **Pinecone** 10.3.0 | Storing and searching chunks | Managed, free, nothing to run |
| **Tavily** | Web search | Made for AI apps, returns short clean snippets |
| **Supabase** | Accounts, roles, saved chats | Sign-in plus a Postgres database with row-level security |
| **MCP** (`mcp` 2.4.1) | Tickets and documents | The open standard for giving an AI app tools (version 2026-07-28) |
| **SQLite** | Audit log, settings, tickets, files | One file, no server, works offline |
| **Plain HTML, CSS, JavaScript** | All pages | No build step, nothing to learn or update |

## Smaller parts

| Library | Used for |
|---|---|
| pydantic-settings | Settings from `.env` |
| langchain-groq, langchain-text-splitters | Calling Groq, cutting documents |
| sentence-transformers, torch, transformers | Running the embedding model |
| pypdf, python-docx | Reading PDF and Word files, writing Word |
| PyJWT | Checking login tokens and signing MCP passes |
| httpx | Calling Tavily and Supabase directly (no SDKs) |
| pytest | 1,100+ tests, none needing a key |

Next: [why it is built this way](DECISIONS.md).
