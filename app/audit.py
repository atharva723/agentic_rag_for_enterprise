"""The audit trail: every question the agent was asked and how it went (answered, busy or failed), and every document upload.

A record is saved to a small SQLite file first (data/audit.db). That is quick and cannot be refused. A background worker then copies it to
Supabase (the locked tables of supabase/audit_schema.sql), where it can be read with SQL. The staff portal (app/control/) reads the local
file instead, which is always complete. If Supabase is down, slow or paused, records wait in the local file and are copied when it answers
again, so nothing is lost and no question is ever slowed down.

A question's record holds: the question as typed, who asked and in which chat, the decision path, the result, how long it took, the tokens
each model used, the router's decision, the time of each step, the evidence behind the answer (where from, how close, the first words) and the
sources cited. It does not hold the answer, which stays in the person's own chat: only a fingerprint of it (local file only), so that staff can
tell the saved answer from a message the person wrote there themselves. A row written before the control plane has the question,
the path and the source (and who asked, once accounts existed). A file made by an older version is upgraded in place, so it keeps its rows.

Rows older than AUDIT_RETENTION_DAYS (90 by default) are deleted, here and in Supabase: when the server starts, and each time a question is
saved. The log holds every question as typed, so it should not be kept for ever. Deleting a chat does not delete its audit rows. Deleting an
account does: erase_person() removes all of them.
Wherever a person is waiting, writing is best effort: a problem with the log is a warning, and never costs them their answer.
"""
import hashlib
import json
import logging
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone

from app import studio
from app.config import get_settings
from app.supabase import audit_store
from app.supabase.conversations import MAX_CONTENT

log = logging.getLogger(__name__)

SCHEMA = """CREATE TABLE IF NOT EXISTS query_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    question TEXT NOT NULL,
    source_used TEXT NOT NULL,
    trace_json TEXT NOT NULL,
    user_id TEXT,
    conversation_id TEXT
)"""
INGEST_SCHEMA = """CREATE TABLE IF NOT EXISTS ingest_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT NOT NULL,
    created_at TEXT NOT NULL,
    file_name TEXT NOT NULL,
    size_bytes INTEGER,
    status TEXT NOT NULL,
    chunks INTEGER,
    error TEXT,
    duration_ms INTEGER,
    shipped_at TEXT,
    ship_error TEXT
)"""
REVIEW_SCHEMA = """CREATE TABLE IF NOT EXISTS reviews (
    run_id INTEGER PRIMARY KEY,
    reviewed_at TEXT NOT NULL
)"""  # which questions staff have marked as reviewed (query_audit ids are never reused)
ADDED_LATER = {  # not in the first versions of the file: added in place when a file is opened
    "user_id": "TEXT",  # accounts: who asked
    "conversation_id": "TEXT",  # accounts: in which chat
    "uid": "TEXT",  # a unique id, so copying a record to Supabase twice never doubles it
    "status": "TEXT",  # ok, busy (the AI service said no) or error. Empty on older rows: they were all answered
    "latency_ms": "INTEGER",
    "tokens_json": "TEXT",  # {"model": tokens used}
    "detail_json": "TEXT",  # the steps with their times, the router's decision, the evidence, the sources
    "error": "TEXT",
    "web_requested": "INTEGER",  # the person had the Web search button on
    "shipped_at": "TEXT",  # when Supabase took the record. Empty = still waiting
    "ship_error": "TEXT",  # Supabase refused this one record, so it stays here until the server starts again
    "answer_hash": "TEXT",  # a fingerprint of the answer (never the answer itself), so staff only see what the assistant really said
}
DECISION_KEYS = ("route", "query", "also", "public", "also_public", "standalone", "grade", "retries")  # the router's and grader's choices, read from the final state

MAX_PREVIEW = 200  # characters kept from each evidence chunk
MAX_EVIDENCE = 8  # chunks kept
MAX_DETAIL = 30_000  # characters of detail_json. A run that needs more keeps only its steps and decision
MAX_ERROR = 300
BATCH = 100  # records per request to Supabase
SYNC_EVERY = 60  # seconds between tries when nothing wakes the worker sooner
PRUNE_EVERY = 86_400  # seconds between clean-ups of the Supabase tables
BACKGROUND = True  # the tests switch this off, and call ship_pending() themselves

