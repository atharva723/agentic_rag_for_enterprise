"""The copy of the audit records to Supabase: the store (app/supabase/audit_store.py), the copying (audit.ship_pending) and its background
worker. Everything runs against a fake Supabase that holds the two locked tables, so nothing leaves the machine. The real tables are
checked by `python -m app.supabase.check --full`."""
import json
import logging
import re
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import audit
from app.config import ROOT, get_settings
from app.supabase import audit_store

SECRET = "sb_secret_test"
USER = "11111111-1111-4111-8111-111111111111"
CHAT = "22222222-2222-4222-8222-222222222222"


class AuditTables:
    """The two locked tables in Supabase, in memory. It answers only to the secret key, skips a record whose id it already has (when asked
    to), and refuses what Postgres would refuse: a batch with a bad row is refused as a whole, an id that is not a uuid, a NUL character."""

    def __init__(self):
        self.tables = {"query_audit": {}, "ingest_log": {}}
        self.calls: list[httpx.Request] = []
        self.posts: list[tuple[str, int]] = []  # (table, how many records) for each insert
        self.down: int | None = None  # answer everything with this HTTP status
        self.refuse: str | None = None  # a question this fake refuses with 400, as Postgres refuses a value it does not accept
        self.upload_statuses = {"ok", "rejected", "failed", "deleted"}  # what ingest_log's check allows. A table made by an older version lacks "deleted"

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["apikey"] == SECRET, "the audit tables must only ever be called with the secret key"
        assert "authorization" not in request.headers  # the sb_ keys are not tokens
        self.calls.append(request)
        if self.down:
            return httpx.Response(self.down, json={"message": "down"})
        table = request.url.path.removeprefix("/rest/v1/")
        if table not in self.tables:
            return httpx.Response(404, json={"code": "PGRST205", "message": f"Could not find the table 'public.{table}' in the schema cache"})
        rows = self.tables[table]
        if request.method == "POST":
            body = json.loads(request.content)
            self.posts.append((table, len(body)))
            skip_duplicates = "ignore-duplicates" in request.headers.get("prefer", "")
            for row in body:
                try:
                    uuid.UUID(row["id"])
                except (KeyError, ValueError):
                    return httpx.Response(400, json={"code": "22P02", "message": "invalid input syntax for type uuid"})
                if "\\u0000" in json.dumps(row):
                    return httpx.Response(400, json={"code": "22P05", "message": "unsupported Unicode escape sequence"})
                if self.refuse is not None and row.get("question") == self.refuse:
                    return httpx.Response(400, json={"code": "22P02", "message": "invalid input syntax"})
                if table == "ingest_log" and row.get("status") not in self.upload_statuses:
                    return httpx.Response(400, json={"code": "23514", "message": 'new row for relation "ingest_log" violates check constraint'})
                if row["id"] in rows and not skip_duplicates:
                    return httpx.Response(409, json={"code": "23505", "message": "duplicate key value"})
            for row in body:
                rows.setdefault(row["id"], row)
            return httpx.Response(201)
        if request.method == "DELETE":
            cutoff = request.url.params["created_at"].removeprefix("lt.")
            for record_id in [i for i, row in rows.items() if row["created_at"] < cutoff]:
                del rows[record_id]
            return httpx.Response(204)
        if request.method == "GET":
            return httpx.Response(200, json=list(rows.values())[: int(request.url.params.get("limit", 100))])
        return httpx.Response(405)


@pytest.fixture
def remote(supabase, monkeypatch, tmp_path):
    """Copying switched on, against a fake Supabase that holds the two locked tables."""
    tables = AuditTables()
    supabase.router = tables.handle
    settings = get_settings()
    monkeypatch.setattr(settings, "supabase_secret_key", SECRET)
    monkeypatch.setattr(settings, "audit_sync", True)
    monkeypatch.setattr(settings, "audit_db", tmp_path / "audit.db")
    monkeypatch.setattr(settings, "audit_retention_days", 90)
    monkeypatch.setattr(audit, "_state", {"copied_at": None, "problem": None})  # a clean slate for what sync_status() reports
    return tables


