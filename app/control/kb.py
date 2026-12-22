"""What the staff Knowledge Base page shows: the documents the assistant can search, and the record of uploads and deletions.

The documents are read from Pinecone (store.inventory()), so the list is what the assistant can really search, whoever loaded a file (the
upload page or the command line). The record is the audit log's ingest_log: every upload attempt, with its reason when it failed, and every
deletion. It is read from the local file (see runs.py), so it is complete and needs no network. A problem with Pinecone is a plain sentence
for the page and never an error, and the record still shows. Everything here only reads.
"""
import logging
import re
from datetime import datetime, timedelta, timezone

from app.control import runs
from app.rag import store

log = logging.getLogger(__name__)

RECENT = 20  # records the page lists
HISTORY = 5000  # the most records read to work out each file's newest upload. The log is kept for 90 days, so this is far more than it holds
PROBLEM_DAYS = 30  # "upload problems" counts this many days back
COLUMNS = "id, created_at, file_name, size_bytes, status, chunks, error, duration_ms"


def uploads(limit: int = RECENT) -> list[dict]:
    """The newest records, newest first: every upload attempt (ok, rejected, failed) and every deletion."""
    return [
        {
            "id": row["id"],
            "created_at": row["created_at"],
            "file": row["file_name"],
            "size_bytes": row["size_bytes"],
            "status": row["status"],
            "chunks": row["chunks"],
            "error": row["error"],
            "duration_ms": row["duration_ms"],
        }
        for row in runs.read(f"SELECT {COLUMNS} FROM ingest_log ORDER BY id DESC LIMIT ?", (limit,))
    ]


def _history() -> tuple[dict[str, dict], dict[str, str]]:
    """What the record says about each file, by name: (its newest upload attempt as {"status", "at", "error"}, the time of its newest good
    upload). A deletion is not an upload attempt, and an upload from before a deletion says nothing about what is stored now."""
    latest, good, gone = {}, {}, set()
    rows = runs.read("SELECT file_name, status, created_at, error FROM ingest_log ORDER BY id DESC LIMIT ?", (HISTORY,))
    for row in rows:  # newest first
        name, status = row["file_name"], row["status"]
        if status == "deleted":
            gone.add(name)
            continue
        latest.setdefault(name, {"status": status, "at": row["created_at"], "error": row["error"]})
        if status == "ok" and name not in gone:
            good.setdefault(name, row["created_at"])
    return latest, good


def _problems(now: datetime) -> int:
    """Upload attempts that failed or were refused in the last PROBLEM_DAYS days."""
    since = (now - timedelta(days=PROBLEM_DAYS)).isoformat()
    rows = runs.read("SELECT COUNT(*) FROM ingest_log WHERE status IN ('rejected', 'failed') AND created_at >= ?", (since,))
    return rows[0][0] if rows else 0


def _index(found: dict) -> dict:
    """The facts about the index the page shows. A state is shown only if it is a plain word: it comes from Pinecone, not from us."""
    state = found["state"] if isinstance(found["state"], str) and re.fullmatch(r"[A-Za-z ]{1,30}", found["state"]) else None
    return {key: found[key] for key in ("index", "namespace", "ready", "dimension", "chunks", "protected")} | {"state": state}


def _problem(exc: Exception) -> str:
    """A plain sentence for the page. A refused key or no network: say what kind of failure, never what the service wrote."""
    if isinstance(exc, store.IndexProblem):
        return str(exc)  # our own plain sentence, never a key
    log.warning("Reading the knowledge base failed: %s", type(exc).__name__)
    log.debug("Reading the knowledge base, in full:", exc_info=exc)
    return f"The knowledge base could not be read ({type(exc).__name__}). Check PINECONE_API_KEY and the internet connection."


def chunks(name: str) -> dict:
    """The pieces the assistant searches for one document: {"source", "chunks", "truncated", "problem"}."""
    try:
        pieces, truncated = store.document_chunks(name)
    except Exception as exc:
        return {"source": name, "chunks": [], "truncated": False, "problem": _problem(exc)}
    return {"source": name, "chunks": pieces, "truncated": truncated, "problem": None}


def report(now: datetime | None = None) -> dict:
    """{"index": the index's facts | None, "documents": [...] | None, "truncated": bool, "problem": a plain sentence | None, "uploads": [...],
    "problems": how many uploads failed lately}. A document is {"source", "title", "chunks", "updated_at", "last_upload"}: updated_at is
    from the chunks, or else from the newest good upload record (None when neither is known), and last_upload is the newest upload attempt
    of that file ({"status", "at", "error"}) or None. The record never depends on Pinecone: when the index cannot be read, "problem" says
    why, "index" and "documents" are None, and the record is still there."""
    now = now or datetime.now(timezone.utc)
    out = {"index": None, "documents": None, "truncated": False, "problem": None, "uploads": uploads(), "problems": _problems(now)}
    try:
        found = store.inventory()
    except Exception as exc:
        out["problem"] = _problem(exc)
        return out
    latest, good = _history()
    documents = []
    for doc in found["documents"]:
        documents.append({**doc, "updated_at": doc["updated_at"] or good.get(doc["source"]), "last_upload": latest.get(doc["source"])})
    out.update(index=_index(found), documents=documents, truncated=found["truncated"])
    return out
