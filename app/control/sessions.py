"""What the staff Sessions page shows: the chats people had with the assistant, and the questions of one chat in order.

A session is one saved chat: the questions in the audit log that share a conversation_id. The log keeps each question and how it went, never
the answer (see app/audit.py), so a session is its questions, and each one opens its full path on the Executions page. A chat has no name
here: its title lives in Supabase, behind the person's own privacy rules, so the page shows the chat's first question instead. A question
asked before accounts existed has no chat and belongs to no session. Everything here only reads.
"""
from datetime import datetime

from app.control import runs

CUT = 160  # characters of a chat's first question in the list
SHOWN = 500  # the most questions of one chat that are listed

# The facts of one chat, worked out by the database. A question counts as failed unless it was answered: that is a busy or an error run, and
# any status this code does not know (the same rule as the Overview).
SUMMARY = (
    "MAX(user_id) AS user_id, COUNT(*) AS questions, "
    "SUM(CASE WHEN COALESCE(NULLIF(status, ''), 'ok') = 'ok' THEN 0 ELSE 1 END) AS failed, "
    "MIN(id) AS first_id, MAX(id) AS last_id, MIN(created_at) AS started_at, MAX(created_at) AS last_at"
)


def _summary(row) -> dict:
    return {"id": row["conversation_id"], "user_id": row["user_id"], "questions": row["questions"], "failed": row["failed"], "started_at": row["started_at"], "last_at": row["last_at"]}


def sessions(days: int = 30, tz_minutes: int = 0, user: str = "", limit: int = 25, before: int | None = None, now: datetime | None = None) -> dict:
    """One page of chats, the one with the newest question first: `{"items", "totals", "next"}`.

    A chat is listed when it had a question in the period, and its numbers cover the whole chat. `user` is the start of a user id. `before`
    is the `next` of the page before this one, and `next` is None at the end. `totals` counts every match, not only this page: the chats, the
    people, their questions and how many of those failed. A chat is shown by its first question as `title`."""
    who, args = "", []
    if user:
        who, args = "AND user_id LIKE ? ESCAPE '\\'", [runs.like_text(user) + "%"]
    args.append(runs.period_of(days, tz_minutes, now).began)
    chats = f"WITH chats AS (SELECT conversation_id, {SUMMARY} FROM query_audit WHERE conversation_id <> '' {who} GROUP BY conversation_id HAVING MAX(created_at) >= ?)"  # no chat (NULL) or an empty one is no session
    counted = runs.read(f"{chats} SELECT COUNT(*), COUNT(DISTINCT user_id), COALESCE(SUM(questions), 0), COALESCE(SUM(failed), 0) FROM chats", args)
    page_args = [*args, *([before] if before else []), limit + 1]
    rows = runs.read(f"{chats} SELECT * FROM chats{' WHERE last_id < ?' if before else ''} ORDER BY last_id DESC LIMIT ?", page_args)
    shown = rows[:limit]
    firsts = [row["first_id"] for row in shown]
    first_questions = {r["id"]: r["question"] for r in runs.read(f"SELECT id, question FROM query_audit WHERE id IN ({','.join('?' * len(firsts))})", firsts)} if firsts else {}
    return {
        "items": [{**_summary(row), "title": _cut(first_questions.get(row["first_id"], ""))} for row in shown],
        "totals": dict(zip(("sessions", "people", "questions", "failed"), counted[0] if counted else (0, 0, 0, 0))),
        "next": shown[-1]["last_id"] if len(rows) > limit else None,
    }


def _cut(question: str) -> str:
    return question if len(question) <= CUT else question[:CUT] + "…"


def session(conversation_id: str) -> dict | None:
    """One chat in full, or None when there is no such chat: its facts and its questions oldest first, each as the Executions list shows it.
    At most SHOWN questions are listed (the first ones), and `truncated` says when the chat has more."""
    found = runs.read(f"SELECT conversation_id, {SUMMARY} FROM query_audit WHERE conversation_id = ?", (conversation_id,))
    if not found or not found[0]["questions"]:  # asking for a chat that is not there still gives one row, with nothing in it
        return None
    rows = runs.read(f"SELECT {runs.LIST_COLUMNS} FROM query_audit WHERE conversation_id = ? ORDER BY id LIMIT ?", (conversation_id, SHOWN))
    summary = _summary(found[0])
    return {**summary, "truncated": summary["questions"] > SHOWN, "items": [runs.list_item(row) for row in rows]}
