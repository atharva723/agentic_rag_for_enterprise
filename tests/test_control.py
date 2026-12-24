"""The staff portal's data: the Overview numbers, the list of executions and one execution in full (app/control/runs.py), and the /api/staff
routes that serve them. Records are made by the real writer (app/audit.py), so what it writes and what the reports read are tested against
each other. The structure of the pages is checked in test_api.py, and their numbers in a real browser."""
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import audit
from app.config import get_settings
from app.control import runs
from app.main import app

client = TestClient(app)
ADMIN = {"X-Admin-Key": "secret"}
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)  # the reports are given this as "now", so the tests never depend on the real date
D = timedelta(days=1)
USER_A = "aaaaaaaa-1111-4111-8111-111111111111"
USER_B = "bbbbbbbb-2222-4222-8222-222222222222"
CHAT = "cccccccc-3333-4333-8333-333333333333"


@pytest.fixture(autouse=True)
def audit_file(monkeypatch, tmp_path):
    settings = get_settings()
    monkeypatch.setattr(settings, "audit_db", tmp_path / "audit.db")
    monkeypatch.setattr(settings, "admin_api_key", "secret")
    monkeypatch.setattr(settings, "audit_retention_days", 0)  # keep everything: some rows below are old on purpose
    return tmp_path / "audit.db"


def last_id():
    with closing(audit.connect()) as con:
        return con.execute("SELECT MAX(id) FROM query_audit").fetchone()[0]


def add(question="reset my password", *, at=NOW, source="private_kb", status="ok", ms=1500, tokens=None, user=None, detail=None, error=None, web=False):
    """A record made by the real writer, then stamped with the time `at`."""
    audit.write_audit(question, source, ["Router → KB"], user, None, status=status, latency_ms=ms, tokens=tokens, detail=detail, error=error, web=web)
    run_id = last_id()
    with closing(audit.connect()) as con, con:
        con.execute("UPDATE query_audit SET created_at = ? WHERE id = ?", (at.isoformat(), run_id))
    return run_id


def add_old(question="an old question", *, at=NOW, source="private_kb"):
    """A row as an earlier version wrote it: no status, time, tokens or detail."""
    with closing(audit.connect()) as con, con:
        con.execute("INSERT INTO query_audit (created_at, question, source_used, trace_json) VALUES (?, ?, ?, '[\"Router → KB\"]')", (at.isoformat(), question, source))
    return last_id()


def doc(source, text, **meta):
    return SimpleNamespace(page_content=text, metadata={"source": source, **meta})


def questions(**filters):
    return [item["question"] for item in runs.executions(30, now=NOW, **filters)["items"]]


# ---- the Overview ---------------------------------------------------------------------------------------------------------------


def test_a_log_that_is_not_there_yet_gives_empty_reports_and_no_file_is_made(audit_file):
    report = runs.overview(7, now=NOW)
    assert report["totals"] == {"questions": 0, "ok": 0, "busy": 0, "error": 0, "today": 0, "confirmed": 0}
    assert report["latency"] == {"average_ms": None, "slowest_ms": None, "slowest_id": None}
    assert report["recent"] == [] and len(report["days"]) == 7 and report["days"][-1]["date"] == "2026-12-10"
    assert runs.log_facts()["questions"] == 0 and runs.log_facts()["uploads"] == 0
    assert runs.executions() == {"items": [], "total": 0, "next": None}
    assert runs.execution(1) is None
    assert not audit_file.exists()


def test_the_overview_holds_exactly_what_the_page_shows_and_nothing_more():
    """Tokens used are not part of this report: the route adds them (runs.usage_since)."""
    add(tokens={"m": 5})
    report = runs.overview(7, now=NOW)
    assert set(report) == {"range", "totals", "sources", "latency", "days", "recent"}
    assert set(report["totals"]) == {"questions", "ok", "busy", "error", "today", "confirmed"}
    assert set(report["days"][0]) == {"date", "ok", "unconfirmed", "failed"}


def test_confirmed_answers_leave_out_the_ones_with_no_evidence_and_the_times_are_of_answered_runs():
    add("good", ms=1000)
    add("no evidence", source="fallback", ms=4000)
    add("broke", source="none", status="error", error="boom", ms=60_000)
    report = runs.overview(7, now=NOW)
    assert (report["totals"]["ok"], report["totals"]["confirmed"]) == (2, 1)
    assert report["days"][-1] == {"date": "2026-12-10", "ok": 2, "unconfirmed": 1, "failed": 1}
    slowest = runs.executions(30, text="no evidence", now=NOW)["items"][0]["id"]
    assert report["latency"] == {"average_ms": 2500, "slowest_ms": 4000, "slowest_id": slowest}  # the failed run's time is not an answer's time


