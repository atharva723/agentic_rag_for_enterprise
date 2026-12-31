"""The documents server, run for real on a free local port and called with an MCP client."""
import asyncio
import base64
import io
import socket
import threading
import time

import jwt
import pytest
import uvicorn
from docx import Document
from mcp.client import Client
from mcp.client.oauth import BearerAuth

from mcp_servers.documents import server
from mcp_servers.documents.formats import read_text, to_docx

KEY = "d" * 48
GUIDE = "# VPN guide\n\n## Connect\n- Open **NovaConnect**\n1. Sign in\n\nDone."


def serve(tmp_path, hours=24):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    address = f"http://127.0.0.1:{port}/mcp"
    built = server.build(KEY, tmp_path / "documents.db", address, hours)
    app = built.streamable_http_app(stateless_http=True, json_response=True, max_request_body_size=server.MAX_REQUEST_BYTES)
    running = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
    threading.Thread(target=running.run, daemon=True).start()
    while not running.started:
        time.sleep(0.01)
    return address, running


@pytest.fixture(scope="module")
def url(tmp_path_factory):
    address, running = serve(tmp_path_factory.mktemp("documents"))
    yield address
    running.should_exit = True


def pass_for(user="ann", aud=server.AUDIENCE):
    return jwt.encode({"sub": user, "role": "user", "aud": aud, "exp": time.time() + 60}, KEY, algorithm="HS256")


def call(url, tool, args=None, user="ann"):
    async def run():
        async with Client(url, auth=BearerAuth(pass_for(user))) as client:
            return await client.call_tool(tool, args or {})

    result = asyncio.run(run())
    return (result.content[0].text if result.is_error else result.structured_content), result.is_error


def download(url, uri, user="ann"):
    async def run():
        async with Client(url, auth=BearerAuth(pass_for(user))) as client:
            return await client.read_resource(uri)

    return base64.b64decode(asyncio.run(run()).contents[0].blob)


def test_a_pass_for_another_server_is_refused(url):
    with pytest.raises(BaseException):
        asyncio.run(Client(url, auth=BearerAuth(pass_for(aud="tickets-mcp"))).__aenter__())


def test_a_document_is_kept_revised_and_downloaded(url):
    made, _ = call(url, "create_document", {"title": "VPN guide", "content": GUIDE, "request_id": "request-doc1"})
    assert made["version"] == 1 and "content" not in made
    assert call(url, "create_document", {"title": "VPN guide", "content": GUIDE, "request_id": "request-doc1"})[0]["document_id"] == made["document_id"]
    which = {"document_id": made["document_id"]}
    assert call(url, "update_document", {**which, "content": "# VPN guide\n\nShorter."})[0]["version"] == 2
    assert call(url, "read_document", which)[0]["content"] == "# VPN guide\n\nShorter."
    assert call(url, "read_document", {**which, "version": 1})[0]["content"] == GUIDE  # the earlier version is kept
    assert download(url, f"document://{made['document_id']}/md") == b"# VPN guide\n\nShorter."
    assert "Shorter." in [p.text for p in Document(io.BytesIO(download(url, f"document://{made['document_id']}/docx"))).paragraphs]


def test_someone_else_cannot_read_change_or_download_a_document(url):
    made, _ = call(url, "create_document", {"title": "Mine", "content": "secret plan"})
    which = {"document_id": made["document_id"]}
    assert call(url, "read_document", which, user="bob")[1]
    assert call(url, "update_document", {**which, "content": "x"}, user="bob")[1]
    with pytest.raises(Exception):
        download(url, f"document://{made['document_id']}/md", user="bob")


def test_an_uploaded_file_is_read_as_text(url):
    word = io.BytesIO()
    doc = Document()
    doc.add_paragraph("Before the table")
    table = doc.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text = "P1", "15 minutes"
    doc.add_paragraph("After the table")
    doc.save(word)
    made, failed = call(url, "create_document", {"title": "up.docx", "file_name": "up.docx", "file_base64": base64.b64encode(word.getvalue()).decode()})
    assert not failed
    assert call(url, "read_document", {"document_id": made["document_id"]})[0]["content"] == "Before the table\nP1 | 15 minutes\nAfter the table"


@pytest.mark.parametrize(
    "args, words",
    [
        ({"title": "x"}, "either content or a file"),
        ({"title": "x", "content": "a", "file_base64": "aGk="}, "either content or a file"),
        ({"title": "x", "file_name": "a.exe", "file_base64": "aGk="}, "Only .pdf"),
        ({"title": "x", "file_name": "a.pdf", "file_base64": "aGk="}, "could not be read"),
        ({"title": "x", "file_name": "a.txt", "file_base64": base64.b64encode(b"  ").decode()}, "No text"),
        ({"title": "x", "file_name": "a.txt", "file_base64": "not base64!"}, "did not arrive"),
    ],
)
def test_a_file_that_cannot_be_used_is_refused_in_plain_words(url, args, words):
    answer, refused = call(url, "create_document", args)
    assert refused and words in answer


def test_a_document_is_forgotten_after_its_time(tmp_path):
    address, running = serve(tmp_path, hours=1 / 3600 / 10)  # a tenth of a second
    made, _ = call(address, "create_document", {"title": "x", "content": "y"})
    time.sleep(0.3)
    assert call(address, "read_document", {"document_id": made["document_id"]})[1]
    running.should_exit = True


def test_delete_my_data_removes_only_that_persons_documents(url):
    mine, _ = call(url, "create_document", {"title": "a", "content": "a"}, user="leaver")
    theirs, _ = call(url, "create_document", {"title": "b", "content": "b"}, user="stayer")
    assert call(url, "delete_my_data", user="leaver")[0] == {"deleted": 1}
    assert call(url, "read_document", {"document_id": mine["document_id"]}, user="leaver")[1]
    assert not call(url, "read_document", {"document_id": theirs["document_id"]}, user="stayer")[1]


def test_word_files_keep_headings_bullets_and_bold_and_survive_odd_characters():
    doc = Document(io.BytesIO(to_docx("ignored", "# Title\n## Part\n- **Bold** item\x01")))
    assert [(p.style.name, p.text) for p in doc.paragraphs] == [("Title", "Title"), ("Heading 1", "Part"), ("List Bullet", "Bold item")]
    assert doc.paragraphs[2].runs[0].bold
    assert read_text("a.md", "\ufeffhi".encode()) == "hi"
