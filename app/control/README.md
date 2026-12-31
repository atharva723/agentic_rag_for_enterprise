# control/

Works out what the Staff Portal shows. It mostly reads; the routes are in `app/api/control.py`.

| File | Page | What it does |
|---|---|---|
| `runs.py` | Overview, Sessions | Numbers, lists and one question in full, from the audit log. `OUTCOMES` defines each outcome |
| `sessions.py` | Sessions | Chats, with answers read from saved messages |
| `failures.py` | Sessions | Questions that failed or weren't confirmed, with common reasons |
| `people.py` | Sessions, Tickets | Emails beside user ids |
| `kb.py` | Knowledge Base | What the assistant can search, and the upload history |
| `agent_map.py` | Agent Studio | The agent's graph with what each step uses |
| `evalruns.py` | Evaluation | Past runs, and starting a new one as its own process |
| `system.py` | Health | One free, read-only check per service |

## Good to know

- Numbers come from `data/audit.db`, the complete copy on this server. A day means the viewer's own day.
- The audit log holds no answers. A session reads them from the saved chat. Because people can write into their own chat, only the answer matching the stored fingerprint is shown (older records are marked unverified).
- Health checks cost no AI tokens or search credits. Results are kept for 30 seconds (Tavily's credit count for 5 minutes, because it allows only 10 reads in 10 minutes).
- An evaluation runs as a separate process, one at a time.

To add a number: compute it in `runs.py`, show it in `ui/staff/`, and test it in `tests/test_control.py`. A new fact needs a new column in `app/audit.py` first.
