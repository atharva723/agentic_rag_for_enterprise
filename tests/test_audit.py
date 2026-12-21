import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import audit
from app import main as app_main
from app.config import get_settings

USER = "11111111-1111-4111-8111-111111111111"
CHAT = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def audit_file(monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "audit_db", tmp_path / "audit.db")
    monkeypatch.setattr(get_settings(), "audit_retention_days", 90)  # the default, written out so the tests below read clearly
    return tmp_path / "audit.db"


def days_ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def add_row(audit_file, question, days_old):
    """A row written straight into the file with a chosen age, as if it had been saved that many days ago."""
    audit.recent()  # makes the file and its columns when they are not there yet
    with closing(sqlite3.connect(audit_file)) as con, con:
        con.execute("INSERT INTO query_audit (created_at, question, source_used, trace_json) VALUES (?, ?, 'direct', '[]')", (days_ago(days_old), question))


def test_a_question_asked_with_an_account_records_who_asked_and_in_which_chat(audit_file):
    audit.write_audit("How do I reset my password?", "private_kb", ["Router → KB"], user_id=USER, conversation_id=CHAT)
    (row,) = audit.recent()
    assert (row["user_id"], row["conversation_id"], row["trace"]) == (USER, CHAT, ["Router → KB"])


def test_a_question_asked_without_an_account_leaves_both_empty(audit_file):
    audit.write_audit("Hello!", "direct", ["Router → DIRECT"])
    (row,) = audit.recent()
    assert row["user_id"] is None and row["conversation_id"] is None


def test_an_audit_file_from_before_accounts_is_upgraded_in_place_and_keeps_its_rows(audit_file):
    old = sqlite3.connect(audit_file)
    old.execute(
        "CREATE TABLE query_audit (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, question TEXT NOT NULL,"
        " source_used TEXT NOT NULL, trace_json TEXT NOT NULL)"
    )
    old.execute(
        "INSERT INTO query_audit (created_at, question, source_used, trace_json) VALUES (?, 'an old question', 'direct', '[]')",
        (days_ago(1),),  # old for the file format, but still inside the retention period
    )
    old.commit()
    old.close()
    audit.write_audit("a new question", "direct", [], user_id=USER, conversation_id=CHAT)
    new, kept = audit.recent()  # newest first
    assert (new["question"], new["user_id"], new["conversation_id"]) == ("a new question", USER, CHAT)
    assert (kept["question"], kept["user_id"], kept["conversation_id"]) == ("an old question", None, None)


def test_opening_an_upgraded_file_again_is_harmless(audit_file):
    audit.write_audit("one", "direct", [])
    audit.write_audit("two", "direct", [], user_id=USER)
    assert [row["question"] for row in audit.recent()] == ["two", "one"]


# ---- retention --------------------------------------------------------------------------------------------------------------


def test_saving_a_question_deletes_the_rows_older_than_the_retention_period(audit_file):
    add_row(audit_file, "91 days ago", 91)
    add_row(audit_file, "89 days ago", 89)
    audit.write_audit("today", "direct", [])
    assert [row["question"] for row in audit.recent()] == ["today", "89 days ago"]


def test_the_retention_period_is_a_setting(audit_file, monkeypatch):
    monkeypatch.setattr(get_settings(), "audit_retention_days", 30)
    add_row(audit_file, "40 days ago", 40)
    add_row(audit_file, "20 days ago", 20)
    audit.write_audit("today", "direct", [])
    assert [row["question"] for row in audit.recent()] == ["today", "20 days ago"]


def test_a_retention_of_zero_keeps_everything(audit_file, monkeypatch):
    monkeypatch.setattr(get_settings(), "audit_retention_days", 0)
    add_row(audit_file, "ages ago", 3000)
    audit.write_audit("today", "direct", [])
    assert audit.prune() == 0
    assert [row["question"] for row in audit.recent()] == ["today", "ages ago"]


