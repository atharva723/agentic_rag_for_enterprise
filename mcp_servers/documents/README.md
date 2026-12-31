# documents/

A server for a person's own files. It stores and converts, and never writes text itself. Run: `python -m mcp_servers.documents.server` (see [the folder above](../README.md)).

- `server.py` - the tools, the download links and the pass check.
- `store.py` - its database, one SQLite file.
- `formats.py` - reads pdf, docx, txt and md; writes Word files.
- `test_documents_server.py` - runs the real server on a free port.
- `requirements.txt` - what it needs.

## Tools

| Tool | What it does |
|---|---|
| `create_document` | Keep text (Markdown) or an uploaded file |
| `read_document` | Its text; any earlier version too |
| `update_document` | Save a new version; old ones are kept |
| `delete_my_data` | Delete your files (used when an account is deleted) |

Downloads are MCP resources: `document://{id}/docx` and `document://{id}/md`.

## Rules

- A file belongs to the person who made it. Nobody else can see it, staff included.
- Files are **forgotten 24 hours** after their last change.
- Uploads: 5 MB at most; a scanned picture of a page can't be read.
- Word files get headings, bullet lists and bold.

## Settings

`MCP_DOCUMENTS_KEY` (required), `DOCUMENTS_DB` (default `data/documents.db`), `DOCUMENT_HOURS` (24), `MCP_DOCUMENTS_HOST`, `MCP_DOCUMENTS_PORT` (8002).
