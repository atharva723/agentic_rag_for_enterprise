"""The Failures page's data (app/control/failures.py) and the /api/staff/failures route that serves it. Records are made by the real writer
(app/audit.py), so what it writes and what the page reads are tested against each other, and times are fixed so no test depends on today."""
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import audit
from app.config import get_settings
from app.control import failures, runs
from app.main import app

client = TestClient(app)
ADMIN = {"X-Admin-Key": "secret"}
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
D = timedelta(days=1)
USER_A = "aaaaaaaa-1111-4111-8111-111111111111"
USER_B = "bbbbbbbb-2222-4222-8222-222222222222"
STEPS_WEB = [
    {"step": "retrieve_kb", "at": 0, "ms": 300, "lines": ["Private KB retrieval → 4 chunks"]},
    {"step": "search_web", "at": 300, "ms": 900, "lines": ["Web search → 3 results"]},
    {"step": "rewrite_query", "at": 1200, "ms": 200, "lines": ["Query rewritten → vpn"]},
]


@pytest.fixture(autouse=True)
def audit_file(monkeypatch, tmp_path):
    settings = get_settings()
    monkeypatch.setattr(settings, "audit_db", tmp_path / "audit.db")
    monkeypatch.setattr(settings, "admin_api_key", "secret")
    monkeypatch.setattr(settings, "audit_retention_days", 0)  # keep everything: some rows below are old on purpose
    return tmp_path / "audit.db"


def add(question="reset my password", *, at=NOW, status="ok", source="private_kb", user=USER_A, error=None, detail=None):
    """A record made by the real writer, then stamped with the time `at`. Returns its id."""
    audit.write_audit(question, source, ["Router → KB"], user, None, status=status, latency_ms=1500, error=error, detail=detail)
    with closing(audit.connect()) as con, con:
        run_id = con.execute("SELECT MAX(id) FROM query_audit").fetchone()[0]
        con.execute("UPDATE query_audit SET created_at = ? WHERE id = ?", (at.isoformat(), run_id))
    return run_id


def add_old(question, source, *, status=None):
    """A row as an earlier version wrote it: no status (or an empty one)."""
    with closing(audit.connect()) as con, con:
        con.execute("INSERT INTO query_audit (created_at, question, source_used, trace_json, status) VALUES (?, ?, ?, '[]', ?)", (NOW.isoformat(), question, source, status))


def broke(question="broke", error="ValueError: boom", **extra):
    return add(question, status="error", source="none", error=error, **extra)


def busy(question="busy", **extra):
    return add(question, status="busy", source="none", error="RateLimitError: Error code: 429", **extra)


def not_confirmed(question="not confirmed", **extra):
    return add(question, source="fallback", **extra)


def listed(**filters):
    return [(item["question"], item["kind"]) for item in failures.failures(30, now=NOW, **filters)["items"]]


# ---- what counts as a failure ---------------------------------------------------------------------------------------------------


def test_a_log_that_is_not_there_yet_gives_an_empty_report_and_no_file_is_made(audit_file):
    assert failures.failures(now=NOW) == {"items": [], "total": 0, "next": None, "counts": {"busy": 0, "error": 0, "unconfirmed": 0}, "reasons": [], "truncated": False}
    assert not audit_file.exists()


def test_a_failure_is_a_run_with_no_answer_or_an_answer_that_says_it_is_not_confirmed():
    add("answered from the documents")
    add("answered from the web", source="web_search")
    add("just chat", source="direct")
    busy()
    broke()
    not_confirmed()
    report = failures.failures(30, now=NOW)
    assert listed() == [("not confirmed", "unconfirmed"), ("broke", "error"), ("busy", "busy")]  # newest first
    assert report["counts"] == {"busy": 1, "error": 1, "unconfirmed": 1} and report["total"] == 3