def test_prune_deletes_the_old_rows_and_says_how_many(audit_file):
    for days in (200, 100, 91, 10, 0):
        add_row(audit_file, f"{days} days ago", days)
    assert audit.prune() == 3
    assert audit.prune() == 0  # nothing left to delete
    assert sorted(row["question"] for row in audit.recent()) == ["0 days ago", "10 days ago"]


def test_prune_does_not_make_a_file_that_is_not_there(audit_file):
    assert audit.prune() == 0
    assert not audit_file.exists()  # the file appears when the first question is saved, not before


def test_start_up_trims_the_audit_log(audit_file):
    add_row(audit_file, "a year ago", 365)
    add_row(audit_file, "yesterday", 1)
    app_main.trim_audit()
    assert [row["question"] for row in audit.recent()] == ["yesterday"]


def test_a_clean_up_problem_at_start_up_is_only_a_warning(monkeypatch, caplog):
    def broken():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(audit, "prune", broken)
    app_main.trim_audit()  # must not raise
    assert "Audit clean-up skipped: database is locked" in caplog.text


def test_prune_counts_the_old_uploads_too(audit_file):
    add_row(audit_file, "old question", 200)
    with closing(sqlite3.connect(audit_file)) as con, con:
        con.execute("INSERT INTO ingest_log (uid, created_at, file_name, status) VALUES ('x', ?, 'old.md', 'ok')", (days_ago(200),))
    assert audit.prune() == 2


# ---- the record of one question (what the control plane reads) --------------------------------------------------------------

ANSWER = {"source_used": "direct", "trace": ["Router → DIRECT"]}


def rows_in(audit_file, table="query_audit"):
    """Every row in the file, as dicts. recent() shows only answered questions and only the original columns."""
    with closing(sqlite3.connect(audit_file)) as con:
        con.row_factory = sqlite3.Row
        return [dict(row) for row in con.execute(f"SELECT * FROM {table} ORDER BY id")]


def doc(source, text, **meta):
    return SimpleNamespace(page_content=text, metadata={"source": source, **meta})


def test_an_answered_question_leaves_a_record_with_its_time_tokens_decision_evidence_and_sources(audit_file):
    run = audit.Run("How do I reset my password?", USER, CHAT, web=True)
    run.finish(
        {
            "source_used": "private_kb", "trace": ["Router → KB", "Private KB retrieval → 1 chunks"], "tokens": {"fast-model": 400, "answer-model": 900},
            "docs": [doc("password-policy.md", "Reset it at the portal.\n\nThen sign in.", title="Password policy", section="Reset", score=0.8123)],
            "citations": [{"source": "password-policy.md", "type": "kb", "title": "Password policy"}],
            "route": "kb", "query": "password reset", "also": "", "public": False, "grade": "good", "retries": 0,
        },
        1234,
    )  # fmt: skip
    (row,) = rows_in(audit_file)
    assert (row["status"], row["latency_ms"], row["web_requested"], row["error"], row["user_id"], row["conversation_id"]) == ("ok", 1234, 1, None, USER, CHAT)
    assert json.loads(row["tokens_json"]) == {"fast-model": 400, "answer-model": 900}
    detail = json.loads(row["detail_json"])
    assert detail["decision"] == {"route": "kb", "query": "password reset", "public": False, "grade": "good", "retries": 0}  # False and 0 are real answers. The empty "also" is left out
    assert detail["evidence"] == [{"source": "password-policy.md", "kind": "kb", "title": "Password policy", "section": "Reset", "score": 0.8123, "preview": "Reset it at the portal. Then sign in."}]
    assert detail["citations"] == [{"source": "password-policy.md", "type": "kb", "title": "Password policy"}]
    assert "steps" not in detail  # nobody watched, so there is no timeline


