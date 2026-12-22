"""The Sessions page's data (app/control/sessions.py) and the /api/staff/sessions routes that serve it. Records are made by the real writer
(app/audit.py), so what it writes and what the page reads are tested against each other, and times are fixed so no test depends on today."""
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import audit
from app.config import get_settings
from app.control import runs, sessions
from app.main import app

client = TestClient(app)
ADMIN = {"X-Admin-Key": "secret"}
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
D = timedelta(days=1)
USER_A = "aaaaaaaa-1111-4111-8111-111111111111"
USER_B = "bbbbbbbb-2222-4222-8222-222222222222"
CHAT_1 = "11111111-aaaa-4aaa-8aaa-111111111111"
CHAT_2 = "22222222-bbbb-4bbb-8bbb-222222222222"
CHAT_3 = "33333333-cccc-4ccc-8ccc-333333333333"


@pytest.fixture(autouse=True)
def audit_file(monkeypatch, tmp_path):
    settings = get_settings()
    monkeypatch.setattr(settings, "audit_db", tmp_path / "audit.db")
    monkeypatch.setattr(settings, "admin_api_key", "secret")
    monkeypatch.setattr(settings, "audit_retention_days", 0)  # keep everything: some rows below are old on purpose
    return tmp_path / "audit.db"


def add(question="reset my password", chat=CHAT_1, *, user=USER_A, at=NOW, status="ok", source="private_kb"):
    """A record made by the real writer, then stamped with the time `at`. Returns its id."""
    audit.write_audit(question, source, ["Router → KB"], user, chat, status=status, latency_ms=1500)
    with closing(audit.connect()) as con, con:
        run_id = con.execute("SELECT MAX(id) FROM query_audit").fetchone()[0]
        con.execute("UPDATE query_audit SET created_at = ? WHERE id = ?", (at.isoformat(), run_id))
    return run_id


def add_old(question, chat, *, at=NOW):
    """A row as an earlier version wrote it: no status."""
    with closing(audit.connect()) as con, con:
        con.execute("INSERT INTO query_audit (created_at, question, source_used, trace_json, user_id, conversation_id) VALUES (?, ?, 'private_kb', '[]', ?, ?)", (at.isoformat(), question, USER_A, chat))


def titles(**filters):
    return [chat["title"] for chat in sessions.sessions(30, now=NOW, **filters)["items"]]


# ---- the list -------------------------------------------------------------------------------------------------------------------


def test_a_log_that_is_not_there_yet_gives_no_sessions_and_no_file_is_made(audit_file):
    assert sessions.sessions(now=NOW) == {"items": [], "totals": {"sessions": 0, "people": 0, "questions": 0, "failed": 0, "attention": 0}, "next": None}
    assert sessions.session(CHAT_1) is None
    assert not audit_file.exists()


def test_a_session_is_the_questions_of_one_chat_with_its_first_question_as_its_title():
    add("how do I reset my password", CHAT_1, at=NOW - 2 * D)
    add("what if it says locked", CHAT_1, at=NOW - D, status="busy", source="none")
    add("vpn is down", CHAT_2, user=USER_B, at=NOW - D)
    add("and on my phone", CHAT_1, at=NOW)
    first, second = sessions.sessions(30, now=NOW)["items"]
    assert (first["id"], first["title"], first["user_id"], first["questions"], first["failed"]) == (CHAT_1, "how do I reset my password", USER_A, 3, 1)
    assert (first["started_at"], first["last_at"]) == ((NOW - 2 * D).isoformat(), NOW.isoformat())
    assert (second["id"], second["title"], second["user_id"], second["questions"], second["failed"]) == (CHAT_2, "vpn is down", USER_B, 1, 0)


def test_a_listed_session_has_exactly_the_fields_the_page_uses():
    add()
    report = sessions.sessions(30, now=NOW)
    assert set(report) == {"items", "totals", "next"}
    assert set(report["items"][0]) == {"id", "user_id", "title", "questions", "failed", "unconfirmed", "attention", "tokens", "started_at", "last_at"}  # nothing internal, no ids of rows


