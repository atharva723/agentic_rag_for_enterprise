# Tech stack

Exact versions are pinned in `requirements.txt` (the app) and `requirements-dev.txt` (adds tests). Update this page when they change.

## Services (all have a free plan)

| Service | Used for |
|---|---|
| Groq | The language models: `openai/gpt-oss-20b` (small decisions) and `openai/gpt-oss-120b` (answers) |
| Pinecone | Storing and searching the company documents |
| Tavily | Public web search |
| Supabase | Accounts, roles, saved chats, copies of the audit log and evaluation runs |

## Python (3.11 or newer)

| Library | Version | Used for |
|---|---|---|
| fastapi, uvicorn | 0.162.5, 0.54.0 | The web server |
| pydantic-settings | 2.16.2 | Settings from `.env` |
| python-multipart | 0.0.33 | File uploads |
| langgraph | 1.2.21 | The agent's steps and routing |
| langchain-core, langchain-groq | 1.8.0, 1.1.3 | Talking to Groq |
| pinecone | 10.3.0 | Pinecone |
| sentence-transformers, torch, transformers | 6.3.0, >=2.6, 5.23.0 | Turning text into numbers (embeddings) on your computer |
| langchain-text-splitters | 1.1.3 | Cutting documents into chunks |
| pypdf, python-docx | 7.0.1, 1.2.0 | Reading PDF and Word files |
| PyJWT | 2.15.1 | Checking sign-in tokens |
| httpx | 0.28.1 | Calling Tavily and Supabase (no SDKs) |
| pytest | 9.2.0 | Tests |

The embedding model is `BAAI/bge-small-en-v1.5` (384 numbers per text).

## Web pages

Plain HTML, CSS and JavaScript. No framework and no build step. The only outside script is Supabase's sign-in library (2.119.2), kept in `ui/shared/vendor/`. Fonts and icons come from Google Fonts.

Node.js is only needed for a few page tests.
