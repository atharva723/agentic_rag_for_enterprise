"""What the staff Sessions page shows: the chats people had with the assistant, and one chat in full (its questions, answers and flags).

A session is one saved chat: the questions in the audit log that share a conversation_id. The log never holds an answer (see app/audit.py),
so answers are read from the chat's saved messages in Supabase (app/supabase/staff_reads.py) when a chat is opened, and matched to the
questions. A chat its owner deleted keeps its questions and loses its answers. A chat has no name here: the page shows its first question.
A question asked before accounts existed has no chat and belongs to no session. Everything here only reads.
"""
from datetime import date, datetime

from app import audit
from app.control import runs
from app.supabase import staff_reads
from app.supabase.auth import User

CUT = 160  # characters of a chat's first question in the list
SHOWN = 500  # the most questions of one chat that are listed
MATCH_SECONDS = 600  # a saved message this far from the audit record is not that question's answer

# The facts of one chat, worked out by the database. A question counts as failed unless it was answered: that is a busy or an error run, and
# any status this code does not know (the same rule as the Overview).
SUMMARY = (
    "MAX(user_id) AS user_id, COUNT(*) AS questions, "
    f"SUM(CASE WHEN {runs.ANSWERED} THEN 0 ELSE 1 END) AS failed, "
    f"SUM(CASE WHEN {runs.OUTCOMES['unconfirmed']} THEN 1 ELSE 0 END) AS unconfirmed, "
    f"SUM(CASE WHEN {runs.OUTCOMES['attention']} THEN 1 ELSE 0 END) AS attention, "
    f"SUM({runs.ROW_TOKENS}) AS tokens, "
    "MIN(id) AS first_id, MAX(id) AS last_id, MIN(created_at) AS started_at, MAX(created_at) AS last_at"
)
FACTS = ("user_id", "questions", "failed", "unconfirmed", "attention", "tokens", "started_at", "last_at")
TOTALS = ("sessions", "people", "questions", "failed", "attention")


def _summary(row) -> dict:
    return {"id": row["conversation_id"], **{name: row[name] for name in FACTS}}


def sessions(
    days: int = 30, tz_minutes: int = 0, user: str = "", limit: int = 25, before: int | None = None, now: datetime | None = None, *,
    user_ids=(), text: str = "", outcome: str | None = None, start: date | None = None, end: date | None = None, min_tokens: int = 0,
) -> dict:  # fmt: skip
    """One page of chats, the one with the newest question first: `{"items", "totals", "next"}`.

    A chat is listed when one of its questions is in the period and matches `text` and `outcome` (a key of runs.OUTCOMES). `min_tokens` is for
    the whole chat, and its numbers cover the whole chat. `user` is the start of a user id (`user_ids` are more ids to include). `before` is
    the `next` of the page before this one, and `next` is None at the end. `totals` counts every match, not only this page. A chat is shown by
    its first question as `title`."""
    who, args = "", []
    if user:
        clause, args = runs.user_clause(user, user_ids)
        who = f"AND {clause}"
    hit, values = runs.match(days, tz_minutes, now, text=text, outcome=outcome, start=start, end=end)  # one question has to match all of these
    having = [f"SUM(CASE WHEN {' AND '.join(hit)} THEN 1 ELSE 0 END) > 0"]
    args += values
    if min_tokens:
        having.append(f"SUM({runs.ROW_TOKENS}) >= ?")
        args.append(min_tokens)
    chats = f"WITH chats AS (SELECT conversation_id, {SUMMARY} FROM query_audit WHERE conversation_id <> '' {who} GROUP BY conversation_id HAVING {' AND '.join(having)})"  # no chat (NULL) or an empty one is no session
    counted = runs.read(f"{chats} SELECT COUNT(*), COUNT(DISTINCT user_id), COALESCE(SUM(questions), 0), COALESCE(SUM(failed), 0), COALESCE(SUM(attention), 0) FROM chats", args)
    page_args = [*args, *([before] if before else []), limit + 1]
    rows = runs.read(f"{chats} SELECT * FROM chats{' WHERE last_id < ?' if before else ''} ORDER BY last_id DESC LIMIT ?", page_args)
    shown = rows[:limit]
    firsts = [row["first_id"] for row in shown]
    first_questions = {r["id"]: r["question"] for r in runs.read(f"SELECT id, question FROM query_audit WHERE id IN ({','.join('?' * len(firsts))})", firsts)} if firsts else {}
    return {
        "items": [{**_summary(row), "title": _cut(first_questions.get(row["first_id"], ""))} for row in shown],
        "totals": dict(zip(TOTALS, counted[0] if counted else (0,) * len(TOTALS))),
        "next": shown[-1]["last_id"] if len(rows) > limit else None,
    }


