"""What the Staff Portal reads about other people: the messages of a saved chat (its answers) and the email of each account.

This skips the database's privacy rules (the secret key), so it only ever reads (GET), and only /api/staff routes call it, which ask for the
admin key first (app/api/control.py). Nothing read here is written to disk or to a log.
"""
import logging
import time

from app.config import get_settings
from app.supabase.client import SupabaseError, configured, key_kind, request

log = logging.getLogger(__name__)

MESSAGE_LIMIT = 500  # the newest messages of one chat that are read
USERS_PER_PAGE = 1000
MAX_USER_PAGES = 10
CACHE_SECONDS = 300  # emails rarely change, and every staff page shows them
RETRY_SECONDS = 30  # after a failure, so a page does not wait on Supabase again straight away

_emails: tuple[float, str, dict[str, str]] | None = None  # (read at, project address, {user id: email})
_failed: tuple[float, str, str] | None = None  # (failed at, project address, message)


class StaffReadError(RuntimeError):
    """The chats or accounts could not be read. The message is plain text for the staff page and never holds a key."""


def _get(path: str, params: dict):
    settings = get_settings()
    if not (configured() and key_kind(settings.supabase_secret_key) == "secret"):
        raise StaffReadError("Set SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY and SUPABASE_SECRET_KEY in .env to see answers and emails.")
    try:
        reply = request("GET", path, key=settings.supabase_secret_key, params=params)
        if reply.status_code >= 300:
            log.warning("Supabase answered HTTP %s to a staff read of %s", reply.status_code, path)
            raise StaffReadError(f"Supabase refused to show this (HTTP {reply.status_code}).")
        return reply.json()
    except SupabaseError as exc:
        raise StaffReadError(str(exc)) from exc
    except ValueError as exc:
        raise StaffReadError("Supabase sent a reply that could not be read.") from exc


def messages(conversation_id: str) -> list[dict]:
    """The messages of one chat, oldest first. A chat its owner deleted gives an empty list."""
    params = {
        "conversation_id": f"eq.{conversation_id}",
        "select": "role,content,source_used,citations,created_at",
        "order": "id.desc",
        "limit": MESSAGE_LIMIT,
    }
    return _get("/rest/v1/messages", params)[::-1]


def emails() -> dict[str, str]:
    """{user id: email} for every account, kept in memory for a few minutes."""
    global _emails, _failed
    url, now = get_settings().supabase_url, time.monotonic()
    if _emails and _emails[1] == url and now - _emails[0] < CACHE_SECONDS:
        return _emails[2]
    if _failed and _failed[1] == url and now - _failed[0] < RETRY_SECONDS:
        raise StaffReadError(_failed[2])
    found: dict[str, str] = {}
    try:
        for page in range(1, MAX_USER_PAGES + 1):
            body = _get("/auth/v1/admin/users", {"page": page, "per_page": USERS_PER_PAGE})
            users = body.get("users", []) if isinstance(body, dict) else []
            found.update({u["id"]: u["email"] for u in users if u.get("id") and u.get("email")})
            if len(users) < USERS_PER_PAGE:
                break
    except StaffReadError as exc:
        _failed = (now, url, str(exc))
        raise
    _emails = (now, url, found)
    return found


def forget() -> None:
    """Drop what is kept (tests use it)."""
    global _emails, _failed
    _emails = _failed = None
