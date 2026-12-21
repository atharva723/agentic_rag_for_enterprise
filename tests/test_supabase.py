import base64
import json

import httpx
import pytest

from app.config import get_settings
from app.supabase import client, health
from app.supabase.client import SupabaseError

SECRET = "sb_secret_test"


def test_a_call_from_nobody_sends_the_publishable_key_in_apikey_and_no_token(supabase):
    client.request("GET", "/rest/v1/conversations", params={"select": "id"})
    (sent,) = supabase.requests
    assert str(sent.url) == "https://abc.supabase.co/rest/v1/conversations?select=id"
    assert sent.headers["apikey"] == supabase.publishable
    assert "authorization" not in sent.headers  # the new sb_ keys are not tokens


def test_a_signed_in_call_adds_the_users_token_and_keeps_the_callers_own_headers(supabase):
    client.request("POST", "/rest/v1/messages", token="user-token", json=[{"content": "hi"}], headers={"Prefer": "return=representation"})
    (sent,) = supabase.requests
    assert sent.headers["apikey"] == supabase.publishable and sent.headers["authorization"] == "Bearer user-token"
    assert sent.headers["prefer"] == "return=representation" and json.loads(sent.content) == [{"content": "hi"}]


def test_the_secret_key_is_used_only_when_the_caller_passes_it_in(supabase):
    client.request("GET", "/auth/v1/admin/users", key=SECRET)
    client.request("GET", "/auth/v1/settings")
    secret_call, normal_call = supabase.requests
    assert secret_call.headers["apikey"] == SECRET and "authorization" not in secret_call.headers
    assert normal_call.headers["apikey"] == supabase.publishable


def test_an_old_style_key_is_a_token_so_it_is_sent_both_ways():
    assert client.headers("eyJhbGciOi.old.key") == {"apikey": "eyJhbGciOi.old.key", "Authorization": "Bearer eyJhbGciOi.old.key"}


def test_an_error_status_is_returned_for_the_caller_to_judge(supabase):
    supabase.status, supabase.payload = 401, {"code": "42501", "message": "permission denied for table conversations"}
    assert client.request("GET", "/rest/v1/conversations").status_code == 401


def test_it_refuses_to_call_when_supabase_is_not_set_up(supabase, monkeypatch):
    monkeypatch.setattr(get_settings(), "supabase_url", "")
    with pytest.raises(SupabaseError, match="SUPABASE_URL"):
        client.request("GET", "/auth/v1/settings")
    assert supabase.requests == []


def test_an_unreachable_supabase_is_a_plain_error_that_never_contains_the_key(supabase):
    supabase.error = httpx.ConnectError("boom")
    with pytest.raises(SupabaseError) as caught:
        client.request("GET", "/auth/v1/settings")
    assert "ConnectError" in str(caught.value) and supabase.publishable not in str(caught.value)