def test_tokens_since_a_moment_add_up_by_model_with_the_evaluation_runs(monkeypatch):
    add(tokens={"fast": 100, "big": 50}, at=NOW)
    add(tokens={"fast": 10}, at=NOW - 2 * D)  # too old
    monkeypatch.setattr(get_settings(), "groq_daily_tokens", 200_000)
    assert runs.usage_since(NOW - D, {"big": 500}) == {"models": [{"model": "big", "tokens": 550}, {"model": "fast", "tokens": 100}], "limit": 200_000}
    monkeypatch.setattr(get_settings(), "groq_daily_tokens", 0)
    assert runs.usage_since(NOW + D) == {"models": [], "limit": None}


def test_every_question_has_one_outcome_word_and_each_outcome_filter_finds_its_own():
    for source in ("private_kb", "web_search", "direct", "fallback"):
        add(source, source=source)
    add("busy", source="none", status="busy", error="limit")
    add("broke", source="none", status="error", error="boom")
    outcomes = {item["question"]: item["outcome"] for item in runs.executions(30, now=NOW)["items"]}
    assert outcomes == {"private_kb": "company_docs", "web_search": "web", "direct": "chat", "fallback": "unconfirmed", "busy": "busy", "broke": "error"}
    for question, outcome in outcomes.items():
        assert questions(outcome=outcome) == [question]
    assert sorted(questions(outcome="failed")) == ["broke", "busy"]
    assert sorted(questions(outcome="problem")) == sorted(questions(outcome="attention")) == ["broke", "busy", "fallback"]


def test_a_reviewed_problem_no_longer_needs_attention_and_can_be_unmarked():
    broke, odd = add("broke", source="none", status="error", error="boom"), add("odd", source="fallback")
    assert audit.set_reviewed(broke, True) and audit.set_reviewed(broke, True)  # marking twice is fine
    assert questions(outcome="attention") == ["odd"] and sorted(questions(outcome="problem")) == ["broke", "odd"]
    assert [runs.execution(run_id)["reviewed"] for run_id in (broke, odd)] == [True, False]
    assert audit.set_reviewed(broke, False) and sorted(questions(outcome="attention")) == ["broke", "odd"]
    assert audit.set_reviewed(odd + 1, True) is False


def test_a_review_mark_goes_when_its_question_is_cleaned_up(monkeypatch):
    old, new = add("old", at=NOW - 400 * D), add("new", at=datetime.now(timezone.utc))
    audit.set_reviewed(old, True)
    audit.set_reviewed(new, True)
    monkeypatch.setattr(get_settings(), "audit_retention_days", 30)
    audit.prune()
    assert [row["run_id"] for row in runs.read("SELECT run_id FROM reviews")] == [new]


def test_dates_picked_by_the_viewer_are_whole_days_in_their_own_zone_and_win_over_days():
    add("9th in Delhi", at=datetime(2026, 12, 8, 19, 0, tzinfo=timezone.utc))  # 00:30 on the 9th there
    add("10th in Delhi", at=datetime(2026, 12, 9, 19, 0, tzinfo=timezone.utc))
    ninth = date(2026, 12, 9)
    found = runs.executions(1, 330, now=NOW, start=ninth, end=ninth)
    assert [item["question"] for item in found["items"]] == ["9th in Delhi"]
    assert questions(start=ninth) == ["10th in Delhi"] and questions(end=date(2026, 12, 8)) == ["9th in Delhi"]  # UTC, with one side open


def test_the_token_filter_keeps_questions_that_used_at_least_that_many():
    add("cheap", tokens={"a": 100})
    add("dear", tokens={"a": 600, "b": 500})
    add("unrecorded")
    assert questions(min_tokens=1000) == ["dear"] and questions(min_tokens=1) == ["dear", "cheap"]


def test_the_flags_say_what_is_worth_a_second_look():
    plain = add("plain", detail={"decision": {"grade": "good", "retries": 0}})
    odd = add("odd", ms=12_000, web=True, detail={"decision": {"grade": "weak", "retries": 1}})
    assert runs.execution(plain)["flags"] == []
    assert runs.execution(odd)["flags"] == ["weak_evidence", "rewritten", "slow", "web_button"]