def test_a_watched_run_notes_each_step_with_its_time_and_passes_the_events_on_untouched(audit_file, clock):
    heard, run = [], audit.Run("q", clock=clock)
    watch, sent = run.watch(heard.append), []

    def send(event, after):
        clock.now += after
        sent.append(event)
        watch(event)

    send({"step": "route_question", "status": "start", "label": "Understanding…"}, 0.1)
    send({"step": "route_question", "status": "done", "lines": ["Router → KB"]}, 0.3)
    send({"step": "retrieve_kb", "status": "start", "label": "Searching…"}, 0.0)
    send({"step": "retrieve_kb", "status": "done", "lines": ["Private KB retrieval → 0 chunks"]}, 0.5)
    send({"step": "retrieve_kb", "status": "start", "label": "Again…"}, 0.1)  # the same step can run twice (after a rewrite)
    send({"step": "retrieve_kb", "status": "done", "lines": ["Private KB retrieval → 4 chunks"]}, 0.2)
    assert heard == sent
    run.finish(ANSWER, 1300)
    steps = json.loads(rows_in(audit_file)[0]["detail_json"])["steps"]
    assert [(s["step"], s["at"], s["ms"]) for s in steps] == [("route_question", 100, 300), ("retrieve_kb", 400, 500), ("retrieve_kb", 1000, 200)]
    assert steps[2]["lines"] == ["Private KB retrieval → 4 chunks"]


def test_a_step_that_never_finished_is_recorded_as_the_one_that_failed(audit_file, clock):
    run = audit.Run("q", clock=clock)
    watch = run.watch(lambda event: None)
    clock.now += 0.1
    watch({"step": "route_question", "status": "start"})
    clock.now += 0.2
    watch({"step": "route_question", "status": "done", "lines": ["Router → KB"]})
    watch({"step": "retrieve_kb", "status": "start"})
    clock.now += 0.4
    run.fail("error", RuntimeError("Pinecone could not be reached"))
    (row,) = rows_in(audit_file)
    assert (row["status"], row["source_used"], row["latency_ms"], row["error"]) == ("error", "none", 700, "RuntimeError: Pinecone could not be reached")
    assert json.loads(row["trace_json"]) == ["Router → KB"]  # the path up to where it stopped
    assert json.loads(row["detail_json"])["steps"][1] == {"step": "retrieve_kb", "at": 300, "ms": 400, "lines": [], "failed": True}


def test_a_busy_ai_service_is_recorded_in_the_providers_own_words(audit_file):
    class Busy(Exception):
        status_code = 429

    try:
        raise HTTPException(status_code=429, detail="The AI service is busy.") from Busy("Rate limit reached: tokens per day (TPD)")
    except HTTPException as exc:
        audit.Run("q").fail("busy", exc)
    (row,) = rows_in(audit_file)
    assert (row["status"], row["error"]) == ("busy", "Busy: Rate limit reached: tokens per day (TPD)")


def test_an_error_is_one_short_line(audit_file):
    audit.Run("q").fail("error", RuntimeError("line one\nline two " + "y" * 1000))
    (row,) = rows_in(audit_file)
    assert "\n" not in row["error"] and len(row["error"]) == audit.MAX_ERROR and row["error"].startswith("RuntimeError: line one line two")


def test_busy_and_failed_runs_are_in_the_file_but_not_in_recent(audit_file):
    audit.Run("answered").finish(ANSWER, 5)
    audit.Run("busy one").fail("busy", RuntimeError("limit"))
    audit.Run("crashed").fail("error", RuntimeError("boom"))
    assert [row["question"] for row in audit.recent()] == ["answered"]
    assert [(row["question"], row["status"]) for row in rows_in(audit_file)] == [("answered", "ok"), ("busy one", "busy"), ("crashed", "error")]


def test_recent_gives_exactly_the_columns_it_always_gave(audit_file):
    audit.Run("q", USER, CHAT).finish({**ANSWER, "tokens": {"m": 1}}, 5)
    (row,) = audit.recent()
    assert set(row) == {"id", "created_at", "question", "source_used", "user_id", "conversation_id", "trace"}  # /api/audit relies on this


def test_a_problem_writing_the_record_never_reaches_the_caller(audit_file, monkeypatch, caplog):
    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(audit, "write_audit", locked)
    monkeypatch.setattr(audit, "write_ingest", locked)
    audit.Run("q").finish(ANSWER, 5)
    audit.Run("q").fail("error", RuntimeError("x"))
    audit.note_upload("a.md", "ok")  # none of these may raise
    assert caplog.text.count("could not be saved") == 3


