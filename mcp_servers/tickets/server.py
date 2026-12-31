"""Tickets MCP server: raise, look up and update IT support tickets. It runs on its own: python -m mcp_servers.tickets.server

Every request carries a short-lived pass (a signed token) made for THIS server by the application: the person's id and role. The server
trusts nothing else about who is asking, and it decides itself who may see or change each ticket. It uses no AI."""
import functools
import logging
import os
import time
from typing import Annotated, Any, Literal

import jwt
from dotenv import dotenv_values
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from .store import Store

AUDIENCE = "tickets-mcp"  # a pass made for another server is refused
ROLES = ("user", "staff", "admin")
STAFF = ("staff", "admin")
LONGEST_PASS = 300  # seconds. The application makes passes that last a minute
log = logging.getLogger("tickets-mcp")

Category = Literal["hardware", "software", "network", "account", "security", "other"]
Affected = Literal["me", "team", "many", "site"]
Status = Literal["open", "in_progress", "resolved", "closed"]
Priority = Literal["P1", "P2", "P3", "P4"]


def priority(affected: str, workaround: bool, security: bool) -> str:
    """The service desk rules (data/kb, "Ticket Priorities"). Staff can change it afterwards."""
    if security or affected in ("many", "site"):
        return "P1"
    if affected == "team":
        return "P2"
    return "P4" if workaround else "P3"


class PassCheck:
    """Accepts only a pass signed with this server's key, made for this server, and about to expire."""

    def __init__(self, key: str, resource: str):
        self.key, self.resource = key, resource

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            claims = jwt.decode(token, self.key, algorithms=["HS256"], audience=AUDIENCE, options={"require": ["exp", "sub", "aud"]})
        except jwt.InvalidTokenError:
            return None
        if claims.get("role") not in ROLES or claims["exp"] - time.time() > LONGEST_PASS:
            return None
        return AccessToken(token=token, client_id="app", scopes=[], subject=claims["sub"], resource=self.resource, claims=claims)


def caller() -> tuple[str, str]:
    token = get_access_token()
    return token.subject, token.claims["role"]


def logged(tool):
    """One line per call: who, which tool, how it ended. Never what was in it."""

    @functools.wraps(tool)
    def run(*args, **kwargs):
        user, started, ended = caller()[0], time.perf_counter(), "failed"
        try:
            result = tool(*args, **kwargs)
            ended = "ok"
            return result
        except ToolError:
            ended = "refused"
            raise
        finally:
            log.info("%s by %s: %s (%d ms)", tool.__name__, user, ended, (time.perf_counter() - started) * 1000)

    return run


def build(key: str, database: str, url: str) -> MCPServer:
    store = Store(database)
    mcp = MCPServer(
        "it-tickets",
        token_verifier=PassCheck(key, url),
        auth=AuthSettings(issuer_url="http://127.0.0.1:8000", resource_server_url=url, validate_token_resource=False),  # PassCheck checks the audience
    )

    def mine(number: int) -> dict:
        user, role = caller()
        ticket = store.get(number)
        if ticket is None or (ticket["owner"] != user and role not in STAFF):
            raise ToolError(f"There is no ticket T-{number} of yours.")  # someone else's ticket looks like one that does not exist
        return ticket

    @mcp.tool()
    @logged
    def create_ticket(
        request_id: Annotated[str, Field(min_length=8, max_length=64)],
        title: Annotated[str, Field(min_length=3, max_length=120)],
        description: Annotated[str, Field(min_length=10, max_length=4000)],
        category: Category = "other",
        affected: Affected = "me",
        workaround: bool = False,
        security: bool = False,
    ) -> dict[str, Any]:
        """Raise a ticket. Sending the same request_id again returns the first ticket instead of making another. The priority follows the service desk rules."""
        user, role = caller()
        fields = {"title": title.strip(), "description": description.strip(), "category": category, "affected": affected, "workaround": workaround, "security": security}
        return store.get(store.create(user, role, request_id, fields, priority(affected, workaround, security)))

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    @logged
    def get_ticket(number: int) -> dict[str, Any]:
        """One ticket with its history. Your own, or any ticket for staff."""
        return mine(number)

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    @logged
    def list_tickets(status: Status | None = None, everyone: bool = False, limit: Annotated[int, Field(ge=1, le=500)] = 20) -> dict[str, Any]:
        """Your tickets, most recently changed first. Staff can ask for everyone's."""
        user, role = caller()
        if everyone and role not in STAFF:
            raise ToolError("Only IT staff can see everyone's tickets.")
        return {"tickets": store.find(None if everyone else user, status, limit)}

    @mcp.tool()
    @logged
    def update_ticket(
        number: int, status: Status | None = None, priority: Priority | None = None, comment: Annotated[str, Field(max_length=2000)] = ""
    ) -> dict[str, Any]:
        """Comment on a ticket, or change it. The person who raised it may comment, close it, and reopen it once it is resolved or closed. Staff may set any status and priority."""
        ticket, (user, role), comment = mine(number), caller(), comment.strip()
        fields, events = {}, []
        if status and status != ticket["status"]:
            if role not in STAFF and not (status == "closed" or (status == "open" and ticket["status"] in ("resolved", "closed"))):
                raise ToolError("You can close your ticket, or reopen it after it was resolved or closed.")
            fields["status"] = status
            events.append(("status", f"{ticket['status']} → {status}"))
        if priority and priority != ticket["priority"]:
            if role not in STAFF:
                raise ToolError("The service desk sets the priority.")
            fields["priority"] = priority
            events.append(("priority", f"{ticket['priority']} → {priority}"))
        if comment:
            events.append(("comment", comment))
        if not events:
            raise ToolError("Nothing to change.")
        store.change(number, user, role, fields, events)
        return store.get(number)

    @mcp.tool(annotations=ToolAnnotations(destructive_hint=True))
    @logged
    def delete_my_data() -> dict[str, Any]:
        """Delete every ticket you raised. Used when an account is deleted."""
        return {"deleted": store.forget(caller()[0])}

    return mcp


def setting(name: str, default: str = "") -> str:
    """From the environment, else from a .env file in the folder the server starts in. Only this one value is read from that file."""
    return os.environ.get(name) or dotenv_values(".env").get(name) or default


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    key = setting("MCP_TICKETS_KEY")
    if len(key) < 32:
        raise SystemExit('Set MCP_TICKETS_KEY to 32 or more random characters: python -c "import secrets; print(secrets.token_urlsafe(48))"')
    host, port = setting("MCP_TICKETS_HOST", "127.0.0.1"), int(setting("MCP_TICKETS_PORT", "8001"))
    server = build(key, setting("TICKETS_DB", "data/tickets.db"), f"http://{host}:{port}/mcp")
    server.run("streamable-http", host=host, port=port, stateless_http=True, json_response=True)


if __name__ == "__main__":
    main()