def test_questions_with_no_chat_belong_to_no_session():
    add("in a chat", CHAT_1)
    add("asked before accounts", None, user=None)
    add("an empty chat id", "")
    report = sessions.sessions(30, now=NOW)
    assert [chat["title"] for chat in report["items"]] == ["in a chat"]
    assert report["totals"] == {"sessions": 1, "people": 1, "questions": 1, "failed": 0, "attention": 0}


def test_a_question_that_was_not_answered_counts_as_failed_and_an_old_row_counts_as_answered():
    add("answered", CHAT_1)
    add("busy", CHAT_1, status="busy", source="none")
    add("broke", CHAT_1, status="error", source="none")
    add("odd", CHAT_1, status="cancelled", source="none")  # a status this code does not know is not an answer
    add_old("from before statuses", CHAT_1)
    (chat,) = sessions.sessions(30, now=NOW)["items"]
    assert (chat["questions"], chat["failed"]) == (5, 3)


def test_chats_are_ordered_by_their_newest_question_and_not_by_when_they_began():
    add("first of A", CHAT_1)
    add("first of B", CHAT_2)
    add("later in A", CHAT_1)
    assert titles() == ["first of A", "first of B"]  # A began first and has the newest question
    add("later in B", CHAT_2)
    assert titles() == ["first of B", "first of A"]


def test_a_chat_is_listed_when_it_had_a_question_in_the_period_and_its_numbers_cover_the_whole_chat():
    add("old one", CHAT_1, at=NOW - 40 * D)
    add("new one", CHAT_1, at=NOW - D)
    add("only old", CHAT_2, at=NOW - 40 * D)
    week = sessions.sessions(7, now=NOW)
    assert [(chat["id"], chat["questions"], chat["started_at"]) for chat in week["items"]] == [(CHAT_1, 2, (NOW - 40 * D).isoformat())]
    assert week["totals"] == {"sessions": 1, "people": 1, "questions": 2, "failed": 0, "attention": 0}
    assert {chat["id"] for chat in sessions.sessions(90, now=NOW)["items"]} == {CHAT_1, CHAT_2}


def test_a_day_is_the_viewers_own_day():
    add("late evening in London, morning in Delhi", CHAT_1, at=datetime(2026, 12, 9, 23, 30, tzinfo=timezone.utc))
    assert sessions.sessions(1, 0, now=NOW)["totals"]["sessions"] == 0  # UTC: last evening, so not today
    assert sessions.sessions(1, 330, now=NOW)["totals"]["sessions"] == 1  # UTC+05:30: it was 05:00 this morning


def test_the_user_filter_keeps_the_chats_of_the_people_whose_id_starts_with_it():
    add("a1", CHAT_1, user=USER_A)
    add("b1", CHAT_2, user=USER_B)
    add("a2", CHAT_3, user=USER_A)
    mine = sessions.sessions(30, user=USER_A[:8], now=NOW)
    assert [chat["title"] for chat in mine["items"]] == ["a2", "a1"] and mine["totals"] == {"sessions": 2, "people": 1, "questions": 2, "failed": 0, "attention": 0}
    assert titles(user=USER_B) == ["b1"] and titles(user="nobody") == []
    assert [titles(user=text) for text in ("%", "_", "\\")] == [[], [], []]  # wildcards are plain characters: an id has none of them


def test_a_user_id_with_a_percent_sign_or_an_underscore_is_found_by_its_own_text_and_not_by_wildcards():
    add("odd one", CHAT_1, user="odd_user%100")
    add("plain one", CHAT_2, user="oddXuser5100")
    assert titles(user="odd_user%") == ["odd one"]  # the characters are searched for, not used as wildcards
    assert titles(user="odd") == ["plain one", "odd one"]


def test_the_totals_count_every_match_and_a_page_is_only_part_of_them():
    add("a1", CHAT_1, user=USER_A)
    add("a1 again", CHAT_1, user=USER_A, status="busy", source="none")
    add("b1", CHAT_2, user=USER_B)
    add("b2", CHAT_3, user=USER_B, status="error", source="none")
    page = sessions.sessions(30, limit=2, now=NOW)
    assert len(page["items"]) == 2 and page["next"] is not None
    assert page["totals"] == {"sessions": 3, "people": 2, "questions": 4, "failed": 2, "attention": 2}
    assert sessions.sessions(30, user=USER_B, now=NOW)["totals"] == {"sessions": 2, "people": 1, "questions": 2, "failed": 1, "attention": 1}


