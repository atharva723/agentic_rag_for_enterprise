# nodes/

The agent's steps. Each is a plain function: it reads the notes, does one job, and returns only what changed. Steps never call each other; `../graph.py` decides the order.

| File | Steps | Job |
|---|---|---|
| `router.py` | `route_question` | IT question, small talk or an action? Tidies the search, splits two parts, decides if the web may be used |
| `retriever.py` | `retrieve_kb`, `search_web` | Collect evidence for each part |
| `grader.py` | `grade_evidence` | Is each part's evidence good enough? |
| `rewriter.py` | `rewrite_query` | A better search for weak parts |
| `answerer.py` | `generate_answer`, `answer_direct`, `fallback_answer` | Write the reply and list only sources the model read |
| `tickets.py` | `draft_ticket`, `show_tickets` | A ticket draft, or your tickets |
| `files.py` | `read_file`, `write_document` | Answer about an attached file, or draft a document |

To add a step: write it here, add it to `graph.py`, and describe it in `app/control/agent_map.py`.
