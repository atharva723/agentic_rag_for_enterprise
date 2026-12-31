"""Documents MCP server: keep, read and revise a person's documents, and hand them out as Word or Markdown files. It runs on its own:
python -m mcp_servers.documents.server

It never writes text itself (no AI): the application writes, this server stores and converts. A document is private to the person who
made it and is forgotten 24 hours after its last change. Every request carries a short-lived pass made for this server."""
import base64
import binascii
import functools
import logging
import os
import time
from typing import Annotated, Any

import jwt
from dotenv import dotenv_values
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from .formats import read_text, to_docx
from .store import Store

AUDIENCE = "documents-mcp"  # a pass made for another server is refused
ROLES = ("user", "staff", "admin")
LONGEST_PASS = 300  # seconds. The application makes passes that last a minute
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_CHARS = 100_000
MAX_REQUEST_BYTES = 8 * 1024 * 1024  # a file at its limit, as base64 text
log = logging.getLogger("documents-mcp")

Title = Annotated[str, Field(min_length=1, max_length=150)]
Content = Annotated[str, Field(min_length=1, max_length=MAX_CHARS)]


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


def caller() -> str:
    return get_access_token().subject


def logged(tool):
    """One line per call: who, which tool, how it ended. Never what was in it."""

    @functools.wraps(tool)
    def run(*args, **kwargs):
        user, started, ended = caller(), time.perf_counter(), "failed"
        try:
            result = tool(*args, **kwargs)
            ended = "ok"
            return result
        except (ToolError, ResourceError):
            ended = "refused"
            raise
        finally:
            log.info("%s by %s: %s (%d ms)", tool.__name__, user, ended, (time.perf_counter() - started) * 1000)

    return run


def text_of_upload(file_name: str, file_base64: str) -> str:
    try:
        data = base64.b64decode(file_base64, validate=True)
    except binascii.Error:
        raise ToolError("The file did not arrive whole.") from None
    if len(data) > MAX_FILE_BYTES:
        raise ToolError("That file is larger than 5 MB.")
    try:
        text = read_text(file_name, data)
    except ValueError as exc:
        raise ToolError(str(exc)) from None
    except Exception as exc:  # a damaged or unusual file
        log.warning("A file could not be read: %s", type(exc).__name__)
        raise ToolError("That file could not be read.") from None
    if not text:
        raise ToolError("No text could be read from that file (a scanned picture of a page cannot be read).")
    return text[:MAX_CHARS]


def build(key: str, database: str, url: str, hours: float = 24) -> MCPServer:
    store = Store(database, hours)
    mcp = MCPServer(
        "it-documents",
        token_verifier=PassCheck(key, url),
        auth=AuthSettings(issuer_url="http://127.0.0.1:8000", resource_server_url=url, validate_token_resource=False),  # PassCheck checks the audience
    )

    def mine(document_id: str, version: int | None = None, error=ToolError) -> dict:
        store.purge()
        document = store.get(document_id, caller(), version)
        if document is None:  # someone else's document looks like one that does not exist
            raise error("That document is no longer available.")
        return document

    @mcp.tool()
    @logged
    def create_document(
        title: Title,
        content: Annotated[str, Field(max_length=MAX_CHARS)] = "",
        file_name: Annotated[str, Field(max_length=200)] = "",
        file_base64: str = "",
        request_id: Annotated[str | None, Field(max_length=64)] = None,
    ) -> dict[str, Any]:
        """Keep a new document: either text written as Markdown (content), or an uploaded pdf, docx, txt or md file (file_name and file_base64).
        Sending the same request_id again returns the first document."""
        if bool(content.strip()) == bool(file_base64):
            raise ToolError("Send either content or a file.")
        store.purge()
        document_id = store.create(caller(), request_id, title.strip(), content or text_of_upload(file_name, file_base64))
        return {key: value for key, value in store.get(document_id, caller()).items() if key != "content"}

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    @logged
    def read_document(document_id: str, version: int | None = None) -> dict[str, Any]:
        """The text of one of your documents: the newest version, or the one asked for."""
        return mine(document_id, version)

    @mcp.tool()
    @logged
    def update_document(document_id: str, content: Content, title: Title | None = None) -> dict[str, Any]:
        """Save a new version of your document. Earlier versions are kept."""
        current = mine(document_id)
        title = (title or current["title"]).strip()
        return {"document_id": document_id, "title": title, "version": store.update(document_id, title, content)}

    @mcp.tool(annotations=ToolAnnotations(destructive_hint=True))
    @logged
    def delete_my_data() -> dict[str, Any]:
        """Delete every document of yours. Used when an account is deleted."""
        return {"deleted": store.forget(caller())}

    @mcp.resource("document://{document_id}/docx", mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    @logged
    def word_file(document_id: str) -> bytes:
        """Your document as a Word file."""
        document = mine(document_id, error=ResourceError)
        return to_docx(document["title"], document["content"])

    @mcp.resource("document://{document_id}/md", mime_type="text/markdown")
    @logged
    def markdown_file(document_id: str) -> bytes:
        """Your document as a Markdown file."""
        return mine(document_id, error=ResourceError)["content"].encode()

    return mcp


def setting(name: str, default: str = "") -> str:
    """From the environment, else from a .env file in the folder the server starts in. Only this one value is read from that file."""
    return os.environ.get(name) or dotenv_values(".env").get(name) or default


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    key = setting("MCP_DOCUMENTS_KEY")
    if len(key) < 32:
        raise SystemExit('Set MCP_DOCUMENTS_KEY to 32 or more random characters: python -c "import secrets; print(secrets.token_urlsafe(48))"')
    host, port = setting("MCP_DOCUMENTS_HOST", "127.0.0.1"), int(setting("MCP_DOCUMENTS_PORT", "8002"))
    server = build(key, setting("DOCUMENTS_DB", "data/documents.db"), f"http://{host}:{port}/mcp", float(setting("DOCUMENT_HOURS", "24")))
    server.run("streamable-http", host=host, port=port, stateless_http=True, json_response=True, max_request_body_size=MAX_REQUEST_BYTES)


if __name__ == "__main__":
    main()
