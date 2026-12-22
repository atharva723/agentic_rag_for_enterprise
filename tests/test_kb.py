"""The Knowledge Base page's data (app/control/kb.py) and its route, and deleting a document (app/api/admin.py).

The documents come from the fake Pinecone of conftest and the record of uploads from a real audit file written by the real writer
(app/audit.py), so what is written and what the page reads are tested against each other. Times are fixed, so no test depends on today."""
import json
import logging
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document

from app import audit
from app.config import get_settings
from app.control import kb
from app.main import app
from app.rag import store

from conftest import DIM, FakeApiError

client = TestClient(app)
ADMIN = {"X-Admin-Key": "secret"}
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
D = timedelta(days=1)
SECRET = "pcsk_THE_PINECONE_KEY_1234"


@pytest.fixture(autouse=True)
def audit_file(monkeypatch, tmp_path):
    settings = get_settings()
    monkeypatch.setattr(settings, "audit_db", tmp_path / "audit.db")
    monkeypatch.setattr(settings, "admin_api_key", "secret")
    monkeypatch.setattr(settings, "audit_retention_days", 0)  # keep everything: some records below are old on purpose
    return tmp_path / "audit.db"


def pieces(source, *texts, title=None):
    return [Document(page_content=t, metadata={"source": source, **({"title": title} if title else {})}) for t in texts]


def record(file, status, *, at=NOW, chunks=None, error=None):
    """An upload record made by the real writer, then stamped with the time `at`."""
    audit.write_ingest(file, status, size=100, chunks=chunks, error=error, duration_ms=10)
    with closing(audit.connect()) as con, con:
        con.execute("UPDATE ingest_log SET created_at = ? WHERE id = (SELECT MAX(id) FROM ingest_log)", (at.isoformat(),))


def old_chunk(pinecone, source):
    """A chunk stored before the time of loading was kept."""
    store.ensure_index()
    pinecone.live.upsert(vectors=[{"id": f"{source}::0001", "values": [0.0] * DIM, "metadata": {"source": source, "text": "t"}}], namespace="test-ns")


# ---- the report -----------------------------------------------------------------------------------------------------------------


def test_the_report_lists_the_documents_the_assistant_can_search_with_the_index_facts(pinecone):
    store.add_chunks(pieces("vpn.md", "1", "2", "3", title="VPN guide") + pieces("Email.md", "4"))
    report = kb.report(NOW)
    assert [(d["source"], d["chunks"], d["title"]) for d in report["documents"]] == [("Email.md", 1, None), ("vpn.md", 3, "VPN guide")]
    assert report["index"] == {"index": "test-index", "namespace": "test-ns", "ready": True, "dimension": DIM, "chunks": 4, "protected": True, "state": "Ready"}
    assert (report["problem"], report["truncated"], report["problems"]) == (None, False, 0)


def test_the_report_holds_exactly_what_the_page_shows(pinecone):
    store.add_chunks(pieces("a.md", "1"))
    report = kb.report(NOW)
    assert set(report) == {"index", "documents", "truncated", "problem", "uploads", "problems"}
    assert set(report["documents"][0]) == {"source", "title", "chunks", "updated_at", "last_upload"}
    assert "model_loaded" not in report["index"] and "model_dimension" not in report["index"]  # how the model is doing is for System Health


def test_a_state_pinecone_words_oddly_is_not_shown(pinecone):
    store.ensure_index()
    pinecone.state = "Ready <script>alert(1)</script>"
    assert kb.report(NOW)["index"]["state"] is None


def test_the_time_of_a_document_is_from_its_chunks_or_else_from_its_newest_good_upload_record(pinecone):
    store.add_chunks(pieces("new.md", "1"))
    old_chunk(pinecone, "old.md")
    old_chunk(pinecone, "never-recorded.md")
    record("old.md", "ok", at=NOW - 3 * D, chunks=1)
    record("old.md", "failed", at=NOW - 2 * D, error="boom")  # a later failure does not make it the document's time
    record("new.md", "ok", at=NOW - 9 * D, chunks=1)
    found = {d["source"]: d for d in kb.report(NOW)["documents"]}
    assert found["new.md"]["updated_at"] != (NOW - 9 * D).isoformat() and found["new.md"]["updated_at"]  # the chunks say better
    assert found["old.md"]["updated_at"] == (NOW - 3 * D).isoformat()
    assert found["never-recorded.md"]["updated_at"] is None  # loaded from the command line, before the time was kept