def test_pages_follow_each_other_without_gaps_or_repeats():
    chats = [f"{n}{CHAT_1[1:]}" for n in range(7)]
    for n, chat in enumerate(chats):
        add(f"q{n}", chat)
    first = sessions.sessions(30, limit=3, now=NOW)
    second = sessions.sessions(30, limit=3, before=first["next"], now=NOW)
    last = sessions.sessions(30, limit=3, before=second["next"], now=NOW)
    assert [chat["title"] for page in (first, second, last) for chat in page["items"]] == [f"q{n}" for n in range(6, -1, -1)]
    assert (first["next"] is not None, second["next"] is not None, last["next"]) == (True, True, None)
    assert last["totals"]["sessions"] == 7  # every page knows the whole count
    assert sessions.sessions(30, limit=7, now=NOW)["next"] is None  # exactly one page: nothing after it
    assert sessions.sessions(30, limit=6, now=NOW)["next"] is not None


def test_a_long_first_question_is_cut_in_the_list_and_in_a_chat():
    add("x" * 1000)
    assert titles() == ["x" * 160 + "…"]
    assert sessions.session(CHAT_1)["items"][0]["question"] == "x" * 1000  # a chat shows each question in full


def test_a_chat_is_found_by_its_outcome_its_words_and_its_dates_which_one_question_has_to_match():
    add("vpn down", CHAT_1, at=NOW - 3 * D, source="fallback")
    add("printer broken", CHAT_1, at=NOW)
    add("reset password", CHAT_2, user=USER_B, at=NOW)
    assert titles(outcome="unconfirmed") == ["vpn down"] and titles(outcome="company_docs") == ["reset password", "vpn down"]
    assert titles(text="printer") == ["vpn down"] and titles(text="printer", outcome="unconfirmed") == []  # not the same question
    today = NOW.date()
    assert titles(start=today, outcome="unconfirmed") == [] and titles(end=today - D) == ["vpn down"]


def test_the_token_filter_is_for_the_whole_chat():
    for chat, tokens in ((CHAT_1, {"a": 600}), (CHAT_1, {"a": 500}), (CHAT_2, {"a": 900})):
        audit.write_audit("q", "private_kb", [], USER_A, chat, status="ok", tokens=tokens)
    found = sessions.sessions(30, min_tokens=1000)
    assert [(chat["id"], chat["tokens"]) for chat in found["items"]] == [(CHAT_1, 1100)]


def test_a_chat_needs_attention_until_its_problems_are_reviewed():
    broke = add("broke", CHAT_1, status="error", source="none")
    add("fine", CHAT_2)
    (chat,) = sessions.sessions(30, now=NOW, outcome="attention")["items"]
    assert (chat["id"], chat["attention"]) == (CHAT_1, 1)
    audit.set_reviewed(broke, True)
    assert sessions.sessions(30, now=NOW, outcome="attention")["items"] == []
    assert sessions.sessions(30, now=NOW, outcome="problem")["items"][0]["attention"] == 0  # still a problem, but looked at


def test_the_sessions_add_up_to_the_overview():
    for n, status in enumerate(["ok", "ok", "busy", "error", "ok"]):
        add(f"q{n}", CHAT_1 if n < 3 else CHAT_2, status=status, source="none" if status != "ok" else "direct")
    totals, overview = sessions.sessions(30, now=NOW)["totals"], runs.overview(30, now=NOW)["totals"]
    assert (totals["questions"], totals["failed"]) == (overview["questions"], overview["busy"] + overview["error"])


# ---- one session ----------------------------------------------------------------------------------------------------------------


def test_one_session_lists_its_questions_oldest_first_as_the_executions_list_shows_them_with_flags():
    ids = [add("first", at=NOW - 2 * D), add("second", at=NOW - D, status="busy", source="none"), add("third")]
    add("another chat", CHAT_2, user=USER_B)
    chat = sessions.session(CHAT_1)
    assert set(chat) == {"id", "user_id", "title", "questions", "failed", "unconfirmed", "attention", "tokens", "started_at", "last_at", "truncated", "items"}
    assert (chat["id"], chat["user_id"], chat["title"], chat["questions"], chat["failed"], chat["attention"], chat["truncated"]) == (CHAT_1, USER_A, "first", 3, 1, 1, False)
    assert (chat["started_at"], chat["last_at"]) == ((NOW - 2 * D).isoformat(), NOW.isoformat())
    assert [item["id"] for item in chat["items"]] == ids and [item["question"] for item in chat["items"]] == ["first", "second", "third"]
    listed = runs.executions(30, text="second", now=NOW)["items"][0]
    assert chat["items"][1] == {**listed, "flags": [], "error": None}  # the same fields, so the page draws them with the same code