def test_the_overview_counts_outcomes_and_sources_and_an_old_row_counts_as_answered():
    for source in ("private_kb", "private_kb", "web_search", "fallback", "direct"):
        add(source=source)
    add(source="none", status="busy", error="limit")
    add(source="none", status="error", error="boom")
    add_old(source="private_kb")  # no status: it was answered
    report = runs.overview(30, now=NOW)
    assert report["totals"] == {"questions": 8, "ok": 6, "busy": 1, "error": 1, "today": 8, "confirmed": 5}
    assert report["sources"] == {"private_kb": 3, "web_search": 1, "fallback": 1, "direct": 1}  # answers only: a run with none has no source


def test_each_day_counts_its_answered_and_its_failed_runs_apart():
    add("answered yesterday", at=NOW - D)
    add("busy yesterday", at=NOW - D, source="none", status="busy", error="limit")
    add("broke yesterday", at=NOW - D, source="none", status="error", error="boom")
    add("answered today")
    days = {day["date"]: (day["ok"], day["failed"]) for day in runs.overview(3, now=NOW)["days"]}
    assert days == {"2026-12-08": (0, 0), "2026-12-09": (1, 2), "2026-12-10": (1, 0)}  # the chart draws failed above answered, so it needs them apart


def test_a_status_this_code_does_not_know_counts_as_a_failure_and_an_unknown_path_is_kept_as_it_is():
    add(status="cancelled", source="none")
    add(source="mystery")
    report = runs.overview(30, now=NOW)
    assert (report["totals"]["ok"], report["totals"]["error"], report["sources"]["mystery"]) == (1, 1, 1)  # a status we do not know is not an answer
    assert [item["status"] for item in runs.executions(30, now=NOW)["items"]] == ["ok", "error"]  # newest first


def test_the_period_is_whole_calendar_days_ending_today_and_the_list_uses_the_same_one():
    add("inside", at=datetime(2026, 12, 4, 0, 30, tzinfo=timezone.utc))  # 7 days = Dec 4 to Dec 10
    add("outside", at=datetime(2026, 12, 3, 23, 30, tzinfo=timezone.utc))
    report = runs.overview(7, now=NOW)
    assert [day["date"] for day in report["days"]] == [f"2026-12-{n:02d}" for n in range(4, 11)]
    assert report["totals"]["questions"] == 1 and report["days"][0]["ok"] == 1
    assert [item["question"] for item in runs.executions(7, now=NOW)["items"]] == ["inside"]


def test_a_day_is_the_viewers_own_day():
    add("late evening in London, morning in Delhi", at=datetime(2026, 12, 9, 23, 30, tzinfo=timezone.utc))
    assert runs.overview(1, 0, now=NOW)["totals"]["questions"] == 0  # UTC: last evening, so not today
    delhi = runs.overview(1, 330, now=NOW)  # UTC+05:30: it was 05:00 this morning
    assert (delhi["totals"]["questions"], delhi["totals"]["today"], delhi["days"][0]["date"]) == (1, 1, "2026-12-10")
    new_york = runs.overview(2, -300, now=NOW)  # UTC-05:00: it was 18:30 yesterday
    assert (new_york["days"][0]["date"], new_york["days"][0]["ok"], new_york["totals"]["today"]) == ("2026-12-09", 1, 0)
    assert runs.executions(1, 0, now=NOW)["total"] == 0 and runs.executions(1, 330, now=NOW)["total"] == 1  # the list agrees


def test_today_is_the_viewers_today_even_when_utc_is_already_or_still_on_another_day():
    late, early = datetime(2026, 12, 10, 22, 0, tzinfo=timezone.utc), datetime(2026, 12, 10, 2, 0, tzinfo=timezone.utc)
    assert runs.overview(1, 330, now=late)["range"]["to"] == "2026-12-11"  # 03:30 tomorrow in Delhi
    assert runs.overview(1, -300, now=early)["range"]["to"] == "2026-12-09"  # 21:00 yesterday in New York
    assert runs.overview(1, 0, now=late)["range"]["to"] == "2026-12-10"
    add("just after midnight in Delhi", at=datetime(2026, 12, 10, 18, 45, tzinfo=timezone.utc))  # 00:15 on the 11th there
    assert runs.overview(1, 330, now=late)["totals"]["today"] == 1 and runs.overview(1, 0, now=late)["totals"]["today"] == 1


