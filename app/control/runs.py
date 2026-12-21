"""What the staff portal shows about the questions people asked: the Overview numbers, the list of executions, and one execution in full.

It only READS the local audit file (data/audit.db). That file is complete the moment a record is written and needs no network. Supabase
holds a copy for safekeeping and for SQL of your own (supabase/audit_schema.sql); this module does not read that copy, so reading it
instead would be a change in this one file. Reports use a connection that cannot write, so looking can never change the log, and a log
that is not there yet gives an empty report (no file is made just to look).

A row from before the control plane has only the question, the path and the source. Whatever needs more is None or empty ("not
recorded") instead of a guess.

sessions.py (chats) and failures.py (what went wrong) read the same log with the helpers that have no underscore here: read, list_item,
period_of, like_text and read_json.
"""
import json
import math
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from typing import NamedTuple

from app import audit
from app.config import get_settings

STATUSES = ("ok", "busy", "error")  # a row from before the status column was answered, so an empty status means ok
SOURCES = ("private_kb", "web_search", "fallback", "direct")  # where an answer came from. A run that gave no answer says "none"
MAX_SCAN = 50_000  # the most rows the overview reads. A longer period is cut at its newest rows, and the report says so
RECENT = 8  # how many executions the overview lists
CUT = 300  # characters of a question in a list. The detail shows all of it
LIST_COLUMNS = "id, created_at, question, source_used, status, latency_ms, tokens_json, user_id, web_requested"


def read(sql: str, params=()) -> list:
    """The rows of one query, on a connection that cannot write. A log that is not there yet has no rows (and no file is made). The
    Knowledge Base, Sessions and Failures reports (kb.py, sessions.py, failures.py) read through this too."""
    if not get_settings().audit_db.exists():
        return []
    with closing(audit.connect()) as con:
        con.execute("PRAGMA query_only = ON")  # after connect(), which may have to upgrade an older file first
        return con.execute(sql, params).fetchall()


def read_json(text, kind):
    """Stored JSON of the kind expected (dict or list). Missing, damaged or of another shape all mean "not recorded": None."""
    try:
        value = json.loads(text) if text else None
    except ValueError:
        return None
    return value if isinstance(value, kind) else None


def _tokens(text) -> dict[str, int]:
    """{model: tokens used}. Anything in it that is not a plain count is left out."""
    data = read_json(text, dict) or {}
    return {str(model): int(n) for model, n in data.items() if isinstance(n, (int, float)) and not isinstance(n, bool) and math.isfinite(n) and n >= 0}


def _status(raw) -> str:
    raw = raw or "ok"
    return raw if raw in STATUSES else "error"  # a status this code does not know is not an answer


def list_item(row, cut: int | None = CUT) -> dict:
    """One execution as a list shows it."""
    question, tokens = row["question"], _tokens(row["tokens_json"])
    return {
        "id": row["id"],
        "created_at": row["created_at"],
        "question": question if cut is None or len(question) <= cut else question[:cut] + "…",
        "source_used": row["source_used"],
        "status": _status(row["status"]),
        "latency_ms": row["latency_ms"],
        "tokens": sum(tokens.values()) if tokens else None,
        "user_id": row["user_id"],
        "web": bool(row["web_requested"]),
    }


class Period(NamedTuple):
    first: date  # the first day of the period, in the viewer's time zone
    today: date
    began: str  # the moment the first day began, as an audit time stamp (UTC)
    shift: timedelta  # the viewer's zone as an offset from UTC


def period_of(days: int, tz_minutes: int, now: datetime | None) -> Period:
    """The last `days` calendar days ending today, in the viewer's time zone (tz_minutes east of UTC). A day is the viewer's own day, so a
    question asked at 23:30 in New York counts for that evening and not for tomorrow."""
    now = now or datetime.now(timezone.utc)
    shift = timedelta(minutes=tz_minutes)
    today = (now + shift).date()
    first = today - timedelta(days=days - 1)
    return Period(first, today, (datetime.combine(first, time.min, tzinfo=timezone.utc) - shift).isoformat(), shift)


def _local_day(created_at: str, shift: timedelta) -> date | None:
    try:
        return (datetime.fromisoformat(created_at) + shift).date()
    except ValueError:  # our own writer cannot make this, so a damaged row is skipped rather than guessed at
        return None


def log_facts() -> dict:
    """What the local audit log holds and how the copy to Supabase is doing. The System Health page shows it."""
    counts = read("SELECT (SELECT COUNT(*) FROM query_audit), (SELECT COUNT(*) FROM ingest_log)")
    questions, uploads = counts[0] if counts else (0, 0)
    return {"questions": questions, "uploads": uploads, "copy": audit.sync_status()}


