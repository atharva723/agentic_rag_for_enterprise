# agent/

The brain: one question in, one answer out. How it flows: [system architecture](../../docs/SYSTEM_ARCHITECTURE.md).

| File | What is in it |
|---|---|
| `graph.py` | The steps and the rules for what runs next. **Start here.** `ask()` is the entry point |
| `state.py` | The shared notes, and the shape of each model decision |
| `nodes/` | The steps, one small file per job |
| `prompts.py` | Every instruction sent to the model. `LOCKED` lists safety lines published wording must keep |
| `llm.py` | The only place that creates the model (Groq) |
| `memory.py` | The last few exchanges of one chat, for follow-ups |
| `progress.py` | The words shown while each step runs |

## Rules worth knowing

- **Company questions don't go to the web**, unless the person turns **Web search** on. Even then only a cleaned search phrase leaves, and a blank one never does.
- **Two parts.** Two questions or problems become two parts, each searched and graded alone.
- **Small talk** is answered directly. A request for information is never small talk.
- **Actions** (ticket, my tickets, document, file) skip search. They only write drafts. If their server is off, the question is answered from the documents instead.
- **File text is never sent to the web.**
- **Notices** ("from the web", "not confirmed") are added by code.

## Models and tokens

| Job | Model |
|---|---|
| Route, grade documents, rewrite, small talk, ticket drafts | `GROQ_FAST_MODEL` (small) |
| Answers, fallback, grading web pages, file and document writing | `GROQ_MODEL` (big) |

A normal question uses about 3,000 tokens, a two-part or web one 4,000 to 6,000. `MAX_RETRIES=0` skips the second try.
