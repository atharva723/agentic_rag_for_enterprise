"""The tickets server, run for real on a free local port and called with an MCP client: passes, ownership, rules and history."""
import asyncio
import socket
import threading
import time

import jwt
import pytest
import uvicorn
from mcp.client import Client
from mcp.client.oauth import BearerAuth

from mcp_servers.tickets import server

KEY = "t" * 48


@pytest.fixture(scope="module")
def url(tmp_path_factory):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    address = f"http://127.0.0.1:{port}/mcp"
    app = server.build(KEY, tmp_path_factory.mktemp("tickets") / "tickets.db", address).streamable_http_app(stateless_http=True, json_response=True)
    running = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
    threading.Thread(target=running.run, daemon=True).start()
    while not running.started:
        time.sleep(0.01)
    yield address
    running.should_exit = True


def pass_for(user="ann", role="user", aud=server.AUDIENCE, seconds=60, key=KEY):
    return jwt.encode({"sub": user, "role": role, "aud": aud, "exp": time.time() + seconds}, key, algorithm="HS256")


def call(url, tool, args=None, **who):
    async def run():
        async with Client(url, auth=BearerAuth(pass_for(**who))) as client:
            return await client.call_tool(tool, args or {})

    result = asyncio.run(run())
    return (result.content[0].text if result.is_error else result.structured_content), result.is_error


def ticket(**extra):
    return {"request_id": "request-0001", "title": "VPN drops", "description": "The VPN drops every few minutes.", **extra}


@pytest.mark.parametrize(
    "affected, workaround, security, expected",
    [("me", False, False, "P3"), ("me", True, False, "P4"), ("team", True, False, "P2"), ("many", False, False, "P1"), ("site", True, False, "P1"), ("me", True, True, "P1")],
)
def test_priority_follows_the_service_desk_rules(affected, workaround, security, expected):
    assert server.priority(affected, workaround, security) == expected


@pytest.mark.parametrize("bad", [{"aud": "documents-mcp"}, {"seconds": -5}, {"seconds": 3600}, {"key": "x" * 48}, {"role": "root"}])
def test_a_pass_for_another_server_expired_too_long_or_forged_is_refused(url, bad):
    with pytest.raises(BaseException):
        call(url, "list_tickets", **bad)


def test_raising_the_same_request_twice_gives_one_ticket(url):
    first, _ = call(url, "create_ticket", ticket(), user="twice")
    again, _ = call(url, "create_ticket", ticket(), user="twice")
    assert first["number"] == again["number"] and first["priority"] == "P3" and first["status"] == "open"
    assert len(call(url, "list_tickets", user="twice")[0]["tickets"]) == 1


def test_a_ticket_is_seen_only_by_the_person_who_raised_it_and_by_staff(url):
    mine, _ = call(url, "create_ticket", ticket(request_id="request-own1"), user="ann")
    number = {"number": mine["number"]}
    answer, refused = call(url, "get_ticket", number, user="bob")
    assert refused and "no ticket" in answer
    assert call(url, "update_ticket", {**number, "comment": "hi"}, user="bob")[1]
    assert call(url, "list_tickets", {"everyone": True}, user="bob")[1]
    assert call(url, "get_ticket", number, user="sam", role="staff")[0]["title"] == "VPN drops"
    assert mine["number"] in [t["number"] for t in call(url, "list_tickets", {"everyone": True}, user="sam", role="staff")[0]["tickets"]]


def test_the_owner_can_comment_close_and_reopen_but_not_resolve_or_change_priority(url):
    mine, _ = call(url, "create_ticket", ticket(request_id="request-own2"), user="ann")
    number = {"number": mine["number"]}
    assert call(url, "update_ticket", {**number, "status": "resolved"}, user="ann")[1]
    assert call(url, "update_ticket", {**number, "priority": "P1"}, user="ann")[1]
    assert call(url, "update_ticket", number, user="ann")[1]  # nothing to change
    assert call(url, "update_ticket", {**number, "comment": "still broken", "status": "closed"}, user="ann")[0]["status"] == "closed"
    assert call(url, "update_ticket", {**number, "status": "open"}, user="ann")[0]["status"] == "open"
    done = call(url, "update_ticket", {**number, "status": "resolved", "priority": "P2", "comment": "fixed"}, user="sam", role="staff")[0]
    assert (done["status"], done["priority"]) == ("resolved", "P2")
    assert [e["kind"] for e in done["events"]] == ["created", "status", "comment", "status", "status", "priority", "comment"]


def test_bad_input_is_refused(url):
    assert call(url, "create_ticket", ticket(title="x"), user="ann")[1]
    assert call(url, "create_ticket", ticket(affected="everyone"), user="ann")[1]


def test_delete_my_data_removes_the_tickets_and_unnames_what_the_person_wrote_elsewhere(url):
    gone, _ = call(url, "create_ticket", ticket(request_id="request-gone"), user="leaver", role="staff")
    theirs, _ = call(url, "create_ticket", ticket(request_id="request-stay"), user="stayer")
    call(url, "update_ticket", {"number": theirs["number"], "comment": "looking"}, user="leaver", role="staff")
    assert call(url, "delete_my_data", user="leaver")[0] == {"deleted": 1}
    assert call(url, "get_ticket", {"number": gone["number"]}, user="sam", role="staff")[1]
    assert call(url, "get_ticket", {"number": theirs["number"]}, user="stayer")[0]["events"][-1]["author"] == ""