def test_an_old_row_without_a_status_was_answered_so_only_its_path_can_make_it_a_failure():
    add_old("old and answered", "private_kb")
    add_old("old and not confirmed", "fallback")
    add_old("an empty status is answered too", "direct", status="")
    add_old("an empty status and not confirmed", "fallback", status="")
    assert listed() == [("an empty status and not confirmed", "unconfirmed"), ("old and not confirmed", "unconfirmed")]


def test_a_status_this_code_does_not_know_is_an_error_like_in_the_overview():
    add("odd", status="cancelled", source="none")
    assert listed() == [("odd", "error")]
    assert runs.overview(30, now=NOW)["totals"]["error"] == 1


def test_the_failure_numbers_are_the_overviews():
    for _ in range(2):
        busy()
    broke()
    for _ in range(3):
        not_confirmed()
    add("fine")
    counts, overview = failures.failures(30, now=NOW)["counts"], runs.overview(30, now=NOW)
    assert counts["busy"] + counts["error"] == overview["totals"]["busy"] + overview["totals"]["error"] == 3  # the Overview's "failed responses"
    assert counts["unconfirmed"] == overview["sources"]["fallback"] == 3  # and its "failed retrievals"


# ---- the filters ----------------------------------------------------------------------------------------------------------------


def test_the_kind_keeps_only_the_failed_responses_or_only_the_failed_retrievals_and_the_counts_ignore_it():
    busy()
    broke()
    not_confirmed()
    assert listed(kind="responses") == [("broke", "error"), ("busy", "busy")]
    assert listed(kind="retrievals") == [("not confirmed", "unconfirmed")]
    responses, retrievals = failures.failures(30, kind="responses", now=NOW), failures.failures(30, kind="retrievals", now=NOW)
    assert (responses["total"], retrievals["total"]) == (2, 1)
    assert responses["counts"] == retrievals["counts"] == {"busy": 1, "error": 1, "unconfirmed": 1}  # the tabs of the page always show every kind


def test_the_user_filter_keeps_the_failures_of_the_people_whose_id_starts_with_it():
    broke("a broke", user=USER_A)
    not_confirmed("b not confirmed", user=USER_B)
    busy("a busy", user=USER_A)
    mine = failures.failures(30, user=USER_A[:8], now=NOW)
    assert [item["question"] for item in mine["items"]] == ["a busy", "a broke"]
    assert mine["counts"] == {"busy": 1, "error": 1, "unconfirmed": 0} and mine["total"] == 2  # the counts follow the user as well
    assert listed(user="nobody") == [] and [listed(user=text) for text in ("%", "_", "\\")] == [[], [], []]  # wildcards are plain characters


def test_a_user_id_with_a_percent_sign_or_an_underscore_is_found_by_its_own_text_and_not_by_wildcards():
    broke("odd one", user="odd_user%100")
    broke("plain one", user="oddXuser5100")
    assert listed(user="odd_user%") == [("odd one", "error")]  # the characters are searched for, not used as wildcards
    assert listed(user="odd") == [("plain one", "error"), ("odd one", "error")]


def test_the_period_is_whole_calendar_days_in_the_viewers_own_zone():
    broke("inside", at=NOW - 6 * D)
    broke("outside", at=NOW - 8 * D)
    assert [item["question"] for item in failures.failures(7, now=NOW)["items"]] == ["inside"]
    assert len(failures.failures(30, now=NOW)["items"]) == 2
    add("late evening in London, morning in Delhi", status="error", source="none", at=datetime(2026, 12, 9, 23, 30, tzinfo=timezone.utc))
    assert failures.failures(1, 0, now=NOW)["total"] == 0 and failures.failures(1, 330, now=NOW)["total"] == 1


def test_pages_follow_each_other_without_gaps_or_repeats_and_keep_the_kind():
    for n in range(7):
        broke(f"e{n}")
        not_confirmed(f"n{n}")
    first = failures.failures(30, kind="responses", limit=3, now=NOW)
    second = failures.failures(30, kind="responses", limit=3, before=first["next"], now=NOW)
    last = failures.failures(30, kind="responses", limit=3, before=second["next"], now=NOW)
    assert [item["question"] for page in (first, second, last) for item in page["items"]] == [f"e{n}" for n in range(6, -1, -1)]
    assert (first["next"] is not None, second["next"] is not None, last["next"], last["total"]) == (True, True, None, 7)
    assert failures.failures(30, kind="responses", limit=7, now=NOW)["next"] is None  # exactly one page: nothing after it