_erased: set[str] = set()  # accounts being deleted, so nothing new is logged about them


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _cutoff(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()  # every created_at is written the same way, so text order is time order


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)  # default=str: an odd value must not cost the whole record


def _short(text) -> str | None:
    return " ".join(str(text).split())[:MAX_ERROR] if text else None


def connect() -> sqlite3.Connection:
    """The audit file, made ready: created if it is not there, and an older file upgraded in place. The caller closes it (use closing()).
    The control plane's reports (app/control/runs.py) read through this too, on a connection that cannot write."""
    path = get_settings().audit_db
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute(SCHEMA)
    con.execute(INGEST_SCHEMA)
    con.execute(REVIEW_SCHEMA)
    have = {row["name"] for row in con.execute("PRAGMA table_info(query_audit)")}
    for name, kind in ADDED_LATER.items():
        if name not in have:
            try:
                with con:
                    con.execute(f"ALTER TABLE query_audit ADD COLUMN {name} {kind}")
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc):  # another request added it a moment ago
                    raise
    con.execute("CREATE INDEX IF NOT EXISTS query_audit_created ON query_audit (created_at)")  # the clean-up and the reports look rows up by time
    con.execute("CREATE INDEX IF NOT EXISTS ingest_log_created ON ingest_log (created_at)")
    return con


def _delete_expired(con: sqlite3.Connection) -> int:
    """Delete the rows older than AUDIT_RETENTION_DAYS (0 = keep everything), from both tables. Returns how many were deleted."""
    days = get_settings().audit_retention_days
    if days <= 0:
        return 0
    cutoff = _cutoff(days)
    deleted = sum(con.execute(f"DELETE FROM {table} WHERE created_at < ?", (cutoff,)).rowcount for table in audit_store.TABLES)
    if deleted:
        con.execute("DELETE FROM reviews WHERE run_id NOT IN (SELECT id FROM query_audit)")
    return deleted


def prune() -> int:
    """Delete the rows past the retention period. Returns how many. Does nothing, and makes no file, when there is no audit file yet."""
    if not get_settings().audit_db.exists():
        return 0
    with closing(connect()) as con, con:
        return _delete_expired(con)


def _dump_detail(detail: dict) -> str:
    text = _dump(detail)
    if len(text) > MAX_DETAIL:  # an unusually big run: keep the path and the decision, drop the bulky parts
        text = _dump({key: value for key, value in detail.items() if key in ("steps", "decision", "config_version")})
    return text


def fingerprint(answer: str) -> str:
    """Of the answer as the chat saves it (cut at MAX_CONTENT)."""
    return hashlib.sha256(answer[:MAX_CONTENT].encode("utf-8", "surrogatepass")).hexdigest()


def write_audit(
    question: str,
    source_used: str,
    trace: list[str],
    user_id: str | None = None,
    conversation_id: str | None = None,
    *,
    status: str = "ok",
    latency_ms: int | None = None,
    tokens: dict | None = None,
    detail: dict | None = None,
    error: str | None = None,
    web: bool = False,
    answer: str | None = None,
) -> None:
    """Save one record. Raises if the file cannot be written: a caller that has a person waiting uses Run, which never does."""
    if user_id in _erased:  # their account was deleted while this answer was being made
        return
    with closing(connect()) as con, con:
        con.execute(
            "INSERT INTO query_audit (created_at, question, source_used, trace_json, user_id, conversation_id, uid, status, latency_ms,"
            " tokens_json, detail_json, error, web_requested, answer_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                _now(), question, source_used, _dump(trace), user_id, conversation_id, str(uuid.uuid4()), status, latency_ms,
                _dump(tokens) if tokens else None, _dump_detail(detail) if detail else None, _short(error), int(bool(web)),
                fingerprint(answer) if answer else None,
            ),
        )  # fmt: skip
        _delete_expired(con)  # the table stays small, so this takes a moment even on every question


