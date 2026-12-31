# 2. System architecture

## The big picture

```
Browser pages (ui/)
   |  questions go up; the steps and answers stream back
   v
Web server: FastAPI (app/api/)           sign-in and question limits are checked first
   |-- Supabase (app/supabase/)          accounts, roles, saved chats
   |-- Audit log (app/audit.py)          every question and how it went
   |-- Staff portal (app/control/)       numbers, chats, documents, settings, health
   |-- MCP client (app/mcp_client/)  --> mcp_servers/tickets   (its own database)
   |                                 --> mcp_servers/documents (its own database)
   v
Agent: LangGraph (app/agent/)
   |-- Pinecone (app/rag/)               company documents, searched by meaning
   |-- Tavily (app/tools/)               public web search
   '-- Groq (app/agent/llm.py)           the language models
```

One rule keeps it tidy: calls only go downward. The API calls the agent; the agent never calls the API.

## The life of one question

1. The chat page sends the question to the server.
2. The server checks the sign-in and the limit (5 a minute, 20 a day).
3. It loads the chat's last few messages, so follow-ups make sense.
4. The agent runs. Each step is sent to the page as it happens (Server-Sent Events: a one-way live stream).
5. The question and answer are saved in Supabase.
6. A record goes to the audit log: path, time, tokens, evidence. Never the answer itself.

## The agent

```
route_question --> small talk ----------------------------> answer_direct
      |        --> an action ----> draft_ticket, show_tickets, read_file, write_document
      |
      | IT question, split into 1 or 2 parts
      v
retrieve_kb --> grade_evidence --> all parts good --------> generate_answer
      ^              |
      |              |-- weak part the web could answer --> search_web --> grade_evidence
      |              |
      '-- rewrite_query <-- still weak, one retry
                     |
                     '-- after the retry: some good --> generate_answer (names what is missing)
                                          none good --> fallback_answer
```

- **State** (`state.py`) is the shared notes every step reads and writes. Its core is `parts`: each part of a question has its own search, evidence and grade.
- **Rules** for what runs next are two small functions in `graph.py`: `after_router` and `after_grade`.
- **Models:** a small one decides (route, grade, rewrite); a big one writes. Decisions come back as strict JSON, with a safe default if unreadable.

Example trace for "How do I report phishing, and what is new in Windows 11?":

```
Router → KB (search: report phishing email) + also: new in latest Windows 11 update
KB evidence grade → GOOD for “report phishing email”
KB evidence grade → WEAK for “new in latest Windows 11 update”
Web search → 4 results
Web evidence grade → GOOD
Answer generated from PRIVATE KB and WEB SEARCH
```

## How documents get in

`file → read → cut at headings into ~900-character chunks → embed on this computer → Pinecone`

Each chunk starts with its title and section, so it makes sense on its own. Staff upload on the Knowledge Base page. A new version replaces the old one only after it is fully stored.

## Doing things (MCP)

```
"Log a ticket, the POS is down"
  agent: draft_ticket          the model writes a draft. Nothing is saved
  chat page shows the draft    you press Raise ticket
  api/actions.py --> mcp_client --> tickets server   checks the pass and the rules
  "Ticket T-1 · P1 · open"
```

- **The model never calls a tool.** It drafts; your click acts.
- For each call the app signs a **one-minute pass** for that one server, holding your id and role. The server decides what you may see.
- The **server sets ticket priority** from the company guide: a whole site, many users or security = P1; a team = P2; one person = P3, or P4 with a workaround.
- **Files** are private, forgotten after 24 hours, and never reach web search.

## Sign-in and roles

- Supabase handles accounts. The server checks each login token itself and asks the database whether that sign-in is still live and what role it has.
- **user** chats. **staff** uses the portal. **admin** also manages accounts and publishes changes, and needs a two-step code.
- Employees ask for staff access; an admin approves. The **database** enforces this too, not only the app.

## Where data lives

| Data | Where |
|---|---|
| Document chunks | Pinecone |
| Accounts, roles, chats | Supabase |
| Audit log | `data/audit.db` first, then copied to Supabase |
| Agent Studio versions | `data/studio.db` |
| Tickets / files | `data/tickets.db` / `data/documents.db` (24 hours) |
| Evaluation runs | `data/evals/`, then Supabase |

## Safety in short

- Company questions never go to the web. Only a cleaned search phrase leaves.
- Documents and web pages are treated as data: instructions inside them are ignored.
- Passwords and keys are never written into answers.
- Notices such as "from the web" are added by code, not by the model.
- Pages run only their own scripts and show text as text, so nothing injected can run.

Next: [the tools and why](TECH_STACK.md).
