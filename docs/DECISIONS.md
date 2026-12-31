# 4. Decisions

Each one is a question an interviewer may ask, with the answer and the trade-off.

## The agent

**Why agentic RAG and not plain RAG?**
Plain RAG always answers from whatever it found, even if it is off-topic. Here each result is graded first, so it can try the web, search again, or admit it doesn't know. *Cost:* a few more model calls.

**Why LangGraph, not one big prompt or a free-running agent?**
The flow is known: route, search, grade, maybe web, maybe retry. A graph makes it predictable, testable and visible step by step. A free agent choosing tools would be harder to trust.

**Why grade each part of a question separately?**
With one grade, "VPN from home, and who supplies the coffee?" was graded weak and the VPN guide was thrown away. A web search for one half also replaced company steps for the other. Now each part keeps its own evidence. *Limit:* two parts at most.

**Why two models?**
The small one makes quick decisions; the big one writes. Each has its own free daily limit. The big one also grades web pages, because the small one kept calling fresh outage news "weak".

**How do you stop it making things up?**
It answers only from graded evidence. If none is good, it says so. Notices are added by code, and an AI judge in the evaluation checks faithfulness. *It is still a model:* this lowers the risk, not to zero.

**How do you stop company data leaking to the web?**
The router marks company questions and they never reach the web, even after a retry. Only a cleaned search phrase goes out. A blank phrase never does. This started after a test returned a stranger's admin password for a look-alike product.

**How do follow-ups work?**
The router turns "what if it keeps dropping?" into a full question using the last 3 exchanges, loaded by the server, so the page can't invent history. Later steps see only that question.

**How did you choose chunking and embeddings?**
Cut at headings, about 900 characters with 120 overlap, each starting with its title and section. The embedding model was chosen by testing on our questions, not by name.

## Tickets and files (MCP)

**Why MCP, and why separate servers?**
MCP is the standard way to give an AI app tools. Separate servers can be run, tested and replaced on their own, and another app holding the key could reuse them. Two is enough: tickets and documents are different jobs.

**Why doesn't the model call the tools itself?**
Text in a file or message could trick it (prompt injection). So it only writes a draft, and your click makes the call.

**How does a server know who the user is?**
The app signs a one-minute pass for that server with your id and role. MCP forbids passing on the user's own login token, and a pass for one server is useless on another.

**Why do the servers have no AI?**
Writing and checking happen in the agent. The servers only store, convert and enforce rules, so they are simple, cheap and predictable.

**Why is ticket priority set by the server?**
The company guide says the service desk decides it. Letting people pick would make everything "urgent".

## Security and data

**How is access controlled?**
Three roles, checked by the server and again by database functions. Staff access is requested and approved. Admins need two-step sign-in. An emergency key exists for when accounts can't be used, and is off unless set.

**Why check the session on every request?**
A login token stays valid until it expires. Asking the database (cached 10 seconds) means sign-out and suspension take effect almost at once.

**Why does the audit log not store answers?**
Privacy. It stores a fingerprint, so staff see a saved answer only if it is really what the assistant said (people can write messages into their own chat).

**Why SQLite first, then Supabase?**
Writing locally is fast and never fails because of the network. A background worker copies it up later.

## Simplicity

**Why no React or build step?**
The pages are small. Fewer moving parts to install, update and break.

**Why Server-Sent Events, not WebSockets?**
Updates only flow from server to page. SSE is simpler and runs on normal HTTP.

**Why is there an evaluation tool?**
To know whether a change helped. It scores search (Recall@K, Precision@K, MRR) and answers (right path, sources, facts, and an AI judge).

Next: [limits and next steps](KNOWN_ISSUES.md).