def set_reviewed(run_id: int, reviewed: bool) -> bool:
    """Mark a question as looked at by staff (or take the mark off). False when there is no such record. Kept in this file only: it is not
    copied to Supabase."""
    if not get_settings().audit_db.exists():
        return False
    with closing(connect()) as con, con:
        if not con.execute("SELECT 1 FROM query_audit WHERE id = ?", (run_id,)).fetchone():
            return False
        if reviewed:
            con.execute("INSERT OR IGNORE INTO reviews (run_id, reviewed_at) VALUES (?, ?)", (run_id, _now()))
        else:
            con.execute("DELETE FROM reviews WHERE run_id = ?", (run_id,))
    return True


# ---- one question, start to finish --------------------------------------------------------------------------------------------


def evidence(docs) -> list[dict]:
    """The evidence behind the answer (or checked, when nothing was confirmed), as short entries: where from, how close, and the first words."""
    out = []
    for doc in list(docs or [])[:MAX_EVIDENCE]:
        meta = getattr(doc, "metadata", None) or {}
        source = str(meta.get("source") or "")
        entry = {
            "source": source,
            "kind": "web" if source.startswith(("http://", "https://")) else "kb",
            "title": meta.get("title"),
            "section": meta.get("section"),
            "score": meta.get("score"),
            "date": meta.get("published_date"),
            "preview": " ".join(str(getattr(doc, "page_content", "")).split())[:MAX_PREVIEW],
        }
        out.append({key: value for key, value in entry.items() if value not in (None, "")})
    return out


def _describe(exc: BaseException) -> str | None:
    """A short reason for the log. For a busy AI service it is the provider's own words (which limit was hit), not the plain message
    the person saw. Only staff read it."""
    cause = exc.__cause__ or exc
    return _short(f"{type(cause).__name__}: {cause}" if str(cause) else type(cause).__name__)


class Run:
    """One question being answered. Make it before the agent starts, give the agent watch(on_step), then call finish() or fail() once.

    It notes the time of each step from the live step events (the same ones the page shows) and passes them on untouched, then writes
    the record. All of it is best effort: a problem here is a warning in the log, never an error for the person who is waiting.
    """

    def __init__(self, question: str, user_id: str | None = None, conversation_id: str | None = None, web: bool = False, clock=time.perf_counter):
        self.question, self.user_id, self.conversation_id, self.web, self.clock = question, user_id, conversation_id, web, clock
        self.began = clock()
        self.version = studio.current()["version"]  # which Agent Studio version answered it (0 = none published)
        self.steps: list[dict] = []
        self.running: dict[str, float] = {}  # steps that have started and not finished: name -> when

    def _ms(self, seconds: float) -> int:
        return round(seconds * 1000)

    def watch(self, on_step):
        """The same events, passed on to on_step, with the time of each step noted on the way."""

        def hear(event):
            self._note(event)
            return on_step(event)

        return hear

    def _note(self, event: dict) -> None:
        try:
            now, name = self.clock(), event["step"]
            if event.get("status") == "start":
                self.running[name] = now
            elif event.get("status") == "done":
                began = self.running.pop(name, now)
                self.steps.append({"step": name, "at": self._ms(began - self.began), "ms": self._ms(now - began), "lines": list(event.get("lines") or [])})
        except Exception as exc:  # the notes are a bonus: an odd event must not stop the answer
            log.warning("Audit: could not note a step: %s", exc)

    def _detail(self, result: dict) -> dict | None:
        detail = {}
        if self.steps:
            detail["steps"] = self.steps
        decision = {key: result[key] for key in DECISION_KEYS if result.get(key) not in (None, "")}  # False and 0 are real answers, so they stay
        if decision:
            detail["decision"] = decision
        if result.get("docs"):
            detail["evidence"] = evidence(result["docs"])
        if result.get("citations"):
            detail["citations"] = result["citations"]
        return detail or None

    def finish(self, result: dict, latency_ms: int) -> None:
        """The answer is ready."""
        self._write("ok", result["source_used"], result["trace"], latency_ms, result.get("tokens"), self._detail(result), None, result.get("answer"))

    def fail(self, status: str, exc: BaseException) -> None:
        """The run ended with no answer. status is "busy" (the AI service said no) or "error"."""
        now = self.clock()
        unfinished = [{"step": name, "at": self._ms(began - self.began), "ms": self._ms(now - began), "lines": [], "failed": True} for name, began in self.running.items()]
        steps = [*self.steps, *unfinished]
        path = [line for step in steps for line in step["lines"]]  # the path up to where it stopped
        self._write(status, "none", path, self._ms(now - self.began), None, {"steps": steps} if steps else None, _describe(exc))

    def _write(self, status, source_used, trace, latency_ms, tokens, detail, error, answer=None) -> None:
        try:
            if self.version:
                detail = {**(detail or {}), "config_version": self.version}
            write_audit(
                self.question, source_used, trace, self.user_id, self.conversation_id,
                status=status, latency_ms=latency_ms, tokens=tokens, detail=detail, error=error, web=self.web, answer=answer,
            )  # fmt: skip
        except Exception as exc:
            log.warning("Audit: a %s record could not be saved: %s", status, exc)
        else:
            wake_sync()


