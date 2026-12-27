"""Who may do what: roles on the routes (two-step sign-in for admins), sign-ins that have ended, requests for staff access, account deletion
and admin actions (app/api/account.py, users.py, app/supabase/access.py, accounts.py). Login tokens are stood in for (test_auth.py covers
them) and Supabase is a fake, so nothing leaves the machine. The database's own checks (supabase/access_schema.sql) are proved by
`python -m app.supabase.check --full`."""
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app import audit
from app.config import get_settings
from app.main import app
from app.supabase import access, auth
from app.supabase.auth import User

client = TestClient(app)
CHAT = "11111111-aaaa-4aaa-8aaa-111111111111"
EMP = User(id="aaaaaaaa-1111-4111-8111-111111111111", email="emp@example.com", token="emp", session_id="s1")
SAM = User(id="bbbbbbbb-2222-4222-8222-222222222222", email="sam@example.com", token="sam", session_id="s2")  # staff: a password is enough
ADA = User(id="cccccccc-3333-4333-8333-333333333333", email="ada@example.com", token="ada", session_id="s3", aal="aal2")
PEOPLE = {"emp": EMP, "sam": SAM, "ada": ADA, "ada-password-only": User(id=ADA.id, email=ADA.email, token="ada-password-only", session_id="s4")}
ROLES = {EMP.id: "user", SAM.id: "staff", ADA.id: "admin"}


def bearer(name):
    return {"Authorization": f"Bearer {name}"}


@pytest.fixture
def server(supabase, monkeypatch):
    """A fake Supabase. `answers` overrides one path, `calls` is what was asked (not counting the sign-in check)."""
    state = SimpleNamespace(live=True, only_admin=False, answers={}, rows={}, calls=[], checks=0)
    monkeypatch.setattr(auth, "verify_token", PEOPLE.__getitem__)
    settings = get_settings()
    monkeypatch.setattr(settings, "supabase_secret_key", "sb_secret_test")
    monkeypatch.setattr(settings, "admin_api_key", "")

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/rest/v1/rpc/my_access":
            state.checks += 1
            user = PEOPLE[request.headers["authorization"][7:]]
            return state.answers.get(path) or httpx.Response(200, json={"live": state.live, "role": ROLES[user.id], "only_admin": state.only_admin})
        state.calls.append((request.method, path, dict(request.url.params), request.content))
        if path in state.answers:
            return state.answers[path]
        if path == "/auth/v1/token":
            return httpx.Response(200, json={"access_token": "x"}) if json.loads(request.content)["password"] == "right" else httpx.Response(400, json={})
        table = path.removeprefix("/rest/v1/")
        if table in state.rows:
            return httpx.Response(200, json=state.rows[table][int(request.url.params["offset"]) :])
        return httpx.Response(200, json=[])

    supabase.router = handle
    return state


def paths(server, *methods):
    return [path for method, path, *_ in server.calls if not methods or method in methods]


# ---- roles and two-step sign-in ---------------------------------------------------------------------------------------------


def test_staff_routes_need_a_staff_role_and_an_admin_also_two_step_sign_in(server):
    route = "/api/staff/evals/status"
    assert client.get(route).status_code == 401
    assert client.get(route, headers=bearer("emp")).status_code == 403
    refused = client.get(route, headers=bearer("ada-password-only"))
    assert refused.status_code == 403 and "two-step" in refused.json()["detail"]
    assert client.get(route, headers=bearer("sam")).status_code == 200 and client.get(route, headers=bearer("ada")).status_code == 200


@pytest.mark.parametrize(
    "method, path, body",
    [("delete", "/api/documents/a.md", None), ("post", "/api/staff/agent/publish", {"base": 0, "changes": {"top_k": 5}}), ("post", "/api/staff/agent/restore", {"base": 0, "version": 0}), ("get", "/api/admin/users", None)],
)
def test_deleting_documents_publishing_and_accounts_are_for_admins_only(server, method, path, body):
    res = client.request(method, path, json=body, headers=bearer("sam"))
    assert res.status_code == 403 and "Only an admin" in res.json()["detail"]
    assert paths(server) == []  # nothing was done


# ---- sign-ins that have ended -------------------------------------------------------------------------------------------------


def test_a_sign_in_that_ended_is_refused_though_its_token_is_still_good(server):
    for _ in range(2):
        assert client.get("/api/me", headers=bearer("emp")).status_code == 200
    assert server.checks == 1  # kept for a few seconds
    server.live = False
    access.forget()
    res = client.get("/api/me", headers=bearer("emp"))
    assert res.status_code == 401 and "ended" in res.json()["detail"]
    assert client.get("/api/conversations", headers=bearer("emp")).status_code == 401


def test_ending_a_device_applies_from_the_next_request(server):
    server.answers["/rest/v1/rpc/end_session"] = httpx.Response(200, json=True)
    assert client.delete(f"/api/me/sessions/{CHAT}", headers=bearer("emp")).status_code == 200
    client.get("/api/me", headers=bearer("emp"))
    assert server.checks == 2


def test_until_the_sql_has_run_nobody_gets_in_and_the_reason_is_named(server):
    server.answers["/rest/v1/rpc/my_access"] = httpx.Response(404, json={"code": "PGRST202", "message": "Could not find the function"})
    res = client.get("/api/me", headers=bearer("emp"))
    assert res.status_code == 503 and "access_schema.sql" in res.json()["detail"]


# ---- deleting an account ------------------------------------------------------------------------------------------------------