def overview(days: int = 30, tz_minutes: int = 0, now: datetime | None = None) -> dict:
    """The numbers for the Overview page: how many questions, how they ended, where the answers came from, a count for each day and the
    latest runs. Where an answer came from counts answered runs only: a run that failed has no answer, so it has no source."""
    period = period_of(days, tz_minutes, now)
    rows = read("SELECT created_at, source_used, status FROM query_audit WHERE created_at >= ? ORDER BY id DESC LIMIT ?", (period.began, MAX_SCAN + 1))
    per_day = {period.first + timedelta(days=i): {"ok": 0, "failed": 0} for i in range(days)}
    outcomes, sources = Counter(), Counter()
    for row in rows[:MAX_SCAN]:
        bucket = per_day.get(_local_day(row["created_at"], period.shift))  # a time stamp from the future has no day in this period
        if bucket is None:
            continue
        status = _status(row["status"])
        outcomes[status] += 1
        bucket["ok" if status == "ok" else "failed"] += 1
        if status == "ok":
            sources[row["source_used"]] += 1
    questions = sum(outcomes.values())
    return {
        "range": {"days": days, "from": period.first.isoformat(), "to": period.today.isoformat(), "truncated": len(rows) > MAX_SCAN},
        "totals": {
            "questions": questions,
            "ok": outcomes["ok"],
            "busy": outcomes["busy"],
            "error": outcomes["error"],
            "today": per_day[period.today]["ok"] + per_day[period.today]["failed"],
            "success_rate": outcomes["ok"] / questions if questions else None,
        },
        "sources": {**dict.fromkeys(SOURCES, 0), **sources},
        "days": [{"date": day.isoformat(), **counts} for day, counts in per_day.items()],
        "recent": [list_item(r) for r in read(f"SELECT {LIST_COLUMNS} FROM query_audit ORDER BY id DESC LIMIT ?", (RECENT,))],
    }


def like_text(text: str) -> str:
    """Text for a LIKE pattern with its wildcards switched off, so a person searching for 50% finds 50% and not everything."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def executions(
    days: int = 30,
    tz_minutes: int = 0,
    status: str | None = None,
    source: str | None = None,
    user: str = "",
    text: str = "",
    limit: int = 25,
    before: int | None = None,
    now: datetime | None = None,
) -> dict:
    """One page of executions, newest first, that match every filter given. `user` is the start of a user id and `text` is part of the
    question. `before` is the id of the last execution already shown: the page starts just under it. `next` is the `before` for the page
    after this one, or None at the end. `total` counts every match, not only this page."""
    where, args = ["created_at >= ?"], [period_of(days, tz_minutes, now).began]
    if status == "ok":
        where.append("(status IS NULL OR status = 'ok')")  # a row from before the status column was answered
    elif status:
        where.append("status = ?")
        args.append(status)
    if source:
        where.append("source_used = ?")
        args.append(source)
    if user:
        where.append("user_id LIKE ? ESCAPE '\\'")
        args.append(like_text(user) + "%")
    if text:
        where.append("question LIKE ? ESCAPE '\\'")
        args.append(f"%{like_text(text)}%")
    clause = " AND ".join(where)
    counted = read(f"SELECT COUNT(*) FROM query_audit WHERE {clause}", args)
    page_args = [*args, *([before] if before else []), limit + 1]
    rows = read(f"SELECT {LIST_COLUMNS} FROM query_audit WHERE {clause}{' AND id < ?' if before else ''} ORDER BY id DESC LIMIT ?", page_args)
    items = [list_item(r) for r in rows[:limit]]
    return {"items": items, "total": counted[0][0] if counted else 0, "next": items[-1]["id"] if len(rows) > limit else None}


def _part(detail: dict, name: str, kind: type):
    value = detail.get(name)
    return value if isinstance(value, kind) else kind()


def execution(run_id: int) -> dict | None:
    """One execution in full, or None when there is no such one. `recorded` says whether it was kept in detail: a row from before the
    control plane has only the question, the path and the source."""
    rows = read(f"SELECT {LIST_COLUMNS}, conversation_id, trace_json, detail_json, error FROM query_audit WHERE id = ?", (run_id,))
    if not rows:
        return None
    row = rows[0]
    detail = read_json(row["detail_json"], dict) or {}
    return {
        **list_item(row, cut=None),
        "conversation_id": row["conversation_id"],
        "error": row["error"],
        "tokens_by_model": _tokens(row["tokens_json"]),
        "trace": read_json(row["trace_json"], list) or [],
        "steps": _part(detail, "steps", list),
        "decision": _part(detail, "decision", dict),
        "evidence": _part(detail, "evidence", list),
        "citations": _part(detail, "citations", list),
        "recorded": bool(detail) or row["latency_ms"] is not None,
    }