# ---- uploads ------------------------------------------------------------------------------------------------------------------


def write_ingest(file_name: str, status: str, *, size: int | None = None, chunks: int | None = None, error: str | None = None, duration_ms: int | None = None) -> None:
    """One document upload attempt, or a deletion. status is ok, rejected (refused before it was read: its type or size), failed (could not be
    read or stored) or deleted (staff removed the document from the knowledge base: chunks is how many were removed)."""
    with closing(connect()) as con, con:
        con.execute(
            "INSERT INTO ingest_log (uid, created_at, file_name, size_bytes, status, chunks, error, duration_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), _now(), file_name, size, status, chunks, _short(error), duration_ms),
        )
        _delete_expired(con)


def note_upload(file_name: str, status: str, **details) -> None:
    """write_ingest for a route: best effort, so a problem with the log never changes what the person who uploaded sees."""
    try:
        write_ingest(file_name, status, **details)
    except Exception as exc:
        log.warning("Audit: an upload record could not be saved: %s", exc)
    else:
        wake_sync()


# ---- copying to Supabase ------------------------------------------------------------------------------------------------------

_state = {"copied_at": None, "problem": None}  # what sync_status() reports
_ship_lock = threading.Lock()  # one copy at a time
_wake = threading.Event()  # set when a record is waiting
_closing = threading.Event()  # set when the server is stopping: the worker copies what is waiting one last time and ends
_worker_lock = threading.Lock()
_worker: threading.Thread | None = None


def _scrub(value):
    """Postgres refuses the NUL character in text, so a record that held one would be refused for good. Take it out."""
    return None if value is None else json.loads(json.dumps(value).replace("\\u0000", ""))


def _uuid(text) -> str | None:
    try:
        return str(uuid.UUID(text)) if text else None
    except ValueError:
        return None  # not an id: better an empty column than a refused record


def _remote_question(r: sqlite3.Row) -> dict:
    return {
        "id": r["uid"],
        "created_at": r["created_at"],
        "question": _scrub(r["question"]),
        "source_used": r["source_used"],
        "status": r["status"] or "ok",
        "trace": _scrub(json.loads(r["trace_json"])),
        "user_id": _uuid(r["user_id"]),
        "conversation_id": _uuid(r["conversation_id"]),
        "latency_ms": r["latency_ms"],
        "tokens": json.loads(r["tokens_json"]) if r["tokens_json"] else None,
        "detail": _scrub(json.loads(r["detail_json"])) if r["detail_json"] else None,
        "error": _scrub(r["error"]),
        "web_requested": bool(r["web_requested"]),
    }


def _remote_upload(r: sqlite3.Row) -> dict:
    return {
        "id": r["uid"],
        "created_at": r["created_at"],
        "file_name": _scrub(r["file_name"]),
        "size_bytes": r["size_bytes"],
        "status": r["status"],
        "chunks": r["chunks"],
        "error": _scrub(r["error"]),
        "duration_ms": r["duration_ms"],
    }


_REMOTE = {"query_audit": _remote_question, "ingest_log": _remote_upload}


def _mark(con: sqlite3.Connection, table: str, ids: list[int], column: str, value: str) -> None:
    with con:
        con.executemany(f"UPDATE {table} SET {column} = ? WHERE id = ?", [(value, i) for i in ids])


def _prepare(con: sqlite3.Connection, table: str, rows: list[sqlite3.Row]) -> list[tuple[sqlite3.Row, dict]]:
    """Each waiting row with the record to send. A damaged row is set aside, so it cannot hold up the others."""
    ready = []
    for row in rows:
        try:
            ready.append((row, _REMOTE[table](row)))
        except (ValueError, TypeError, KeyError) as exc:
            _mark(con, table, [row["id"]], "ship_error", f"unreadable record ({type(exc).__name__})")
    return ready


