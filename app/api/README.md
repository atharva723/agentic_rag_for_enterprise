# api/

The web routes. They check the input, call the right code and return JSON. Sign-in is sent as `Authorization: Bearer <token>`.

| File | Routes |
|---|---|
| `chat.py` | `GET /api/health` (lists `features` that are on). `run_agent()`; a busy AI becomes a 429 |
| `conversations.py` | Saved chats: list, create, rename, delete, read; ask with `POST /api/conversations/{id}/messages` or `.../messages/stream` |
| `streaming.py` | Server-Sent Events. The job runs in its own thread, so closing the tab doesn't stop it |
| `limits.py` | Question and request limits per person |
| `account.py` | `current_user`, `require_staff`, `require_admin`; `/api/me`, devices, data download, account deletion, `/api/config` |
| `users.py` | Admin only: accounts, roles, access requests (`/api/admin/users...`) |
| `actions.py` | Confirm a draft (`POST /api/actions`), attach and download files (`/api/files`), staff tickets (`/api/staff/tickets`) |
| `admin.py` | Upload (`POST /api/ingest`) and delete (`DELETE /api/documents/{name}`, admin) |
| `control.py` | Staff data under `/api/staff/...`: overview, sessions, questions, failures, knowledge base, agent studio, evaluation, health |

## Asking a question

```
POST /api/conversations/{id}/messages/stream   {"question": "...", "web": false, "file_id": ""}
```

The server checks the chat is yours **before** spending any AI tokens, loads earlier messages itself (a history sent by the page is ignored), and streams:

- `step` events while the agent works,
- then `answer`: `{"answer", "source_used", "citations", "trace", "action", "saved", "title", "warnings"}` (`action` is a draft to confirm), or `error`.

## Status codes

401 sign in again · 403 not allowed · 404 not found or not yours · 413 too large · 422 bad input · 429 busy or over your limit · 503 a service is unreachable or off.