# ---- the reasons ----------------------------------------------------------------------------------------------------------------


def test_the_reasons_group_busy_and_not_confirmed_and_each_kind_of_error_most_common_first():
    for _ in range(3):
        busy()
    broke("e1", "ValueError: bad value")
    broke("e2", "ValueError: another one")
    broke("e3", "KeyError: 'x'")
    broke("e4", None)  # no reason was recorded
    broke("e5", "Something went wrong here")  # no kind in front of it
    for _ in range(2):
        not_confirmed()
    assert failures.failures(30, now=NOW)["reasons"] == [
        {"kind": "busy", "reason": "busy", "count": 3},
        {"kind": "error", "reason": "ValueError", "count": 2},
        {"kind": "error", "reason": "unknown", "count": 2},
        {"kind": "unconfirmed", "reason": "unconfirmed", "count": 2},
        {"kind": "error", "reason": "KeyError", "count": 1},
    ]


def test_the_reasons_are_those_of_the_kind_asked_for():
    busy()
    broke()
    not_confirmed()
    assert [r["kind"] for r in failures.failures(30, kind="retrievals", now=NOW)["reasons"]] == ["unconfirmed"]
    assert sorted(r["kind"] for r in failures.failures(30, kind="responses", now=NOW)["reasons"]) == ["busy", "error"]


def test_only_the_most_common_reasons_are_listed(monkeypatch):
    for name, times in (("AError", 3), ("BError", 2), ("CError", 1)):
        for _ in range(times):
            broke(error=f"{name}: x")
    monkeypatch.setattr(failures, "REASONS", 2)
    assert [(r["reason"], r["count"]) for r in failures.failures(30, now=NOW)["reasons"]] == [("AError", 3), ("BError", 2)]


# ---- what each failure adds -----------------------------------------------------------------------------------------------------


def test_a_failed_response_says_which_step_it_stopped_at_and_why():
    detail = {"steps": [{"step": "route_question", "at": 0, "ms": 10, "lines": ["Router"]}, {"step": "generate_answer", "at": 10, "ms": 50, "lines": [], "failed": True}]}
    broke("stopped", "ValueError: boom", detail=detail)
    (item,) = failures.failures(30, now=NOW)["items"]
    assert (item["step"], item["error"], item["kind"], item["status"]) == ("generate_answer", "ValueError: boom", "error", "error")
    assert (item["web_searched"], item["rewrites"]) == (None, None)  # those are for a not-confirmed answer


def test_a_not_confirmed_answer_says_whether_the_web_was_searched_and_how_often_the_search_was_rewritten():
    not_confirmed("tried the web", detail={"steps": STEPS_WEB, "decision": {"grade": "weak", "retries": 1}})
    not_confirmed("documents only", detail={"steps": STEPS_WEB[:1], "decision": {"grade": "weak", "retries": 0}})
    not_confirmed("old row")  # from before details were kept
    found = {item["question"]: item for item in failures.failures(30, now=NOW)["items"]}
    assert [(found[q]["web_searched"], found[q]["rewrites"], found[q]["step"]) for q in ("tried the web", "documents only", "old row")] == [(True, 1, None), (False, 0, None), (None, None, None)]


@pytest.mark.parametrize(
    "stored",
    [
        "not json at all",
        "[]",
        '{"steps": "nope", "decision": []}',
        '{"steps": [1, "a", null, {"step": 5, "failed": true}], "decision": {"retries": true}}',
        '{"steps": [{"step": "search_web"}], "decision": {"retries": "two"}}',
    ],
)
def test_a_damaged_record_means_not_recorded_and_never_breaks_the_page(stored):
    for make in (not_confirmed, broke):
        run_id = make()
        with closing(audit.connect()) as con, con:
            con.execute("UPDATE query_audit SET detail_json = ? WHERE id = ?", (stored, run_id))
    error, unconfirmed = failures.failures(30, now=NOW)["items"]  # newest first: the one that broke, then the one that was not confirmed
    assert unconfirmed["rewrites"] is None and error["step"] is None  # a count that is not a whole number, a step that is not a name: not recorded


