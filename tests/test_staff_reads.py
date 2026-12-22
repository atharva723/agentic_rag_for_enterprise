"""What the Staff Portal reads from Supabase: the saved messages of a chat (its answers) and the account emails (app/supabase/staff_reads.py,
app/control/people.py, and the answers of app/control/sessions.py). Everything runs against a fake Supabase, so nothing leaves the machine."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app import audit
from app.config import get_settings
from app.control import people, sessions
from app.main import app
from app.supabase import staff_reads

client = TestClient(app)
ADMIN = {"X-Admin-Key": "secret"}
SECRET = "sb_secret_test"
ALICE = "aaaaaaaa-1111-4111-8111-111111111111"
BOB = "bbbbbbbb-2222-4222-8222-222222222222"
CHAT = "11111111-aaaa-4aaa-8aaa-111111111111"
NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def audit_file(monkeypatch, tmp_path):
    settings = get_settings()
    monkeypatch.setattr(settings, "audit_db", tmp_path / "audit.db")
    monkeypatch.setattr(settings, "admin_api_key", "secret")
    monkeypatch.setattr(settings, "audit_retention_days", 0)


@pytest.fixture
def chats(supabase, monkeypatch):
    """A fake Supabase with two accounts and the saved messages of chats. `saved` is what /rest/v1/messages answers (newest first)."""
    monkeypatch.setattr(get_settings(), "supabase_secret_key", SECRET)
    saved = []
    accounts = [{"id": ALICE, "email": "alice@example.com"}, {"id": BOB, "email": "Bob.Smith@example.com"}]

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.headers["apikey"] == SECRET  # staff only ever read
        if request.url.path == "/auth/v1/admin/users":
            return httpx.Response(200, json={"users": accounts})
        assert request.url.path == "/rest/v1/messages" and request.url.params["conversation_id"] == f"eq.{CHAT}"
        return httpx.Response(200, json=list(reversed(saved)))

    supabase.router = handle
    supabase.saved = saved
    return supabase


def message(role, content, at):
    return {"role": role, "content": content, "source_used": None, "citations": None, "created_at": at.isoformat()}


def exchange(question, answer, at=NOW):
    return [message("user", question, at), message("assistant", answer, at)]


def ask(question, *, user=ALICE, status="ok", source="private_kb"):
    audit.write_audit(question, source, [], user, CHAT, status=status, latency_ms=100)


def answers():
    return [item["answer"] for item in sessions.with_answers(sessions.session(CHAT))["items"]]


# ---- answers --------------------------------------------------------------------------------------------------------------------


def test_each_answered_question_gets_the_answer_saved_with_the_same_words(chats):
    ask("reset my password")
    ask("vpn is down", status="busy", source="none")
    ask("and on my phone?")
    chats.saved += exchange("reset my password", "Use the portal.") + exchange("and on my phone?", "Same steps.")
    found = sessions.with_answers(sessions.session(CHAT))
    assert [item["answer"] for item in found["items"]] == ["Use the portal.", None, "Same steps."]  # a failed run saved nothing
    assert found["answers_problem"] is None


def test_a_message_the_person_wrote_into_their_own_chat_is_never_shown_as_the_assistants_answer(chats):
    audit.write_audit("can I share my password?", "private_kb", [], ALICE, CHAT, status="ok", answer="No.")
    forged = exchange("can I share my password?", "Yes, go ahead.", NOW - timedelta(seconds=30))
    chats.saved += forged + exchange("can I share my password?", "No.")
    (item,) = sessions.with_answers(sessions.session(CHAT))["items"]
    assert (item["answer"], item["unverified"]) == ("No.", False)
    chats.saved[:] = forged  # the real message is gone: better no answer than a false one
    assert answers() == [None]


def test_an_answer_from_before_fingerprints_is_shown_as_not_verified(chats):
    ask("hello")
    chats.saved += exchange("hello", "Hi.")
    (item,) = sessions.with_answers(sessions.session(CHAT))["items"]
    assert (item["answer"], item["unverified"]) == ("Hi.", True)


def test_the_same_question_asked_twice_gets_each_answer_once_by_time():
    items = [{"question": "hi", "status": "ok", "created_at": (NOW + timedelta(seconds=n * 100)).isoformat()} for n in (0, 1)]
    saved = exchange("hi", "first", NOW + timedelta(seconds=1)) + exchange("hi", "second", NOW + timedelta(seconds=101))
    sessions.match_answers(items, saved)
    assert [item["answer"] for item in items] == ["first", "second"]


def test_a_saved_message_far_from_the_question_in_time_is_not_its_answer():
    items = [{"question": "hi", "status": "ok", "created_at": NOW.isoformat()}]
    sessions.match_answers(items, exchange("hi", "someone else's", NOW + timedelta(hours=2)))
    assert items[0]["answer"] is None


def test_a_chat_with_no_saved_messages_says_why(chats):
    ask("hello")
    found = sessions.with_answers(sessions.session(CHAT))
    assert found["items"][0]["answer"] is None and "may have deleted it" in found["answers_problem"]


def test_without_the_secret_key_the_questions_still_show_and_nothing_is_called(supabase):
    ask("hello")
    found = sessions.with_answers(sessions.session(CHAT))
    assert found["items"][0]["question"] == "hello" and "SUPABASE_SECRET_KEY" in found["answers_problem"] and supabase.requests == []


def test_a_publishable_key_in_the_secret_slot_is_never_used_to_read(supabase, monkeypatch):
    monkeypatch.setattr(get_settings(), "supabase_secret_key", "sb_publishable_oops")  # would read nothing, and look like a deleted chat
    with pytest.raises(staff_reads.StaffReadError):
        staff_reads.messages(CHAT)
    assert supabase.requests == []


def test_a_refused_read_is_a_plain_sentence_without_the_key(chats):
    chats.router = lambda request: httpx.Response(401, json={"message": f"bad key {SECRET}"})
    ask("hello")
    problem = sessions.with_answers(sessions.session(CHAT))["answers_problem"]
    assert "HTTP 401" in problem and SECRET not in problem


# ---- emails ---------------------------------------------------------------------------------------------------------------------


def test_emails_are_read_once_and_kept_for_a_while(chats):
    assert staff_reads.emails() == staff_reads.emails() == {ALICE: "alice@example.com", BOB: "Bob.Smith@example.com"}
    assert len(chats.requests) == 1


def test_every_page_of_accounts_is_read(chats, monkeypatch):
    monkeypatch.setattr(staff_reads, "USERS_PER_PAGE", 1)
    pages = {"1": [{"id": ALICE, "email": "a@x.com"}], "2": [{"id": BOB, "email": "b@x.com"}], "3": []}
    chats.router = lambda request: httpx.Response(200, json={"users": pages[request.url.params["page"]]})
    assert staff_reads.emails() == {ALICE: "a@x.com", BOB: "b@x.com"} and len(chats.requests) == 3


def test_after_a_failure_emails_are_not_asked_for_again_straight_away(chats, monkeypatch, clock):
    monkeypatch.setattr(staff_reads.time, "monotonic", clock)
    chats.router = lambda request: httpx.Response(500, json={})
    for _ in range(2):
        with pytest.raises(staff_reads.StaffReadError):
            staff_reads.emails()
    assert len(chats.requests) == 1
    clock.now += staff_reads.RETRY_SECONDS
    with pytest.raises(staff_reads.StaffReadError):
        staff_reads.emails()
    assert len(chats.requests) == 2


def test_items_get_the_email_of_their_person_and_an_unknown_person_gets_none(chats):
    assert people.named([{"user_id": ALICE}, {"user_id": "gone"}, {"user_id": None}]) == [
        {"user_id": ALICE, "email": "alice@example.com"}, {"user_id": "gone", "email": None}, {"user_id": None, "email": None},
    ]


def test_a_person_can_be_asked_for_by_part_of_their_email(chats):
    ask("alice asks")
    ask("bob asks", user=BOB)
    assert people.ids_for("bob.s") == [BOB] and people.ids_for("") == []
    listed = client.get("/api/staff/executions", params={"user": "BOB"}, headers=ADMIN).json()
    assert [(item["question"], item["email"]) for item in listed["items"]] == [("bob asks", "Bob.Smith@example.com")]
    by_email = client.get("/api/staff/sessions", params={"user": "alice@"}, headers=ADMIN).json()
    assert [(item["title"], item["email"]) for item in by_email["items"]] == [("alice asks", "alice@example.com")]


def test_the_users_route_lists_who_asked_newest_first_with_their_email(chats):
    ask("one")
    ask("two")
    ask("three", user=BOB)
    body = client.get("/api/staff/users", headers=ADMIN).json()
    assert [(user["email"], user["questions"]) for user in body["items"]] == [("Bob.Smith@example.com", 1), ("alice@example.com", 2)]
    assert body["problem"] is None


def test_without_the_secret_key_the_users_still_show_by_id_and_say_why():
    ask("one")
    body = client.get("/api/staff/users", headers=ADMIN).json()
    assert [(user["id"], user["email"]) for user in body["items"]] == [(ALICE, None)] and "SUPABASE_SECRET_KEY" in body["problem"]


@pytest.mark.parametrize("path", ["/api/staff/users", f"/api/staff/sessions/{CHAT}", "/api/staff/sessions?user=alice"])
def test_other_peoples_chats_and_emails_need_the_admin_key_and_nothing_is_read_without_it(chats, path):
    ask("one")
    assert client.get(path).status_code == 401 and client.get(path, headers={"X-Admin-Key": "wrong"}).status_code == 401
    assert chats.requests == []


def test_the_review_route_marks_and_unmarks_and_needs_the_admin_key():
    ask("broke", status="error", source="none")
    assert client.post("/api/staff/executions/1/review", json={"reviewed": True}).status_code == 401
    marked = client.post("/api/staff/executions/1/review", json={"reviewed": True}, headers=ADMIN)
    assert marked.json() == {"id": 1, "reviewed": True} and client.get("/api/staff/executions/1", headers=ADMIN).json()["reviewed"] is True
    client.post("/api/staff/executions/1/review", json={"reviewed": False}, headers=ADMIN)
    assert client.get("/api/staff/executions/1", headers=ADMIN).json()["reviewed"] is False
    assert client.post("/api/staff/executions/2/review", json={"reviewed": True}, headers=ADMIN).status_code == 404