def _cut(question: str) -> str:
    return question if len(question) <= CUT else question[:CUT] + "…"


def session(conversation_id: str) -> dict | None:
    """One chat in full, or None when there is no such chat: its facts and its questions oldest first, each as the Executions list shows it, with
    its flags and error. At most SHOWN questions are listed (the first ones), and `truncated` says when the chat has more."""
    found = runs.read(f"SELECT conversation_id, {SUMMARY} FROM query_audit WHERE conversation_id = ?", (conversation_id,))
    if not found or not found[0]["questions"]:  # asking for a chat that is not there still gives one row, with nothing in it
        return None
    rows = runs.read(f"SELECT {runs.LIST_COLUMNS}, detail_json, error FROM query_audit WHERE conversation_id = ? ORDER BY id LIMIT ?", (conversation_id, SHOWN))
    items = [{**runs.list_item(row, cut=None), "flags": runs.flags_of(row, runs.read_json(row["detail_json"], dict) or {}), "error": row["error"]} for row in rows]
    summary = _summary(found[0])
    return {**summary, "title": _cut(items[0]["question"]), "truncated": summary["questions"] > SHOWN, "items": items}


def _when(stamp) -> datetime | None:
    try:
        return datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return None


def match_answers(items: list[dict], messages: list[dict], fingerprints: dict | None = None) -> None:
    """Give each answered question the answer saved in its chat: the same question text, and the closest time. A person can write messages into
    their own chat, so when the audit record holds the answer's fingerprint only that answer is shown, and an answer to a record without one
    is marked `unverified`. Each saved answer is used once, and a question with none gets None."""
    pairs, asked = [], None
    for message in messages:
        if message["role"] == "user":
            asked = message["content"]
        elif asked is not None:
            pairs.append((asked, _when(message.get("created_at")), message["content"]))
            asked = None
    used = set()
    for item in items:
        item["answer"], item["unverified"] = None, False
        at = _when(item["created_at"])
        if item["status"] != "ok" or at is None:  # a run that failed saved nothing
            continue
        known = (fingerprints or {}).get(item.get("id"))
        close = [
            (abs((when - at).total_seconds()), number)
            for number, (question, when, answer) in enumerate(pairs)
            if number not in used and question == item["question"] and when is not None and (known is None or audit.fingerprint(answer) == known)
        ]
        if close and min(close)[0] <= MATCH_SECONDS:
            number = min(close)[1]
            used.add(number)
            item["answer"], item["unverified"] = pairs[number][2], known is None


def with_answers(chat: dict, staff: User) -> dict:
    """The chat from session() with the answers in it, read as this staff member. `answers_problem` says why they are missing, or None."""
    problem, messages = None, []
    try:
        messages = staff_reads.messages(chat["id"], staff)
    except staff_reads.StaffReadError as exc:
        problem = str(exc)
    else:
        if not messages:
            problem = "This chat has no saved messages, so there are no answers to show. Its owner may have deleted it."
    rows = runs.read("SELECT id, answer_hash FROM query_audit WHERE conversation_id = ?", (chat["id"],))
    match_answers(chat["items"], messages, {row["id"]: row["answer_hash"] for row in rows})
    return {**chat, "answers_problem": problem}