@pytest.mark.parametrize("limit, cut", [(5, False), (4, True)])
def test_a_period_with_more_rows_than_it_reads_is_cut_at_the_newest_and_says_so(monkeypatch, limit, cut):
    monkeypatch.setattr(runs, "MAX_SCAN", limit)
    for n in range(5):
        add(f"q{n}", at=NOW - timedelta(minutes=5 - n))
    report = runs.overview(7, now=NOW)
    assert report["range"]["truncated"] is cut and report["totals"]["questions"] == limit


def test_the_overview_lists_the_latest_eight_runs_of_any_status():
    for n in range(10):
        add(f"q{n}", at=NOW - timedelta(minutes=10 - n), status="busy" if n == 9 else "ok", source="none" if n == 9 else "direct")
    recent = runs.overview(7, now=NOW)["recent"]
    assert [item["question"] for item in recent] == [f"q{n}" for n in range(9, 1, -1)] and recent[0]["status"] == "busy"


def test_the_log_facts_count_the_records_and_say_how_the_copy_to_supabase_is_doing():
    add("first", at=NOW - 3 * D)
    add("second")
    audit.write_ingest("guide.md", "ok", size=10, chunks=2)
    facts = runs.log_facts()
    assert set(facts) == {"questions", "uploads", "copy"} and (facts["questions"], facts["uploads"]) == (2, 1)
    assert facts["copy"]["enabled"] is False and facts["copy"]["waiting"] == 3  # copying is off in tests, so all three records are still waiting


# ---- the list of executions -----------------------------------------------------------------------------------------------------


def test_executions_come_newest_first_a_page_at_a_time():
    ids = [add(f"q{n}", at=NOW - timedelta(minutes=10 - n)) for n in range(7)]
    first = runs.executions(30, limit=3, now=NOW)
    assert ([i["question"] for i in first["items"]], first["total"], first["next"]) == (["q6", "q5", "q4"], 7, ids[4])
    second = runs.executions(30, limit=3, before=first["next"], now=NOW)
    assert ([i["question"] for i in second["items"]], second["next"]) == (["q3", "q2", "q1"], ids[1])
    last = runs.executions(30, limit=3, before=second["next"], now=NOW)
    assert ([i["question"] for i in last["items"]], last["next"], last["total"]) == (["q0"], None, 7)
    assert runs.executions(30, limit=7, now=NOW)["next"] is None  # exactly one page: nothing after it
    assert runs.executions(30, limit=6, now=NOW)["next"] is not None


def test_executions_can_be_filtered_by_status_path_user_and_words():
    add("vpn down", user=USER_A)
    add("share price of ACME", user=USER_B, source="web_search")
    add("hello there", user=USER_A, source="direct")
    add("vpn again", user=USER_A, source="none", status="busy", error="limit")
    add("crashed", user=USER_B, source="none", status="error", error="boom")
    add_old("an old vpn question")
    assert sorted(questions(status="ok")) == ["an old vpn question", "hello there", "share price of ACME", "vpn down"]  # the old row was answered
    assert questions(status="busy") == ["vpn again"] and questions(status="error") == ["crashed"]
    assert questions(source="web_search") == ["share price of ACME"] and questions(source="none") == ["crashed", "vpn again"]
    assert sorted(questions(user=USER_A[:8])) == ["hello there", "vpn again", "vpn down"]  # the start of an id is enough
    assert sorted(questions(text="VPN")) == ["an old vpn question", "vpn again", "vpn down"]  # in any case
    assert questions(user=USER_A, text="vpn", status="ok") == ["vpn down"]  # every filter has to match
    assert runs.executions(30, text="vpn", now=NOW)["total"] == 3


def test_searching_for_a_percent_sign_an_underscore_or_a_backslash_finds_only_those():
    for text in ("is 100% of it saved", "plain words", "file_name.txt", "a back\\slash"):
        add(text)
    assert questions(text="%") == ["is 100% of it saved"]
    assert questions(text="_") == ["file_name.txt"]
    assert questions(text="\\") == ["a back\\slash"]


def test_a_listed_execution_has_exactly_the_fields_the_page_uses_and_a_long_question_is_cut():
    add("x" * 1000, user=USER_A, tokens={"a": 5, "b": 6}, web=True, ms=1234)
    (item,) = runs.executions(30, now=NOW)["items"]
    assert set(item) == {"id", "created_at", "question", "source_used", "status", "outcome", "latency_ms", "tokens", "user_id", "conversation_id", "web", "reviewed"}  # nothing internal
    assert (item["question"], item["tokens"], item["web"], item["latency_ms"]) == ("x" * 300 + "…", 11, True, 1234)
    assert runs.execution(item["id"])["question"] == "x" * 1000  # the detail has all of it


