"""Starts the web app: the API under /api and the pages at /. Each page has a folder in ui/ (see ui/README.md)."""
import asyncio
import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import audit
from app.api import account, actions, admin, chat, control, conversations, streaming, users
from app.config import ROOT, get_settings
from app.headers import page_headers
from app.rag import store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)
_s = get_settings()
log.info("Knowledge base: index=%s namespace=%s embedding=%s", _s.pinecone_index_name, _s.pinecone_namespace, _s.embedding_model)


def warm_up() -> None:
    """Get the knowledge base ready before the first question. A problem here is only a warning: chat reports it properly when it is used."""
    try:
        store.warm_up()
    except Exception as exc:
        log.warning("Warm-up skipped: %s", exc)


def trim_audit() -> None:
    """Delete audit rows past the retention period. A problem here is only a warning: it is tried again each time a question is saved."""
    try:
        removed = audit.prune()
        if removed:
            log.info("Audit log: deleted %d row(s) older than %d days", removed, get_settings().audit_retention_days)
    except Exception as exc:
        log.warning("Audit clean-up skipped: %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    trim_audit()
    audit.start_sync()  # records an earlier run left waiting are copied to Supabase, in the background
    threading.Thread(target=warm_up, daemon=True).start()  # in the background, so the server is ready at once
    yield
    await streaming.wait_for_jobs()  # an answer still being made finishes and saves before the process ends
    await asyncio.to_thread(audit.stop_sync)  # and the last audit records are copied to Supabase, so nothing waits for the next start


MOVED = {  # where each page was before: a bookmark, or an old confirmation email, still lands on the right page. The query string is kept
    "index.html": "/", "chat.html": "/chat/", "login.html": "/login/",
    "overview.html": "/staff/overview/", "sessions.html": "/staff/sessions/", "kb.html": "/staff/kb/", "evals.html": "/staff/evals/", "health.html": "/staff/health/",
    # Executions and Failures became the Questions view of Sessions, which also reads their old ?id= and ?kind=
    "executions.html": "/staff/sessions/?show=questions", "failures.html": "/staff/sessions/?show=questions",
    "staff/executions": "/staff/sessions/?show=questions", "staff/failures": "/staff/sessions/?show=questions",
}


MAX_BODY_BYTES = admin.MAX_UPLOAD_BYTES + 1024 * 1024  # an upload at its limit, plus the form around it


class BodyLimit:
    """Stops reading a request after MAX_BODY_BYTES. The sign-in is only checked once the body has arrived, so without this anyone could
    make the server take in any amount."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        size = 0

        async def limited():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > MAX_BODY_BYTES:
                raise HTTPException(status_code=413, detail="That is too large to send.")
            return message

        await self.app(scope, limited, send)


class PageFiles(StaticFiles):
    """Serves the pages. The front page is ui/landing/, at "/". An old page address (MOVED) goes to the new one, with its query string (the fragment
    is kept by the browser). "no-cache" makes the browser check for a newer file each time (cheap when nothing changed), so an update shows up at
    once instead of a new page running an old script. Every file also carries the security headers (app/headers.py)."""

    def lookup_path(self, path):
        full_path, found = super().lookup_path(path)  # the file's real name, however the address spelled it
        if full_path.lower().endswith(".md"):  # the README files are notes for developers, not pages
            return "", None
        return full_path, found

    async def get_response(self, path, scope):
        old = path.replace("\\", "/")  # the path arrives in the operating system's own form, without a closing slash
        if old in MOVED:
            query, target = scope.get("query_string", b"").decode("latin-1"), MOVED[old]
            response = RedirectResponse(f"{target}{'&' if '?' in target else '?'}{query}" if query else target, status_code=307)
        else:
            response = await super().get_response("landing" if path == "." else path, scope)
        response.headers["Cache-Control"] = "no-cache"
        response.headers.update(page_headers(get_settings().supabase_url))
        return response


app = FastAPI(title="IT Support Agentic RAG Copilot", lifespan=lifespan)
app.add_middleware(BodyLimit)
app.include_router(chat.router, prefix="/api")
app.include_router(admin.router, prefix="/api")
app.include_router(control.router, prefix="/api")
app.include_router(account.router, prefix="/api")
app.include_router(conversations.router, prefix="/api")
app.include_router(users.router, prefix="/api")
app.include_router(actions.router, prefix="/api")
app.mount("/", PageFiles(directory=ROOT / "ui", html=True), name="ui")