def old_style_key(role):
    part = base64.urlsafe_b64encode(json.dumps({"role": role}).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJIUzI1NiJ9.{part}.signature"


@pytest.mark.parametrize(
    "key, expected",
    [
        ("sb_publishable_x", "publishable"),
        ("sb_secret_x", "secret"),
        (old_style_key("anon"), "publishable"),
        (old_style_key("service_role"), "secret"),
        ("not a key", "unknown"),
        ("a.b.c", "unknown"),
    ],
)
def test_a_publishable_key_is_told_apart_from_a_secret_key(key, expected):
    """A secret key pasted into the publishable slot would be handed to every visitor of the sign-in page, so it must be caught."""
    assert client.key_kind(key) == expected


# ---- health.status(): what the staff health page reads ----------------------------------------------------------------------------


def project(**changes):
    """What /auth/v1/settings says: email sign-in on, sign-ups open, email confirmation on."""
    return {"external": {"email": True}, "disable_signup": False, "mailer_autoconfirm": False, **changes}


def answers(supabase, settings=(200, None), tables=(401, {"code": "42501", "message": "permission denied for table conversations"})):
    """Set what the project answers to the two calls the check makes: its settings, and the chat table as nobody."""
    settings = (settings[0], project() if settings[1] is None else settings[1])

    def route(request):
        status, body = settings if request.url.path == "/auth/v1/settings" else tables
        return httpx.Response(status, json=body)

    supabase.router = route


def test_the_project_is_read_with_two_gets_made_as_nobody(supabase):
    answers(supabase)
    assert health.status() == {"email_login": True, "sign_ups_open": True, "email_confirmation": True, "chat_tables": "ok"}
    paths = [(r.method, r.url.path) for r in supabase.requests]
    assert paths == [("GET", "/auth/v1/settings"), ("GET", "/rest/v1/conversations")]
    assert all(r.headers["apikey"] == supabase.publishable and "authorization" not in r.headers for r in supabase.requests)  # no key but the publishable one


@pytest.mark.parametrize(
    "changes, expected",
    [
        ({"disable_signup": True}, {"sign_ups_open": False}),
        ({"mailer_autoconfirm": True}, {"email_confirmation": False}),
        ({"external": {"email": False}}, {"email_login": False}),
        ({"external": {}}, {"email_login": False}),
    ],
)
def test_what_the_project_says_about_sign_in_is_passed_on(supabase, changes, expected):
    answers(supabase, settings=(200, project(**changes)))
    found = health.status()
    assert {key: found[key] for key in expected} == expected


@pytest.mark.parametrize(
    "tables, expected",
    [
        ((404, {"code": "PGRST205"}), "missing"),
        ((401, {"code": "42501"}), "ok"),
        ((403, {}), "ok"),
        ((200, []), "ok"),  # row-level security gives nobody an empty answer: also right
        ((200, [{"id": "a-chat"}]), "open"),  # someone who is not signed in can read chats: that must never be called fine
        ((500, {}), "unknown"),
        ((418, {}), "unknown"),
    ],
)
def test_the_chat_tables_are_missing_closed_or_open(supabase, tables, expected):
    answers(supabase, tables=tables)
    assert health.status()["chat_tables"] == expected


def test_a_chat_table_reply_that_is_not_json_is_unknown(supabase):
    supabase.router = lambda request: httpx.Response(200, json=project()) if request.url.path == "/auth/v1/settings" else httpx.Response(200, content=b"<html>")
    assert health.status()["chat_tables"] == "unknown"


@pytest.mark.parametrize("status, words", [(401, "publishable key"), (403, "publishable key"), (404, "SUPABASE_URL"), (503, "problem on its side"), (400, "rejected")])
def test_a_project_that_refuses_the_first_call_is_a_plain_error_and_the_second_call_is_never_made(supabase, status, words):
    answers(supabase, settings=(status, {"message": f"secret detail {supabase.publishable}"}))
    with pytest.raises(SupabaseError, match=words) as caught:
        health.status()
    assert supabase.publishable not in str(caught.value) and len(supabase.requests) == 1


def test_a_settings_reply_that_cannot_be_read_is_a_plain_error(supabase):
    supabase.router = lambda request: httpx.Response(200, content=b"<html>maintenance</html>")
    with pytest.raises(SupabaseError, match="could not be read"):
        health.status()
    supabase.router = lambda request: httpx.Response(200, json=[1, 2])  # JSON, but not what the project sends
    with pytest.raises(SupabaseError, match="could not be read"):
        health.status()


def test_an_unreachable_project_is_a_plain_error_with_the_network_failure_as_its_cause(supabase):
    supabase.error = httpx.ConnectError("boom")
    with pytest.raises(SupabaseError, match="could not be reached") as caught:
        health.status()
    assert isinstance(caught.value.__cause__, httpx.HTTPError) and supabase.publishable not in str(caught.value)


def test_a_secret_key_in_the_publishable_slot_is_refused_before_any_call(supabase, monkeypatch):
    monkeypatch.setattr(get_settings(), "supabase_publishable_key", "sb_secret_pasted_in_the_wrong_place")
    with pytest.raises(SupabaseError, match="holds a secret key") as caught:
        health.status()
    assert "sb_secret_pasted" not in str(caught.value) and supabase.requests == []


def test_a_project_that_is_not_set_up_is_a_plain_error_and_makes_no_call(supabase, monkeypatch):
    monkeypatch.setattr(get_settings(), "supabase_url", "")
    with pytest.raises(SupabaseError, match="SUPABASE_URL"):
        health.status()
    assert supabase.requests == []
