# nodes/

The steps of the agent, one small file per job. A step is a plain function. It reads the state, does one thing, and returns only what it changed.

- `router.py` - `route_question`: is this an IT question or just chat? It also cleans the question into a short search query (fixes typos, drops names and secrets), splits two topics or problems into two parts, and decides for each part if public web pages could answer it. In a follow-up it first restates the message as a complete question, using the earlier messages of the chat; every later step works on that restated question. A chat's first message is routed exactly as before. If the person turned Web search on, it opens the web for a question it judged company-only and adds "Web search turned on by you" to the decision path (not for small talk, and not when its own reply was unreadable).
- `retriever.py` - `retrieve_kb` and `search_web`: collect the evidence, separately for each part. A good part keeps what it has; only weak public parts go to the web. If a web search fails, the flow carries on without it.
- `grader.py` - `grade_evidence`: is each part's evidence good enough? (`good` or `weak`). Web pages are judged by the bigger model, because they are noisier.
- `rewriter.py` - `rewrite_query`: make each weak part's search better, and count the retry.
- `answerer.py` - `generate_answer`, `answer_direct`, `fallback_answer`: write the reply. `generate_answer` uses only the good parts and names any part it could not confirm. An answer with web pages starts with a notice saying so, plus a "Heads up" line when a "now" or "latest" question only found old pages. Sources are cited only for evidence the model was given. The fallback always starts with a notice that the evidence was too weak. Every reply is tidied for the chat page: no markdown symbols, and look-alike spaces and hyphens made plain, so file names and links can be copied.

Steps never call each other. Only `../graph.py` decides the order. Each step adds lines to the decision path (the "trace") that the chat page shows.

To add a step: write a function here, then add it to `graph.py`.