def _one_by_one(con: sqlite3.Connection, table: str, ready: list[tuple[sqlite3.Row, dict]]) -> int:
    """Supabase turned down a batch for something in the records. Send them singly, to find (and set aside) the one it does not like."""
    copied = 0
    for row, remote in ready:
        try:
            audit_store.insert(table, [remote])
        except audit_store.AuditStoreError as exc:
            if not exc.bad_rows:
                raise
            log.warning("Audit: Supabase refused one %s record (%s). It stays in the local file and is tried again when the server next starts.", table, exc)
            _mark(con, table, [row["id"]], "ship_error", str(exc)[:MAX_ERROR])
        else:
            _mark(con, table, [row["id"]], "shipped_at", _now())
            copied += 1
    return copied


def _ship_table(con: sqlite3.Connection, table: str) -> int:
    """Copy this table's waiting records, BATCH at a time. Raises AuditStoreError when Supabase cannot take anything right now."""
    if table == "query_audit":
        with con:
            for (row_id,) in con.execute("SELECT id FROM query_audit WHERE uid IS NULL").fetchall():  # rows from before records had ids
                con.execute("UPDATE query_audit SET uid = ? WHERE id = ?", (str(uuid.uuid4()), row_id))
    copied = 0
    while True:
        rows = con.execute(f"SELECT * FROM {table} WHERE shipped_at IS NULL AND ship_error IS NULL ORDER BY id LIMIT ?", (BATCH,)).fetchall()
        ready = _prepare(con, table, rows)
        if ready:
            try:
                audit_store.insert(table, [remote for _, remote in ready])
            except audit_store.AuditStoreError as exc:
                if not exc.bad_rows:
                    raise
                copied += _one_by_one(con, table, ready)
            else:
                _mark(con, table, [row["id"] for row, _ in ready], "shipped_at", _now())
                copied += len(ready)
        if len(rows) < BATCH:
            return copied


def _note_problem(exc: audit_store.AuditStoreError) -> None:
    """Say why copying is paused, in the log, once per reason (a retry every minute must not fill it)."""
    if exc.table_missing:
        text = "the audit tables are missing in Supabase. Run supabase/audit_schema.sql in the SQL editor. Records wait in the local file until then"
    elif exc.key_refused:
        text = "Supabase refused SUPABASE_SECRET_KEY. Check it in .env. Records wait in the local file until then"
    else:
        text = f"{exc}. Records wait in the local file and are copied when Supabase answers"
    if text != _state["problem"]:
        log.warning("Audit copy to Supabase is paused: %s", text)
    _state["problem"] = text


def ship_pending() -> int:
    """Copy the records that are waiting to Supabase. Returns how many were copied. Never raises: if Supabase cannot take them now, they
    stay in the local file and the next try picks them up."""
    if not audit_store.enabled() or not get_settings().audit_db.exists():
        return 0
    copied = 0
    with _ship_lock:
        try:
            with closing(connect()) as con:
                for table in audit_store.TABLES:
                    copied += _ship_table(con, table)
        except audit_store.AuditStoreError as exc:
            _note_problem(exc)
        except sqlite3.Error as exc:
            log.warning("Audit: the local file could not be read for copying: %s", exc)
        else:
            if _state["problem"]:
                log.info("Audit copy to Supabase works again")
            _state["problem"] = None
        if copied:
            _state["copied_at"] = _now()
            log.info("Audit: copied %d record(s) to Supabase", copied)
    return copied


def prune_remote() -> None:
    """Delete the records past the retention period from Supabase too. Never raises."""
    days = get_settings().audit_retention_days
    if days <= 0 or not audit_store.enabled():
        return
    try:
        for table in audit_store.TABLES:
            audit_store.delete_older_than(table, _cutoff(days))
    except audit_store.AuditStoreError as exc:
        _note_problem(exc)