def test_a_listed_failure_has_exactly_the_fields_the_page_uses_and_a_long_question_is_cut():
    not_confirmed("x" * 1000)
    (item,) = failures.failures(30, now=NOW)["items"]
    assert set(item) == {
        "id", "created_at", "question", "source_used", "status", "outcome", "latency_ms", "tokens", "user_id", "conversation_id", "web", "reviewed",
        "kind", "error", "step", "web_searched", "rewrites",
    }  # fmt: skip
    assert item["question"] == "x" * 300 + "…" and item["source_used"] == "fallback" and item["status"] == "ok"  # a failed retrieval WAS answered


def test_a_period_with_more_failures_than_it_reads_is_cut_at_the_newest_and_says_so(monkeypatch):
    for n in range(5):
        not_confirmed(f"n{n}")
    monkeypatch.setattr(runs, "MAX_SCAN", 4)
    report = failures.failures(30, now=NOW)
    assert (report["truncated"], report["total"], [item["question"] for item in report["items"]]) == (True, 4, ["n4", "n3", "n2", "n1"])
    monkeypatch.setattr(runs, "MAX_SCAN", 5)
    assert failures.failures(30, now=NOW)["truncated"] is False


def test_a_row_the_clean_up_deleted_between_the_two_reads_is_skipped(monkeypatch):
    broke()
    real = runs.read
    monkeypatch.setattr(runs, "read", lambda sql, params=(): [] if "detail_json" in sql else real(sql, params))
    report = failures.failures(30, now=NOW)
    assert report["items"] == [] and report["total"] == 1


# ---- the route ------------------------------------------------------------------------------------------------------------------


def test_the_route_needs_the_admin_key():
    broke()
    assert client.get("/api/staff/failures").status_code == 401
    assert client.get("/api/staff/failures", headers={"X-Admin-Key": "wrong"}).status_code == 401
    assert client.get("/api/staff/failures", headers={"Authorization": "Bearer a-real-looking-login-token"}).status_code == 401  # being signed in is not enough


def test_the_route_is_off_when_no_admin_key_is_set_and_says_so(monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_api_key", "")
    for headers in ({}, {"X-Admin-Key": ""}, {"X-Admin-Key": "anything"}):  # an empty key must never match an empty header
        res = client.get("/api/staff/failures", headers=headers)
        assert res.status_code == 403 and "ADMIN_API_KEY" in res.json()["detail"]


def test_the_route_serves_the_report():
    now = datetime.now(timezone.utc)
    broke("it broke", at=now, user=USER_A)
    not_confirmed("it was not confirmed", at=now, user=USER_A)
    res = client.get("/api/staff/failures", params={"kind": "responses", "user": f" {USER_A[:8]} ", "limit": 5, "days": 7, "tz": 330}, headers=ADMIN)
    body = res.json()
    assert res.status_code == 200 and [item["question"] for item in body["items"]] == ["it broke"] and (body["total"], body["next"]) == (1, None)
    assert body["counts"] == {"busy": 0, "error": 1, "unconfirmed": 1} and body["truncated"] is False


@pytest.mark.parametrize(
    "query",
    ["days=0", "days=3651", "days=x", "tz=841", "tz=-721", "limit=0", "limit=101", "before=0", "kind=bogus", "kind=unconfirmed", f"user={'x' * 101}"],
)  # fmt: skip
def test_bad_input_is_refused_before_anything_is_read(query, audit_file):
    assert client.get(f"/api/staff/failures?{query}", headers=ADMIN).status_code == 422
    assert not audit_file.exists()
