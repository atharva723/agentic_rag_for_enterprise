"""How the app talks to an MCP server. This is the only file that uses the MCP library.

Every call carries a new pass made for that one server: a token signed with the key the two share, holding the person's id and role, and
lasting one minute. The person's sign-in token is never sent on (the MCP rules forbid it)."""
import asyncio
import base64
import logging
import time

import jwt
from mcp.client import Client
from mcp.client.oauth import BearerAuth
from mcp.shared.exceptions import MCPError

from app.config import get_settings

log = logging.getLogger(__name__)
PASS_SECONDS = 60
TIMEOUT = 20  # seconds


class McpRefused(Exception):
    """The server understood and said no. The message is written for the person."""


class McpDown(Exception):
    """The server could not be used: switched off, not running, or it refused the pass. The message is written for the person."""


def enabled(server: str) -> bool:
    """server is "tickets" or "documents". It is on when the key the app shares with it is set."""
    return bool(_address_and_key(server)[1])


def call_tool(server: str, user, tool: str, **arguments) -> dict:
    """Run one of the server's tools for this person."""
    result = _talk(server, user, lambda client: client.call_tool(tool, arguments))
    if result.is_error:
        raise McpRefused(_reason(result, tool))
    return result.structured_content


def read_resource(server: str, user, uri: str) -> bytes:
    """Download one of the server's files for this person."""
    content = _talk(server, user, lambda client: client.read_resource(uri)).contents[0]
    return base64.b64decode(content.blob) if hasattr(content, "blob") else content.text.encode()


# ---- how a call is made -----------------------------------------------------------------------------------------


def _address_and_key(server: str) -> tuple[str, str]:
    settings = get_settings()
    return getattr(settings, f"mcp_{server}_url"), getattr(settings, f"mcp_{server}_key")


def _talk(server: str, user, request):
    """Connect with a fresh pass, do `request(client)`, disconnect."""
    url, key = _address_and_key(server)
    if not key:
        raise McpDown(f"The {server} server is switched off.")
    claims = {"sub": user.id or "emergency-key", "role": user.role, "aud": f"{server}-mcp", "exp": time.time() + PASS_SECONDS}
    token = jwt.encode(claims, key, algorithm="HS256")

    async def session():
        async with Client(url, auth=BearerAuth(token), read_timeout_seconds=TIMEOUT) as client:
            try:
                return await request(client)
            except MCPError as exc:  # the server answered with an error. Returned, not raised, so it is not mistaken for a broken connection
                return McpRefused(str(exc))

    try:
        result = asyncio.run(session())
    except Exception as exc:
        log.warning("The %s server could not be used: %s", server, type(exc).__name__)
        raise McpDown(f"The {server} server is not available right now. Try again in a moment.") from exc
    if isinstance(result, McpRefused):
        raise result
    return result


def _reason(result, tool: str) -> str:
    """The server's own words about why a tool failed, without the library's prefix."""
    text = result.content[0].text if result.content else ""
    message = text.removeprefix(f"Error executing tool {tool}").lstrip(": ")
    if "validation error" in message:
        return "Some of what was sent is not valid."
    return message or "That could not be done."