def write(question, **extra):
    audit.write_audit(question, "private_kb", ["Router → KB"], USER, CHAT, **extra)


def local_rows(table="query_audit"):
    with closing(sqlite3.connect(get_settings().audit_db)) as con:
        con.row_factory = sqlite3.Row
        return [dict(row) for row in con.execute(f"SELECT * FROM {table} ORDER BY id")]


def questions_in(remote):
    return sorted(row["question"] for row in remote.tables["query_audit"].values())


# ---- when copying is on ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [{"audit_sync": False}, {"supabase_secret_key": ""}, {"supabase_secret_key": "sb_publishable_not_a_secret"}, {"supabase_url": ""}],
    ids=["switched off", "no secret key", "a publishable key in the secret slot", "accounts not set up"],
)
def test_copying_is_on_only_with_the_switch_accounts_and_a_secret_key(remote, monkeypatch, change):
    assert audit_store.enabled()
    for name, value in change.items():
        monkeypatch.setattr(get_settings(), name, value)
    write("a question")
    assert not audit_store.enabled() and audit.ship_pending() == 0 and remote.calls == []


def test_nothing_is_sent_when_there_is_no_audit_file_yet(remote):
    assert audit.ship_pending() == 0 and remote.calls == [] and not get_settings().audit_db.exists()


def test_only_the_two_audit_tables_can_be_called_and_never_with_the_publishable_key(remote, monkeypatch):
    with pytest.raises(ValueError):
        audit_store.insert("messages", [])  # the chat tables are not ours to touch with the secret key
    monkeypatch.setattr(get_settings(), "supabase_secret_key", "")
    with pytest.raises(audit_store.AuditStoreError, match="SUPABASE_SECRET_KEY"):
        audit_store.insert("query_audit", [{"id": "x"}])  # request() would quietly fall back to the publishable key, which the tables refuse
    assert remote.calls == []


def test_probe_says_why_a_table_cannot_be_used(remote):
    assert audit_store.probe("query_audit") == ""
    remote.tables.clear()
    assert "supabase/audit_schema.sql" in audit_store.probe("query_audit")
    remote.down = 401
    assert "401" in audit_store.probe("ingest_log")


# ---- copying ----------------------------------------------------------------------------------------------------------------


def test_waiting_records_are_copied_marked_and_never_copied_again(remote):
    write("one")
    write("two", status="busy", error="Busy: tokens per day")
    audit.write_ingest("vpn.md", "ok", size=120, chunks=3, duration_ms=900)
    before = audit.sync_status()
    assert (before["enabled"], before["waiting"], before["refused"], before["last_copied_at"]) == (True, 3, 0, None)
    assert audit.ship_pending() == 3
    after = audit.sync_status()
    assert (after["waiting"], after["problem"]) == (0, None) and after["last_copied_at"]
    assert questions_in(remote) == ["one", "two"] and [r["file_name"] for r in remote.tables["ingest_log"].values()] == ["vpn.md"]
    sent = len(remote.calls)
    assert audit.ship_pending() == 0 and len(remote.calls) == sent  # nothing left, so nothing is sent


def test_a_record_arrives_whole_and_with_the_id_it_has_locally(remote):
    steps = [{"step": "route_question", "at": 0, "ms": 300, "lines": ["Router → KB"]}]
    write("How do I reset my password?", latency_ms=1234, tokens={"fast": 400}, detail={"steps": steps}, web=True)
    audit.ship_pending()
    (sent,) = remote.tables["query_audit"].values()
    (mine,) = local_rows()
    assert uuid.UUID(sent["id"]) and sent["id"] == mine["uid"]
    assert sent == {
        "id": mine["uid"], "created_at": mine["created_at"], "question": "How do I reset my password?", "source_used": "private_kb",
        "status": "ok", "trace": ["Router → KB"], "user_id": USER, "conversation_id": CHAT, "latency_ms": 1234, "tokens": {"fast": 400},
        "detail": {"steps": steps}, "error": None, "web_requested": True,
    }  # fmt: skip


