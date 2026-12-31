"""What the app asks the documents server (mcp_servers/documents): one function for each of its tools and downloads.
A document is private to the person who made it, and is forgotten 24 hours after its last change."""
import base64

from app.mcp_client import connection

SERVER = "documents"


def create(user, *, title: str, content: str, request_id: str) -> dict:
    """Keep a new document written in Markdown. Returns {document_id, title, version}."""
    return connection.call_tool(SERVER, user, "create_document", title=title, content=content, request_id=request_id)


def upload(user, file_name: str, data: bytes) -> dict:
    """Keep a file the person attached. The server reads its text. Returns {document_id, title, version}."""
    return connection.call_tool(SERVER, user, "create_document", title=file_name[-150:], file_name=file_name[-200:], file_base64=base64.b64encode(data).decode())


def read(user, document_id: str) -> dict:
    """The newest version: {document_id, version, title, content}."""
    return connection.call_tool(SERVER, user, "read_document", document_id=document_id)


def update(user, *, document_id: str, title: str, content: str) -> dict:
    """Save a new version. Earlier ones are kept."""
    return connection.call_tool(SERVER, user, "update_document", document_id=document_id, title=title, content=content)


def download(user, document_id: str, file_type: str) -> bytes:
    """file_type: "docx" (Word) or "md" (Markdown)."""
    return connection.read_resource(SERVER, user, f"document://{document_id}/{file_type}")


def delete_all(user) -> None:
    """Every document of this person."""
    connection.call_tool(SERVER, user, "delete_my_data")
