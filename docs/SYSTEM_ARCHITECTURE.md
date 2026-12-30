# System architecture

## The big picture

```
Browser pages (ui/)
   |  a question goes up; the steps and the answer come back live
   v
Web server: FastAPI (app/api/)      checks the sign-in and the question limit first
   |-- Supabase (app/supabase/)     accounts, roles and each person's saved chats
   |-- Audit log (app/audit.py)     every question and how it went
   |-- Staff portal (app/control/)  numbers, chats, documents, agent settings, evaluation, health
   v
Agent: LangGraph (app/agent/)
   |-- Pinecone (app/rag/)          the company documents, found by meaning
   |-- Tavily (app/tools/)          public web search, only when the documents fall short
   '-- Groq (app/agent/llm.py)      the language models that route, grade and write
```

## Where the code lives

| Folder | What is inside |
|---|---|
| [`app/agent/`](../app/agent/README.md) | The agent. **Start at `graph.py`.** |
| [`app/api/`](../app/api/README.md) | The web routes |
| [`app/rag/`](../app/rag/README.md) | Loading documents and searching them |
| [`app/tools/`](../app/tools/README.md) | Web search |
| [`app/supabase/`](../app/supabase/README.md) | Sign-in, roles, saved chats |
| [`app/control/`](../app/control/README.md) | The Staff Portal's numbers |
| [`ui/`](../ui/README.md) | Web pages, one folder per page |
| [`supabase/`](../supabase/README.md) | Database SQL and set-up |
| [`evals/`](../evals/README.md) | Scores the assistant |
| [`tests/`](../tests/README.md) | Tests (no keys needed) |

Rule: calls only go downhill. `api` calls the others; the agent calls `rag` and `tools`; nothing calls back up (see [`app/README.md`](../app/README.md)).

## The life of one question

1. The chat page sends the question to `app/api/conversations.py`.
2. The server checks the sign-in and the per-person limit.
3. It loads the chat's last few messages, so follow-ups make sense.
4. The agent answers (below), sending each step back to the page as it happens.
5. The question and answer are saved in Supabase.
6. A record is written to the audit log (never the answer itself).

## The agent

```
route_question ──► small talk? ──► answer_direct
      │
      │ IT question: split into 1 or 2 parts
      ▼
retrieve_kb ──► grade_evidence ──► all parts good ──► generate_answer
      ▲              │
      │              ├─ a weak part the web could answer ──► search_web ──► grade_evidence
      │              │
      └─ rewrite_query ◄─ weak parts left, one retry
                     │
                     └─ after the retry: some good ──► generate_answer (says what is missing)
                                          none good ──► fallback_answer
```

The steps share one set of notes, the **state** (`app/agent/state.py`). Its main piece is `parts`:

```python
{"query": "stolen work laptop", "public": False, "docs": [...], "web": False, "grade": "good"}
```

Each part is searched, graded and retried on its own, so one part can never sink or replace the other. `summary()` copies the parts into flat fields (`query`, `docs`, `grade`) for the log and the staff pages.

The rules that choose the next step are `after_router` and `after_grade` in `graph.py`.

### Example

"How do I report a phishing email, and what is new in Windows 11?"

```
Router → KB (search: report phishing email) + also: new in latest Windows 11 update
Private KB retrieval → 8 chunks
KB evidence grade → GOOD for “report phishing email”
KB evidence grade → WEAK for “new in latest Windows 11 update”
Web search → 4 results
Web evidence grade → GOOD for “new in latest Windows 11 update”
Answer generated from PRIVATE KB and WEB SEARCH
```

The phishing steps come from the company guide, the Windows news from the web, and the answer says which is which.

## Where data is kept

| Data | Where |
|---|---|
| Document chunks | Pinecone |
| Accounts, roles, chats | Supabase |
| Audit log | `data/audit.db` first, then a copy in Supabase |
| Agent Studio versions | `data/studio.db` |
| Evaluation runs | `data/evals/`, then Supabase |

## Safety in short

- Company questions never go to the web (unless the person turns **Web search** on).
- Only the cleaned search text leaves the network.
- Passwords and keys are never written into answers.
- Pages load only their own scripts (`app/headers.py`).
- Staff and admin rights are checked by the server **and** the database.

Why it is built this way: [DECISIONS.md](DECISIONS.md). What it can't do: [KNOWN_ISSUES.md](KNOWN_ISSUES.md).