def test_a_chat_with_more_questions_than_are_listed_shows_the_first_ones_and_says_so(monkeypatch):
    for n in range(5):
        add(f"q{n}")
    monkeypatch.setattr(sessions, "SHOWN", 3)
    chat = sessions.session(CHAT_1)
    assert ([item["question"] for item in chat["items"]], chat["questions"], chat["truncated"]) == (["q0", "q1", "q2"], 5, True)  # the facts are about the whole chat
    monkeypatch.setattr(sessions, "SHOWN", 5)
    assert sessions.session(CHAT_1)["truncated"] is False


def test_a_chat_that_is_not_there_is_none():
    add()
    assert sessions.session(CHAT_2) is None and sessions.session("") is None


# ---- reading is safe, and the routes --------------------------------------------------------------------------------------------


def test_the_reports_only_read():
    add("keep me")
    sessions.sessions(30, now=NOW)
    sessions.session(CHAT_1)
    with closing(sqlite3.connect(get_settings().audit_db)) as con:
        assert con.execute("SELECT COUNT(*) FROM query_audit").fetchone()[0] == 1


SESSION_ROUTES = ["/api/staff/sessions", f"/api/staff/sessions/{CHAT_1}"]


@pytest.mark.parametrize("path", SESSION_ROUTES)
def test_the_session_routes_need_the_admin_key(path):
    add()
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"X-Admin-Key": "wrong"}).status_code == 401
    assert client.get(path, headers={"Authorization": "Bearer a-real-looking-login-token"}).status_code == 401  # being signed in is not enough


@pytest.mark.parametrize("path", SESSION_ROUTES)
def test_the_session_routes_are_off_when_no_admin_key_is_set_and_say_so(path, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_api_key", "")
    for headers in ({}, {"X-Admin-Key": ""}, {"X-Admin-Key": "anything"}):  # an empty key must never match an empty header
        res = client.get(path, headers=headers)
        assert res.status_code == 403 and "ADMIN_API_KEY" in res.json()["detail"]


def test_the_routes_serve_the_reports():
    add("how do I reset my password", at=datetime.now(timezone.utc))
    add("and then?", at=datetime.now(timezone.utc))
    listed = client.get("/api/staff/sessions", params={"user": f" {USER_A[:8]} ", "limit": 5, "days": 7, "tz": 330}, headers=ADMIN).json()
    assert [(chat["id"], chat["questions"]) for chat in listed["items"]] == [(CHAT_1, 2)] and listed["next"] is None  # spaces around a filter are ignored
    assert listed["totals"]["sessions"] == 1
    one = client.get(f"/api/staff/sessions/{CHAT_1}", headers=ADMIN)
    assert one.status_code == 200 and [item["question"] for item in one.json()["items"]] == ["how do I reset my password", "and then?"]
    missing = client.get(f"/api/staff/sessions/{CHAT_2}", headers=ADMIN)
    assert missing.status_code == 404 and missing.json() == {"detail": "No such session"}


@pytest.mark.parametrize(
    "query",
    [
        "sessions?days=0", "sessions?days=3651", "sessions?days=x", "sessions?tz=841", "sessions?tz=-721", "sessions?limit=0", "sessions?limit=101",
        "sessions?before=0", f"sessions?user={'x' * 101}", f"sessions/{'x' * 65}", "sessions?outcome=bogus", "sessions?start=yesterday",
        "sessions?start=1999-12-31", "sessions?end=2100-01-02", "sessions?min_tokens=-1",
    ],
)  # fmt: skip
def test_bad_input_is_refused_before_anything_is_read(query, audit_file):
    assert client.get(f"/api/staff/{query}", headers=ADMIN).status_code == 422
    assert not audit_file.exists()
