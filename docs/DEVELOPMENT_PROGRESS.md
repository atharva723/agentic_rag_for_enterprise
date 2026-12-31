# 6. Development progress

## The journey (2026)

| When | What was added |
|---|---|
| Nov 16 | First version: agent, document search, web search, chat page |
| Nov 22–23 | Saved chats, memory, sign-in |
| Nov 26–28 | Question limits, sign-up emails, Web search button |
| Dec 21–22 | Evaluation tool and page, Staff Portal redesign, first audit fixes |
| Dec 24 | Agent Studio: change prompts and models without code, test, publish, roll back |
| Dec 27 | Roles, staff access requests, two-step sign-in, account page |
| Dec 29 | Two-part questions handled per part |
| Dec 31 | Tickets and documents MCP servers, chat drafts, staff Tickets page |

## Problems I hit, and the fixes

Good stories for "tell me about a hard bug".

| Problem | Cause | Fix |
|---|---|---|
| The web returned a stranger's admin password | A look-alike product name | Company questions never go to the web |
| Fresh outage news was graded "weak" | Web pages are noisy for the small model | The big model grades web pages |
| Half an answer got thrown away | One grade for a two-part question | Each part has its own evidence and grade |
| A password could reach the web | The router returned a blank search, so the raw message was used | A blank search never leaves the company |
| 50 MB was accepted before sign-in | The body is read before the check | A size limit runs first |
| A table was filed under the wrong heading | Word tables were read after all the text | Read them in document order |
| A user could fake what the bot "said" | Users can write to their own chat | Keep a fingerprint of the real answer |
| Ticket drafts invented error messages | The model filled gaps | It may use only what was said |
| "Fix this plan" kept the wrong rules | No company search when editing a file | A changed file is always checked against the documents |
| Forwarding the login token to a server | MCP forbids it | A one-minute pass per server |

## How it is checked

- `pytest`: 1,100+ tests with fakes, plus the MCP servers run for real on local ports.
- `python -m evals`: 38 questions and 11 follow-ups against the real services.
- Each feature was also tried with real models and in a browser.

## Still to do

| Item | Notes |
|---|---|
| Hybrid search, with adjustable weights | Search by meaning and exact words. Needs a `dotproduct` Pinecone index and reloading. In `app/rag/store.py` |
| Re-ranker, with a cut-off score | A second model reorders results (`CrossEncoder` or Pinecone rerank). After the company search |
| Both settings on Agent Studio | Add to `app/studio.py` and `app/control/agent_map.py` (needs decimals) |
| Close open sign-ups | Supabase → Authentication → turn off "Allow new users to sign up", hide **Create Account** |
| Deploy | Build the Docker image and host it behind HTTPS |