def test_an_upload_from_before_a_deletion_says_nothing_about_a_document_loaded_again_since(pinecone):
    old_chunk(pinecone, "back.md")  # deleted on the page, then loaded again from the command line before the time was kept
    record("back.md", "ok", at=NOW - 5 * D, chunks=1)
    record("back.md", "deleted", at=NOW - 4 * D, chunks=1)
    assert kb.report(NOW)["documents"][0]["updated_at"] is None
    record("back.md", "ok", at=NOW - 1 * D, chunks=1)  # uploaded again on the page
    assert kb.report(NOW)["documents"][0]["updated_at"] == (NOW - 1 * D).isoformat()


def test_a_document_says_how_its_newest_upload_attempt_ended_and_a_deletion_is_not_an_attempt(pinecone):
    store.add_chunks(pieces("a.md", "1") + pieces("b.md", "2") + pieces("c.md", "3"))
    record("a.md", "ok", at=NOW - 3 * D, chunks=1)
    record("a.md", "failed", at=NOW - 1 * D, error="Could not read the file")
    record("b.md", "failed", at=NOW - 3 * D, error="boom")
    record("b.md", "ok", at=NOW - 2 * D, chunks=1)  # put right again
    record("c.md", "ok", at=NOW - 3 * D, chunks=1)
    record("c.md", "deleted", at=NOW - 2 * D, chunks=1)  # and loaded again from the command line since
    found = {d["source"]: d["last_upload"] for d in kb.report(NOW)["documents"]}
    assert found["a.md"] == {"status": "failed", "at": (NOW - 1 * D).isoformat(), "error": "Could not read the file"}
    assert found["b.md"]["status"] == "ok" and found["c.md"]["status"] == "ok"


def test_upload_problems_count_failed_and_refused_attempts_of_the_last_thirty_days_only(pinecone):
    record("a.md", "failed", at=NOW - 1 * D, error="x")
    record("b.md", "rejected", at=NOW - 29 * D, error="Unsupported file type")
    record("c.md", "failed", at=NOW - 31 * D, error="too old")
    record("d.md", "ok", at=NOW, chunks=2)
    record("e.md", "deleted", at=NOW, chunks=3)
    assert kb.report(NOW)["problems"] == 2


def test_the_record_lists_the_newest_twenty_with_their_reasons(pinecone):
    for n in range(25):
        record(f"file-{n:02d}.md", "failed" if n % 2 else "ok", at=NOW - timedelta(minutes=25 - n), chunks=None if n % 2 else 2, error="boom" if n % 2 else None)
    shown = kb.report(NOW)["uploads"]
    assert [u["file"] for u in shown] == [f"file-{n:02d}.md" for n in range(24, 4, -1)]
    assert set(shown[0]) == {"id", "created_at", "file", "size_bytes", "status", "chunks", "error", "duration_ms"}
    assert (shown[0]["status"], shown[0]["error"], shown[1]["status"], shown[1]["error"], shown[1]["chunks"]) == ("ok", None, "failed", "boom", None)
    assert shown[0]["chunks"] == 2


def test_an_empty_knowledge_base_and_no_audit_file_give_an_empty_report_and_no_file_is_made(pinecone, audit_file):
    store.ensure_index()
    report = kb.report(NOW)
    assert (report["documents"], report["uploads"], report["problems"], report["problem"]) == ([], [], 0, None)
    assert report["index"]["chunks"] == 0
    assert not audit_file.exists()  # looking never makes the log


def test_the_report_only_reads(pinecone):
    store.add_chunks(pieces("a.md", "1"))
    record("a.md", "ok", chunks=1)
    pinecone.live.log.clear()
    created = list(pinecone.created)
    kb.report(NOW)
    assert pinecone.live.log == [] and pinecone.created == created and pinecone.deleted == []
    with closing(sqlite3.connect(get_settings().audit_db)) as con:
        assert con.execute("SELECT COUNT(*) FROM ingest_log").fetchone()[0] == 1


# ---- when Pinecone cannot be read -------------------------------------------------------------------------------------------------