def test_a_record_sent_twice_is_not_doubled(remote):
    write("once")
    audit.ship_pending()
    with closing(sqlite3.connect(get_settings().audit_db)) as con, con:
        con.execute("UPDATE query_audit SET shipped_at = NULL")  # the reply was lost, so the record still looks unsent
    assert audit.ship_pending() == 1
    assert questions_in(remote) == ["once"]  # Supabase kept one
    assert all("ignore-duplicates" in call.headers["prefer"] for call in remote.calls if call.method == "POST")


def test_records_wait_while_supabase_is_down_and_are_copied_when_it_is_back(remote, caplog):
    caplog.set_level(logging.INFO, logger="app.audit")
    write("one")
    remote.down = 503
    for _ in range(3):
        assert audit.ship_pending() == 0  # never raises, whatever Supabase does
    status = audit.sync_status()
    assert status["waiting"] == 1 and "Records wait in the local file" in status["problem"]
    assert sum("copy to Supabase is paused" in record.getMessage() for record in caplog.records) == 1  # said once, not at every try
    remote.down = None
    assert audit.ship_pending() == 1
    assert audit.sync_status()["problem"] is None and "works again" in caplog.text


def test_missing_tables_say_how_to_fix_it_and_keep_the_records(remote):
    write("one")
    remote.tables.clear()  # supabase/audit_schema.sql has not been run yet
    assert audit.ship_pending() == 0
    status = audit.sync_status()
    assert "supabase/audit_schema.sql" in status["problem"] and status["waiting"] == 1
    remote.tables.update({"query_audit": {}, "ingest_log": {}})  # now it has
    assert audit.ship_pending() == 1


def test_a_refused_secret_key_is_reported_and_never_shown(remote, caplog):
    write("one")
    remote.down = 401
    audit.ship_pending()
    assert "SUPABASE_SECRET_KEY" in audit.sync_status()["problem"]
    assert SECRET not in json.dumps(audit.sync_status()) and SECRET not in caplog.text


def test_one_record_supabase_does_not_like_cannot_hold_up_the_others(remote):
    for question in ("good one", "bad one", "good two"):
        write(question)
    remote.refuse = "bad one"
    assert audit.ship_pending() == 2
    assert questions_in(remote) == ["good one", "good two"]
    status = audit.sync_status()
    assert (status["waiting"], status["refused"]) == (0, 1)
    (bad,) = [row for row in local_rows() if row["ship_error"]]
    assert bad["question"] == "bad one" and "22P02" in bad["ship_error"]
    sent = len(remote.calls)
    assert audit.ship_pending() == 0 and len(remote.calls) == sent  # it is not sent again
    remote.refuse = None  # the table is fixed, and the server starts again
    audit.start_sync()
    assert audit.ship_pending() == 1 and audit.sync_status()["refused"] == 0 and "bad one" in questions_in(remote)


def test_a_deleted_document_is_copied_like_an_upload(remote):
    audit.write_ingest("old-policy.md", "deleted", chunks=4, duration_ms=300)
    assert audit.ship_pending() == 1
    (sent,) = remote.tables["ingest_log"].values()
    assert (sent["file_name"], sent["status"], sent["chunks"]) == ("old-policy.md", "deleted", 4)


def test_a_deletion_that_an_older_audit_table_does_not_know_is_set_aside_and_the_rest_still_goes(remote):
    """A table made before staff could delete documents allows only ok, rejected and failed. The fix is to run supabase/audit_schema.sql again."""
    remote.upload_statuses -= {"deleted"}
    audit.write_ingest("a.md", "ok", chunks=2)
    audit.write_ingest("old.md", "deleted", chunks=4)
    audit.write_ingest("b.md", "failed", error="boom")
    assert audit.ship_pending() == 2
    assert sorted(row["file_name"] for row in remote.tables["ingest_log"].values()) == ["a.md", "b.md"]
    assert audit.sync_status()["refused"] == 1