def delete_me(name="emp", password="right"):
    return client.post("/api/me/delete", json={"password": password}, headers=bearer(name))


def log_two():
    audit.write_audit("mine", "private_kb", [], EMP.id, CHAT)
    audit.write_audit("someone else's", "private_kb", [], SAM.id, CHAT)


def logged(user):
    return [record["question"] for record in audit.records_of(user.id)]


def test_deleting_your_account_erases_your_log_first_then_the_account(server):
    log_two()
    assert delete_me().status_code == 200
    deletes = [(path, params) for method, path, params, _ in server.calls if method == "DELETE"]
    assert deletes == [("/rest/v1/query_audit", {"user_id": f"eq.{EMP.id}"}), (f"/auth/v1/admin/users/{EMP.id}", {})]
    assert logged(EMP) == [] and logged(SAM) == ["someone else's"]
    audit.write_audit("an answer that was still being made", "private_kb", [], EMP.id, CHAT)
    assert logged(EMP) == []


@pytest.mark.parametrize(
    "name, password, only_admin, status",
    [("emp", "a guess", False, 403), ("ada-password-only", "right", False, 403), ("ada", "right", True, 409)],
    ids=["wrong password", "admin without two-step", "the only admin"],
)
def test_an_account_is_not_deleted_without_the_right_proof(server, name, password, only_admin, status):
    log_two()
    server.only_admin = only_admin
    assert delete_me(name, password).status_code == status
    assert paths(server, "DELETE") == [] and logged(EMP) == ["mine"]


def test_when_the_log_cannot_be_erased_the_account_is_kept_to_try_again(server):
    log_two()
    server.answers["/rest/v1/query_audit"] = httpx.Response(500, json={})
    assert delete_me().status_code == 503
    assert not any(path.startswith("/auth/v1/admin/") for path in paths(server)) and logged(EMP) == ["mine"]


def test_the_data_download_holds_your_chats_and_your_questions_only(server):
    log_two()
    server.rows = {"conversations": [{"id": CHAT, "title": "VPN"}], "messages": [{"conversation_id": CHAT, "role": "user", "content": "mine"}]}
    body = client.get("/api/me/export", headers=bearer("emp")).json()
    assert body["chats"] == [{"id": CHAT, "title": "VPN", "messages": [{"role": "user", "content": "mine"}]}]
    assert [record["question"] for record in body["logged_questions"]] == ["mine"]


# ---- asking for staff access ----------------------------------------------------------------------------------------------------


def test_an_employee_asks_for_staff_access_as_themselves(server):
    waiting = {"status": "pending", "requested_at": "2026-12-27T09:00:00+00:00", "again_at": None}
    server.answers["/rest/v1/rpc/request_staff_access"] = httpx.Response(200, json=waiting)
    res = client.post("/api/me/staff-request", headers=bearer("emp"))
    assert res.status_code == 200 and res.json() == {"request": waiting}
    assert paths(server) == ["/rest/v1/rpc/request_staff_access"] and server.calls[0][3] == b"{}"  # no user id to tamper with

    server.answers["/rest/v1/rpc/request_staff_access"] = httpx.Response(429, json={"code": "PT429", "message": "Your last request was rejected."})
    refused = client.post("/api/me/staff-request", headers=bearer("emp"))
    assert refused.status_code == 429 and "rejected" in refused.json()["detail"]


@pytest.mark.parametrize("name, status", [("emp", 403), ("sam", 403), ("ada-password-only", 403), ("ada", 200)])
def test_only_an_admin_with_two_step_sign_in_sees_and_decides_requests(server, name, status):
    decided = client.post(f"/api/admin/users/{EMP.id}/request", json={"approve": True}, headers=bearer(name))
    assert decided.status_code == status
    assert client.get("/api/admin/users/requests", headers=bearer(name)).status_code == status
    assert client.get("/api/admin/users/role-log", headers=bearer(name)).status_code == status
    if status == 200:
        assert paths(server) == ["/rest/v1/rpc/admin_decide", "/rest/v1/rpc/admin_requests", "/rest/v1/rpc/admin_role_log"]
        assert json.loads(server.calls[0][3]) == {"p_user": EMP.id, "p_approve": True}
    else:
        assert paths(server) == []


# ---- admin actions ------------------------------------------------------------------------------------------------------------


def test_the_database_is_asked_before_an_admin_changes_an_account(server):
    res = client.post(f"/api/admin/users/{EMP.id}/suspend", json={"suspended": True}, headers=bearer("ada"))
    assert res.status_code == 200
    assert paths(server) == ["/rest/v1/rpc/admin_check", f"/auth/v1/admin/users/{EMP.id}", "/rest/v1/rpc/admin_end_sessions"]
    assert json.loads(server.calls[1][3]) == {"ban_duration": "876000h"}

    server.calls.clear()
    server.answers["/rest/v1/rpc/admin_check"] = httpx.Response(409, json={"code": "PT409", "message": "You cannot do this to your own account here."})
    refused = client.delete(f"/api/admin/users/{ADA.id}", headers=bearer("ada"))
    assert refused.status_code == 409 and "own account" in refused.json()["detail"] and paths(server) == ["/rest/v1/rpc/admin_check"]


def test_the_emergency_key_cannot_manage_accounts(server, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_api_key", "secret")
    res = client.get("/api/admin/users", headers={"X-Admin-Key": "secret"})
    assert res.status_code == 403 and "admin account" in res.json()["detail"] and paths(server) == []