def _sync_loop() -> None:
    next_prune = 0.0
    while True:
        _wake.wait(SYNC_EVERY)
        _wake.clear()  # a record saved after this point sets it again, and the next wait returns at once
        stopping = _closing.is_set()  # read before copying, so a stop that arrives meanwhile still gets one more round
        try:
            ship_pending()
            if not stopping and time.monotonic() >= next_prune:
                prune_remote()
                next_prune = time.monotonic() + PRUNE_EVERY
        except Exception:  # the worker must never die
            log.exception("Audit copy to Supabase failed")
        if stopping:
            return


def wake_sync() -> None:
    """A record is waiting: copy it soon, in the background, so the person who asked is never held up. Does nothing when copying is off."""
    global _worker
    if not BACKGROUND or not audit_store.enabled():
        return
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _closing.clear()
            _worker = threading.Thread(target=_sync_loop, name="audit-sync", daemon=True)  # a daemon: records are safe in the local file
            _worker.start()
    _wake.set()


def stop_sync(timeout: float = 5.0) -> None:
    """At shut-down: copy what is waiting, then stop the worker. After `timeout` seconds it gives up: what is left stays in the local file
    and is copied the next time the server starts."""
    with _worker_lock:
        worker = _worker
        if worker is None or not worker.is_alive():
            return
        _closing.set()
        _wake.set()
    worker.join(timeout)
    if worker.is_alive():
        log.warning("Audit: the server stopped while records were still being copied. They stay in the local file and are copied next time")


def _retry_refused() -> None:
    """Give the records Supabase refused another try: the table may have been fixed since (the SQL run again)."""
    if not get_settings().audit_db.exists():
        return
    try:
        with closing(connect()) as con, con:
            for table in audit_store.TABLES:
                con.execute(f"UPDATE {table} SET ship_error = NULL WHERE ship_error IS NOT NULL")
    except sqlite3.Error as exc:
        log.warning("Audit: refused records could not be queued again: %s", exc)


def start_sync() -> None:
    """At start-up: say whether records are copied, and copy whatever an earlier run left waiting. The copying itself is in the background."""
    if audit_store.enabled():
        _retry_refused()
        log.info("Audit records are copied to Supabase in the background")
    else:
        log.info("Audit records stay in %s (the copy to Supabase is off: it needs AUDIT_SYNC, accounts and SUPABASE_SECRET_KEY)", get_settings().audit_db)
    wake_sync()


def sync_status() -> dict:
    """Is copying on, and how far behind is it? `waiting` records are not in Supabase yet. `refused` ones were turned down by it (see the log)."""
    waiting = refused = 0
    if get_settings().audit_db.exists():
        with closing(connect()) as con:
            for table in audit_store.TABLES:
                waiting += con.execute(f"SELECT COUNT(*) FROM {table} WHERE shipped_at IS NULL AND ship_error IS NULL").fetchone()[0]
                refused += con.execute(f"SELECT COUNT(*) FROM {table} WHERE ship_error IS NOT NULL").fetchone()[0]
    return {"enabled": audit_store.enabled(), "waiting": waiting, "refused": refused, "last_copied_at": _state["copied_at"], "problem": _state["problem"]}


# ---- one person's records -------------------------------------------------------------------------------------------------------


def records_of(user_id: str) -> list[dict]:
    """This person's logged questions, oldest first, for the copy of their data they can download."""
    if not get_settings().audit_db.exists():
        return []
    with closing(connect()) as con:
        rows = con.execute(
            "SELECT created_at, conversation_id, question, source_used, status FROM query_audit WHERE user_id = ? ORDER BY id", (user_id,)
        ).fetchall()
    return [dict(row) for row in rows]


def erase_person(user_id: str) -> None:
    """Delete everything logged about one person, in Supabase and here. Raises if either cannot be done, so the account is kept for another try."""
    _erased.add(user_id)
    try:
        with _ship_lock:  # so a copy in progress cannot put a record back
            audit_store.delete_person(user_id)
            if get_settings().audit_db.exists():
                with closing(connect()) as con:
                    con.execute("PRAGMA secure_delete = ON")  # overwrite the deleted text in the file, not only unlink it
                    with con:
                        con.execute("DELETE FROM query_audit WHERE user_id = ?", (user_id,))
                        con.execute("DELETE FROM reviews WHERE run_id NOT IN (SELECT id FROM query_audit)")
    except Exception:
        _erased.discard(user_id)
        raise