def test_the_audit_sql_allows_every_upload_status_in_the_new_table_and_in_the_fix_for_an_older_one():
    """supabase/audit_schema.sql is run by hand in the Supabase SQL editor and the fake above is not Postgres, so read the file itself: the
    table and the step that fixes a table made by an older version must both allow what the app writes, and the fake must agree with them."""
    sql = (ROOT / "supabase" / "audit_schema.sql").read_text(encoding="utf-8")
    lists = [set(re.findall(r"'(\w+)'", found)) for found in re.findall(r"status\s+in\s*\(([^)]*)\)", sql)]
    uploads = [names for names in lists if "rejected" in names]  # query_audit has a status check of its own: ok, busy, error
    assert len(uploads) == 2  # the table's own check, and the one added for an older table
    assert all(names == {"ok", "rejected", "failed", "deleted"} == AuditTables().upload_statuses for names in uploads)


def test_a_nul_character_is_taken_out_instead_of_being_refused_for_good(remote):
    write("bad\x00question", detail={"steps": [{"lines": ["x\x00y"]}]})  # Postgres refuses NUL in text
    assert audit.ship_pending() == 1 and audit.sync_status()["refused"] == 0
    (sent,) = remote.tables["query_audit"].values()
    assert sent["question"] == "badquestion" and sent["detail"] == {"steps": [{"lines": ["xy"]}]}


def test_an_id_that_is_not_a_uuid_is_sent_as_empty_instead_of_being_refused(remote):
    audit.write_audit("odd", "direct", [], user_id="not-a-uuid", conversation_id=CHAT)
    assert audit.ship_pending() == 1
    (sent,) = remote.tables["query_audit"].values()
    assert sent["user_id"] is None and sent["conversation_id"] == CHAT


def test_rows_from_before_the_control_plane_get_an_id_and_are_copied_as_answered(remote):
    with closing(sqlite3.connect(get_settings().audit_db)) as con, con:
        con.execute("CREATE TABLE query_audit (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, question TEXT NOT NULL, source_used TEXT NOT NULL, trace_json TEXT NOT NULL)")
        for question in ("old one", "old two"):
            con.execute("INSERT INTO query_audit (created_at, question, source_used, trace_json) VALUES (?, ?, 'direct', '[]')", (datetime.now(timezone.utc).isoformat(), question))
    assert audit.ship_pending() == 2
    sent = sorted(remote.tables["query_audit"].values(), key=lambda row: row["question"])
    assert [row["question"] for row in sent] == ["old one", "old two"]
    assert all(uuid.UUID(row["id"]) and row["status"] == "ok" and row["user_id"] is None and row["latency_ms"] is None for row in sent)
    assert {row["uid"] for row in local_rows()} == {row["id"] for row in sent}  # the ids made for them are kept, so a retry cannot double them


def test_a_big_backlog_goes_in_batches(remote, monkeypatch):
    monkeypatch.setattr(audit, "BATCH", 3)
    for n in range(7):
        write(f"question {n}")
    assert audit.ship_pending() == 7
    assert remote.posts == [("query_audit", 3), ("query_audit", 3), ("query_audit", 1)]


def test_a_damaged_local_record_is_set_aside_and_the_rest_still_goes(remote):
    write("fine")
    write("damaged")
    with closing(sqlite3.connect(get_settings().audit_db)) as con, con:
        con.execute("UPDATE query_audit SET trace_json = '{not json' WHERE question = 'damaged'")
    assert audit.ship_pending() == 1
    status = audit.sync_status()
    assert (status["waiting"], status["refused"]) == (0, 1)
    assert [row["ship_error"] for row in local_rows() if row["ship_error"]] == ["unreadable record (JSONDecodeError)"]


