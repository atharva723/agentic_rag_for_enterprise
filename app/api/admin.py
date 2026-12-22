"""Staff-only endpoints. Every route here needs the X-Admin-Key header."""
import logging
import secrets
import tempfile
import time
from pathlib import Path

from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile

from app.audit import note_upload
from app.config import get_settings
from app.rag import store
from app.rag.ingest import SUPPORTED, ingest_file

log = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


def require_admin(x_admin_key: str = Header(default="")) -> None:
    key = get_settings().admin_api_key
    if not key:  # nobody can get in, so say why instead of a misleading "Invalid admin key"
        raise HTTPException(status_code=403, detail="Staff tools are switched off. Set ADMIN_API_KEY in .env and restart the app.")
    if not secrets.compare_digest(x_admin_key.encode(), key.encode()):
        raise HTTPException(status_code=401, detail="Invalid admin key")


router = APIRouter(dependencies=[Depends(require_admin)])


@router.post("/ingest")
def ingest(file: UploadFile = File(...)):
    started = time.perf_counter()
    name = Path(file.filename or "").name  # drop any folder parts from the upload name
    size = None

    def note(status: str, **details) -> None:  # every attempt is written to the audit log, with the reason when it failed
        note_upload(name or "(no name)", status, size=size, duration_ms=round((time.perf_counter() - started) * 1000), **details)

    if Path(name).suffix.lower() not in SUPPORTED:
        note("rejected", error="Unsupported file type")
        raise HTTPException(status_code=400, detail=f"Supported types: {', '.join(sorted(SUPPORTED))}")
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        note("rejected", error="File too large (max 10 MB)")
        raise HTTPException(status_code=413, detail="File too large (max 10 MB)")
    size = len(data)
    dest = get_settings().upload_dir / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, ignore_cleanup_errors=True) as tmp:  # an earlier copy stays until the new one has loaded
        draft = Path(tmp) / name  # the same name: it is what the chunks are filed under
        draft.write_bytes(data)
        try:
            chunks = ingest_file(draft)
        except ValueError as exc:  # an empty or unreadable document
            note("failed", error=str(exc))
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:  # the knowledge base could not take it (Pinecone, the embedding model...): the page gets a plain 500, staff get the reason
            note("failed", error=f"{type(exc).__name__}: {exc}")
            raise
        draft.replace(dest)
    note("ok", chunks=chunks)
    return {"file": name, "chunks": chunks}


@router.delete("/documents/{name}")
def remove_document(name: str):
    """Delete one document from the knowledge base: its chunks leave Pinecone, so the assistant can no longer find or cite it. The original
    file is not touched, so uploading it again brings it back. A deletion that worked is written to the audit log; one that failed changed
    nothing worth recording, and the person sees why."""
    started = time.perf_counter()
    try:
        removed = store.delete_document(name)
    except RuntimeError as exc:  # no index: our own plain sentence
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:  # a refused key, no network: say what kind of failure, never what the service wrote
        log.warning("Deleting %r failed: %s", name, type(exc).__name__)
        log.debug("Deleting the document, in full:", exc_info=exc)
        raise HTTPException(status_code=502, detail=f"The document could not be deleted ({type(exc).__name__}). It may be partly deleted: look at the list.") from exc
    if not removed:
        raise HTTPException(status_code=404, detail="No such document.")
    note_upload(name, "deleted", chunks=removed, duration_ms=round((time.perf_counter() - started) * 1000))
    return {"file": name, "chunks": removed}