def test_an_odd_step_event_is_passed_on_and_never_stops_the_answer(audit_file):
    heard = []
    watch = audit.Run("q").watch(heard.append)
    watch({"nonsense": True})  # no "step" at all
    watch({"step": "route_question", "status": "done", "lines": None})
    assert len(heard) == 2


def test_a_file_from_the_accounts_version_is_upgraded_for_the_control_plane_too(audit_file):
    old = sqlite3.connect(audit_file)
    old.execute(
        "CREATE TABLE query_audit (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, question TEXT NOT NULL,"
        " source_used TEXT NOT NULL, trace_json TEXT NOT NULL, user_id TEXT, conversation_id TEXT)"
    )
    old.execute(
        "INSERT INTO query_audit (created_at, question, source_used, trace_json, user_id, conversation_id) VALUES (?, 'an accounts-era question', 'private_kb', '[]', ?, ?)",
        (days_ago(1), USER, CHAT),
    )
    old.commit()
    old.close()
    audit.Run("a new one", USER, CHAT).fail("busy", RuntimeError("limit"))
    with closing(sqlite3.connect(audit_file)) as con:
        have = {row[1] for row in con.execute("PRAGMA table_info(query_audit)")}
    assert set(audit.ADDED_LATER) <= have
    assert [row["question"] for row in audit.recent()] == ["an accounts-era question"]  # an old row counts as answered, and the busy one is not shown


def test_uploads_are_logged_with_the_reason_and_expire_like_questions(audit_file):
    audit.write_ingest("vpn.md", "ok", size=120, chunks=3, duration_ms=900)
    audit.write_ingest("blank.pdf", "failed", error="No readable text found in blank.pdf\n(a scanned PDF has no text layer)")
    audit.write_ingest("tool.exe", "rejected", error="Unsupported file type")
    ok, failed, rejected = rows_in(audit_file, "ingest_log")
    assert (ok["status"], ok["size_bytes"], ok["chunks"], ok["duration_ms"]) == ("ok", 120, 3, 900)
    assert failed["error"] == "No readable text found in blank.pdf (a scanned PDF has no text layer)"  # one line
    assert rejected["status"] == "rejected"
    with closing(sqlite3.connect(audit_file)) as con, con:
        con.execute("INSERT INTO ingest_log (uid, created_at, file_name, status) VALUES ('x', ?, 'ancient.md', 'ok')", (days_ago(100),))
    audit.write_audit("today", "direct", [])  # saving anything deletes what is past the retention period
    assert "ancient.md" not in [row["file_name"] for row in rows_in(audit_file, "ingest_log")]


def test_evidence_keeps_the_start_of_each_chunk_and_where_it_came_from():
    web = doc("https://status.example/teams", "Teams is up.\n" + "x" * 500, title="Teams status", score=0.5, published_date="2026-11-30")
    entries = audit.evidence([web, doc("vpn.md", "short"), SimpleNamespace(page_content="no metadata"), *[doc(f"f{i}.md", "t") for i in range(20)]])
    assert entries[0] == {"source": "https://status.example/teams", "kind": "web", "title": "Teams status", "score": 0.5, "date": "2026-11-30", "preview": ("Teams is up. " + "x" * 500)[:200]}
    assert entries[1]["kind"] == "kb" and entries[2] == {"kind": "kb", "preview": "no metadata"}
    assert len(entries) == audit.MAX_EVIDENCE and audit.evidence(None) == []


def test_an_unusually_big_run_keeps_its_path_and_decision_only(audit_file):
    audit.write_audit("q", "direct", [], detail={"steps": [{"step": "a"}], "decision": {"route": "kb"}, "evidence": [{"preview": "x" * 40_000}]})
    assert json.loads(rows_in(audit_file)[0]["detail_json"]) == {"steps": [{"step": "a"}], "decision": {"route": "kb"}}