# ---- one execution in full ------------------------------------------------------------------------------------------------------


def test_what_a_run_writes_is_what_the_detail_shows(clock):
    run = audit.Run("How do I reset my password?", USER_A, CHAT, web=True, clock=clock)
    watch = run.watch(lambda event: None)
    for event, after in (
        ({"step": "route_question", "status": "start"}, 0.1),
        ({"step": "route_question", "status": "done", "lines": ["Router → KB (search: password reset)"]}, 0.3),
        ({"step": "retrieve_kb", "status": "start"}, 0.0),
        ({"step": "retrieve_kb", "status": "done", "lines": ["Private KB retrieval → 1 chunks"]}, 0.5),
    ):
        clock.now += after
        watch(event)
    run.finish(
        {
            "source_used": "private_kb", "trace": ["Router → KB (search: password reset)", "Private KB retrieval → 1 chunks"], "tokens": {"fast": 400, "answer": 900},
            "docs": [doc("password-policy.md", "Reset it at the portal.", title="Password policy", section="Reset", score=0.8123)],
            "citations": [{"source": "password-policy.md", "type": "kb", "title": "Password policy"}],
            "route": "kb", "query": "password reset", "public": False, "grade": "good", "retries": 0,
        },
        1234,
    )  # fmt: skip
    detail = runs.execution(last_id())
    assert (detail["status"], detail["source_used"], detail["latency_ms"], detail["web"], detail["error"]) == ("ok", "private_kb", 1234, True, None)
    assert (detail["user_id"], detail["conversation_id"], detail["tokens"], detail["tokens_by_model"]) == (USER_A, CHAT, 1300, {"fast": 400, "answer": 900})
    assert [(s["step"], s["at"], s["ms"], s["lines"]) for s in detail["steps"]] == [
        ("route_question", 100, 300, ["Router → KB (search: password reset)"]),
        ("retrieve_kb", 400, 500, ["Private KB retrieval → 1 chunks"]),
    ]
    assert detail["decision"] == {"route": "kb", "query": "password reset", "public": False, "grade": "good", "retries": 0}
    assert [(e["source"], e["kind"], e["score"], e["preview"]) for e in detail["evidence"]] == [("password-policy.md", "kb", 0.8123, "Reset it at the portal.")]
    assert detail["citations"] == [{"source": "password-policy.md", "type": "kb", "title": "Password policy"}]
    assert detail["trace"] == ["Router → KB (search: password reset)", "Private KB retrieval → 1 chunks"] and detail["recorded"] is True


def test_a_failed_run_shows_its_error_and_the_step_that_stopped(clock):
    run = audit.Run("q", clock=clock)
    run.watch(lambda event: None)({"step": "route_question", "status": "start"})
    clock.now += 0.4
    run.fail("error", RuntimeError("Pinecone could not be reached"))
    detail = runs.execution(last_id())
    assert (detail["status"], detail["source_used"], detail["error"]) == ("error", "none", "RuntimeError: Pinecone could not be reached")
    assert detail["steps"] == [{"step": "route_question", "at": 0, "ms": 400, "lines": [], "failed": True}]


def test_an_old_row_shows_what_it_has_and_says_the_rest_was_not_recorded():
    detail = runs.execution(add_old("how do I connect to the VPN?"))
    assert (detail["recorded"], detail["status"], detail["trace"]) == (False, "ok", ["Router → KB"])
    assert (detail["latency_ms"], detail["tokens"], detail["error"]) == (None, None, None)
    assert (detail["steps"], detail["decision"], detail["evidence"], detail["citations"], detail["tokens_by_model"]) == ([], {}, [], [], {})


@pytest.mark.parametrize("detail_json", ['{"steps": "oops", "decision": [1], "evidence": {}, "citations": 5}', "{ not json"])
def test_damaged_stored_json_means_not_recorded_and_never_breaks_a_page(detail_json):
    run_id = add("q", tokens={"a": 1}, detail={"steps": []})
    with closing(audit.connect()) as con, con:
        con.execute("UPDATE query_audit SET tokens_json = '[1, 2]', trace_json = '\"text\"', detail_json = ? WHERE id = ?", (detail_json, run_id))
    detail = runs.execution(run_id)
    assert (detail["tokens"], detail["steps"], detail["decision"], detail["evidence"], detail["citations"], detail["trace"]) == (None, [], {}, [], [], [])
    assert runs.executions(30, now=NOW)["items"][0]["tokens"] is None and runs.overview(30, now=NOW)["totals"]["questions"] == 1


