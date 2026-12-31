# staff/

The Staff Portal. Pages open only for staff and admin accounts (admins enter a two-step code). The server and database enforce this; the hidden page is only for looks.

| Folder | Page | Shows |
|---|---|---|
| `overview/` | Overview | Service dots, key numbers, questions per day, tokens used, latest questions |
| `sessions/` | Sessions | Chats or single questions, with filters; why some failed |
| `sessions/view/` | One chat | Each question, its answer and its trace; mark reviewed |
| `tickets/` | Tickets | Everyone's tickets; reply, change status or priority |
| `kb/` | Knowledge Base | Documents and their chunks; upload, delete (admin), upload history |
| `studio/` | Agent Studio | The agent's map; change prompts, models and numbers; test, publish (admin), roll back |
| `evals/` | Evaluation | Scores over time and a button to run a check |
| `health/` | Health | One line per service |
| `users/` | Users (admin) | Approve requests, change roles, suspend, delete |

`portal.js` and `staff.css` are shared by all pages (tables, badges, charts, dates). Every page has the same menu.