def test_a_missing_index_is_a_plain_sentence_and_the_record_still_shows(pinecone):
    record("a.md", "failed", at=NOW - D, error="boom")
    report = kb.report(NOW)
    assert "does not exist yet" in report["problem"] and (report["index"], report["documents"]) == (None, None)
    assert [u["file"] for u in report["uploads"]] == ["a.md"] and report["problems"] == 1


def test_a_refused_key_is_reported_by_its_kind_and_nothing_the_service_wrote_is_passed_on(pinecone, caplog):
    pinecone.describe_error = FakeApiError(401, f"Invalid key {SECRET} SERVICE_WORDS")
    record("a.md", "ok", chunks=1)
    with caplog.at_level(logging.WARNING):
        report = kb.report(NOW)
    assert "FakeApiError" in report["problem"] and "PINECONE_API_KEY" in report["problem"]
    assert SECRET not in json.dumps(report) + caplog.text and "SERVICE_WORDS" not in json.dumps(report) + caplog.text
    assert [u["file"] for u in report["uploads"]] == ["a.md"]


# ---- one document's chunks --------------------------------------------------------------------------------------------------------


def test_the_chunks_of_one_document_are_listed_in_order_with_their_heading(pinecone):
    store.add_chunks(pieces("vpn.md", "first piece", "second piece", title="VPN guide") + pieces("vpn.md.bak", "other file"))
    found = kb.chunks("vpn.md")
    assert [(c["number"], c["label"], c["text"]) for c in found["chunks"]] == [(1, "VPN guide", "first piece"), (2, "VPN guide", "second piece")]
    assert (found["source"], found["truncated"], found["problem"]) == ("vpn.md", False, None)
    assert kb.chunks("nothing.md")["chunks"] == []


def test_a_long_document_shows_its_first_chunks_and_says_it_was_cut(pinecone, monkeypatch):
    monkeypatch.setattr(store, "CHUNKS_SHOWN", 2)
    store.add_chunks(pieces("a.md", "1", "2", "3"))
    found = kb.chunks("a.md")
    assert ([c["text"] for c in found["chunks"]], found["truncated"]) == (["1", "2"], True)


def test_chunks_that_cannot_be_read_are_a_plain_sentence(pinecone):
    pinecone.describe_error = FakeApiError(401, f"Invalid key {SECRET}")
    found = kb.chunks("a.md")
    assert found["chunks"] == [] and "PINECONE_API_KEY" in found["problem"] and SECRET not in found["problem"]


def test_the_chunk_route_needs_the_admin_key_and_only_reads(pinecone):
    store.add_chunks(pieces("a.md", "1"))
    pinecone.live.log.clear()
    assert client.get("/api/staff/kb/documents?name=a.md").status_code == 401
    assert client.get("/api/staff/kb/documents", headers=ADMIN).status_code == 422
    assert client.get("/api/staff/kb/documents?name=a.md", headers=ADMIN).json()["chunks"][0]["text"] == "1"
    assert pinecone.live.log == []


# ---- the route --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("call", [lambda **kw: client.get("/api/staff/kb", **kw), lambda **kw: client.delete("/api/documents/a.md", **kw)])
def test_the_knowledge_base_routes_need_the_admin_key(pinecone, call):
    store.add_chunks(pieces("a.md", "1"))
    assert call().status_code == 401
    assert call(headers={"X-Admin-Key": "wrong"}).status_code == 401
    assert call(headers={"Authorization": "Bearer a-real-looking-login-token"}).status_code == 401  # being signed in is not enough
    assert [d["source"] for d in store.inventory()["documents"]] == ["a.md"]  # nothing was deleted


@pytest.mark.parametrize("call", [lambda **kw: client.get("/api/staff/kb", **kw), lambda **kw: client.delete("/api/documents/a.md", **kw)])
def test_the_knowledge_base_routes_are_off_when_no_admin_key_is_set_and_say_so(pinecone, monkeypatch, call):
    monkeypatch.setattr(get_settings(), "admin_api_key", "")
    for headers in ({}, {"X-Admin-Key": ""}, {"X-Admin-Key": "anything"}):  # an empty key must never match an empty header
        res = call(headers=headers)
        assert res.status_code == 403 and "ADMIN_API_KEY" in res.json()["detail"]