# ---- the retention period, in Supabase too ----------------------------------------------------------------------------------


def seed_old_and_new(remote):
    old, new = ((datetime.now(timezone.utc) - timedelta(days=days)).isoformat() for days in (100, 1))
    for table, key in (("query_audit", "question"), ("ingest_log", "file_name")):
        remote.tables[table].update({"old": {"id": "old", "created_at": old, key: "x"}, "new": {"id": "new", "created_at": new, key: "y"}})


def test_records_past_the_retention_period_are_deleted_in_supabase_too(remote):
    seed_old_and_new(remote)
    audit.prune_remote()
    assert list(remote.tables["query_audit"]) == ["new"] and list(remote.tables["ingest_log"]) == ["new"]


def test_a_retention_of_zero_keeps_everything_in_supabase_too(remote, monkeypatch):
    monkeypatch.setattr(get_settings(), "audit_retention_days", 0)
    seed_old_and_new(remote)
    audit.prune_remote()
    assert len(remote.tables["query_audit"]) == 2 and remote.calls == []


def test_a_problem_deleting_in_supabase_is_only_noted(remote):
    remote.down = 503
    audit.prune_remote()  # must not raise
    assert audit.sync_status()["problem"]


# ---- the background worker -------------------------------------------------------------------------------------------------


def test_a_saved_question_is_copied_in_the_background_and_a_clean_stop_copies_the_rest(remote, monkeypatch):
    monkeypatch.setattr(audit, "BACKGROUND", True)
    answered = {"source_used": "direct", "trace": []}
    try:
        audit.Run("asked in the background").finish(answered, 5)
        deadline = time.monotonic() + 5
        while not remote.tables["query_audit"] and time.monotonic() < deadline:
            time.sleep(0.02)
        assert questions_in(remote) == ["asked in the background"]
        assert audit._worker.daemon  # a daemon: a stopping process is never held up by it, and the records are safe in the local file
        remote.down = 503
        audit.Run("saved while Supabase is down").finish(answered, 5)
        time.sleep(0.2)
        remote.down = None
        audit.stop_sync()  # a clean stop: whatever is waiting is copied first
        assert questions_in(remote) == ["asked in the background", "saved while Supabase is down"]
        assert not audit._worker.is_alive()
    finally:
        audit.stop_sync()


def test_stopping_with_no_worker_does_nothing(remote):
    audit.stop_sync()
    assert remote.calls == []


# ---- the secret key ---------------------------------------------------------------------------------------------------------


def test_the_secret_key_is_read_by_three_files_only_and_never_by_a_page():
    """It skips the database's privacy rules. config.py declares it, audit_store.py uses it for the locked audit tables, staff_reads.py reads
    answers and emails for the Staff Portal, and check.py makes the test users. Anything else reading it would be a new way for it to leak, so
    this fails until that is a deliberate decision."""
    users = {path.relative_to(ROOT).as_posix() for path in (ROOT / "app").rglob("*.py") if "supabase_secret_key" in path.read_text(encoding="utf-8")}
    assert users == {"app/config.py", "app/supabase/audit_store.py", "app/supabase/check.py", "app/supabase/staff_reads.py"}
    reads = (ROOT / "app" / "supabase" / "staff_reads.py").read_text(encoding="utf-8")
    assert '"GET"' in reads and not any(f'"{method}"' in reads for method in ("POST", "PATCH", "PUT", "DELETE"))  # staff only ever read
    for page in (ROOT / "ui").rglob("*.*"):
        if page.suffix in {".html", ".js", ".css"} and "vendor" not in page.parts:
            assert "SECRET_KEY" not in page.read_text(encoding="utf-8"), page.name
    assert len([page for page in (ROOT / "ui").rglob("*.html")]) >= 9  # the search above really does reach the pages in their folders