def test_the_detail_has_exactly_the_fields_the_page_uses_and_nothing_internal():
    detail = runs.execution(add("q"))
    assert set(detail) == {
        "id", "created_at", "question", "source_used", "status", "outcome", "latency_ms", "tokens", "user_id", "web", "reviewed", "flags",
        "conversation_id", "error", "tokens_by_model", "trace", "steps", "decision", "evidence", "citations", "config_version", "recorded",
    }  # fmt: skip


# ---- reading is safe --------------------------------------------------------------------------------------------------------------


def test_a_report_cannot_change_the_log():
    add("keep me")
    for sql in (
        "DELETE FROM query_audit",
        "UPDATE query_audit SET question = 'x'",
        "INSERT INTO query_audit (created_at, question, source_used, trace_json) VALUES ('t', 'q', 's', '[]')",
        "DROP TABLE query_audit",
    ):
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            runs.read(sql)
    assert questions() == ["keep me"]


def test_a_file_from_the_first_version_is_upgraded_so_the_reports_work(audit_file):
    with closing(sqlite3.connect(audit_file)) as old, old:
        old.execute("CREATE TABLE query_audit (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, question TEXT NOT NULL, source_used TEXT NOT NULL, trace_json TEXT NOT NULL)")
        old.execute("INSERT INTO query_audit (created_at, question, source_used, trace_json) VALUES (?, 'from the first version', 'direct', '[]')", (NOW.isoformat(),))
    report = runs.overview(7, now=NOW)
    assert (report["totals"]["ok"], report["sources"]["direct"]) == (1, 1) and questions() == ["from the first version"]


# ---- the routes -----------------------------------------------------------------------------------------------------------------

STAFF_ROUTES = ["/api/staff/overview", "/api/staff/executions", "/api/staff/executions/1"]


@pytest.mark.parametrize("path", STAFF_ROUTES)
def test_the_staff_routes_need_the_admin_key(path):
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"X-Admin-Key": "wrong"}).status_code == 401
    assert client.get(path, headers={"Authorization": "Bearer a-real-looking-login-token"}).status_code == 401  # being signed in is not enough


@pytest.mark.parametrize("path", STAFF_ROUTES)
def test_the_staff_routes_are_off_when_no_admin_key_is_set_and_say_so(path, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_api_key", "")
    for headers in ({}, {"X-Admin-Key": ""}, {"X-Admin-Key": "anything"}):  # an empty key must never match an empty header
        res = client.get(path, headers=headers)
        assert res.status_code == 403 and "ADMIN_API_KEY" in res.json()["detail"]


def test_the_routes_serve_the_reports():
    run_id = add("how do I reset my password", at=datetime.now(timezone.utc), tokens={"m": 10}, user=USER_A)
    for tz in (-720, 330, 840):  # the widest zones
        overview = client.get(f"/api/staff/overview?days=7&tz={tz}", headers=ADMIN)
        assert overview.status_code == 200 and overview.json()["totals"]["questions"] == 1 and len(overview.json()["days"]) == 7
    assert client.get("/api/staff/overview", headers=ADMIN).json()["totals"]["questions"] == 1  # 30 days, UTC, by default
    listed = client.get("/api/staff/executions", params={"status": "ok", "source": "private_kb", "user": f" {USER_A[:8]} ", "q": " RESET ", "limit": 5}, headers=ADMIN).json()
    assert [item["id"] for item in listed["items"]] == [run_id] and (listed["total"], listed["next"]) == (1, None)  # spaces around a filter are ignored
    assert client.get(f"/api/staff/executions/{run_id}", headers=ADMIN).json()["question"] == "how do I reset my password"
    missing = client.get(f"/api/staff/executions/{run_id + 1}", headers=ADMIN)
    assert missing.status_code == 404 and missing.json() == {"detail": "No such execution"}


@pytest.mark.parametrize(
    "query",
    [
        "overview?days=0", "overview?days=366", "overview?days=x", "overview?tz=841", "overview?tz=-721",
        "executions?days=0", "executions?days=3651", "executions?limit=0", "executions?limit=101", "executions?before=0",
        "executions?status=bogus", "executions?source=bogus", f"executions?q={'x' * 201}", f"executions?user={'x' * 101}",
        "executions/0", "executions/abc",
    ],
)  # fmt: skip
def test_bad_input_is_refused_before_anything_is_read(query, audit_file):
    assert client.get(f"/api/staff/{query}", headers=ADMIN).status_code == 422
    assert not audit_file.exists()