def test_the_route_serves_the_report(pinecone):
    store.add_chunks(pieces("a.md", "1", "2"))
    record("a.md", "ok", chunks=2)
    res = client.get("/api/staff/kb", headers=ADMIN)
    body = res.json()
    assert res.status_code == 200 and body["documents"][0]["source"] == "a.md" and body["index"]["chunks"] == 2
    assert [(u["file"], u["status"], u["chunks"]) for u in body["uploads"]] == [("a.md", "ok", 2)]  # the record of uploads comes through the route too


# ---- deleting a document ----------------------------------------------------------------------------------------------------------


def test_deleting_a_document_removes_only_that_one_and_writes_a_deletion_record(pinecone):
    store.add_chunks(pieces("a.md", "1", "2", "3") + pieces("a.md-old.md", "4") + pieces("b.md", "5"))
    res = client.delete("/api/documents/a.md", headers=ADMIN)
    assert res.status_code == 200 and res.json() == {"file": "a.md", "chunks": 3}
    assert [d["source"] for d in kb.report(NOW)["documents"]] == ["a.md-old.md", "b.md"]
    with closing(audit.connect()) as con:
        (record_,) = con.execute("SELECT file_name, status, chunks, error FROM ingest_log").fetchall()
    assert tuple(record_) == ("a.md", "deleted", 3, None)
    assert kb.report(datetime.now(timezone.utc))["problems"] == 0  # a deletion is not a problem


def test_a_document_that_is_not_there_is_a_404_and_leaves_no_record(pinecone):
    store.add_chunks(pieces("a.md", "1"))
    res = client.delete("/api/documents/nothing.md", headers=ADMIN)
    assert res.status_code == 404 and res.json() == {"detail": "No such document."}
    assert kb.uploads() == [] and [d["source"] for d in kb.report(NOW)["documents"]] == ["a.md"]


def test_a_name_with_spaces_and_other_characters_is_deleted_by_its_real_name(pinecone):
    store.add_chunks(pieces("résumé guide (v2).md", "1", "2"))
    assert client.delete("/api/documents/r%C3%A9sum%C3%A9%20guide%20(v2).md", headers=ADMIN).json() == {"file": "résumé guide (v2).md", "chunks": 2}
    assert kb.report(NOW)["documents"] == []


def test_a_name_that_looks_like_a_path_can_only_ever_match_its_own_chunks(pinecone):
    store.add_chunks(pieces("a.md", "1") + pieces("evil.md", "2"))
    assert client.delete("/api/documents/..%5Cevil.md", headers=ADMIN).status_code == 404  # no such file: and not evil.md, which only a name of its own can reach
    assert [d["source"] for d in kb.report(NOW)["documents"]] == ["a.md", "evil.md"]


def test_deleting_when_there_is_no_index_says_so_and_creates_nothing(pinecone):
    res = client.delete("/api/documents/a.md", headers=ADMIN)
    assert res.status_code == 503 and "does not exist yet" in res.json()["detail"] and pinecone.created == []


def test_a_deletion_that_fails_says_what_kind_of_failure_and_leaves_no_record_and_no_service_words(pinecone, monkeypatch, caplog):
    store.add_chunks(pieces("a.md", "1"))

    def refuse(source):
        raise FakeApiError(401, f"Invalid key {SECRET} SERVICE_WORDS")

    monkeypatch.setattr(store, "delete_document", refuse)
    with caplog.at_level(logging.WARNING):
        res = client.delete("/api/documents/a.md", headers=ADMIN)
    assert res.status_code == 502 and "FakeApiError" in res.json()["detail"] and "partly deleted" in res.json()["detail"]
    assert SECRET not in res.text + caplog.text and "SERVICE_WORDS" not in res.text + caplog.text
    assert kb.uploads() == []


def test_an_uploaded_document_can_be_deleted_and_loaded_again(pinecone):
    store.add_chunks(pieces("a.md", "1", "2"))
    client.delete("/api/documents/a.md", headers=ADMIN)
    assert kb.report(NOW)["documents"] == []
    store.add_chunks(pieces("a.md", "1", "2"))
    assert [(d["source"], d["chunks"]) for d in kb.report(NOW)["documents"]] == [("a.md", 2)]
