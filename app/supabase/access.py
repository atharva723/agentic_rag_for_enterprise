"""What a signed-in person may do, asked of the database AS that person (supabase/access_schema.sql): is the sign-in still live, what is their
role, and the functions for access requests, staff and admins. The database checks the role itself, so a mistake in a route cannot hand out more.
"""
import logging
import time

from app.supabase.auth import User
from app.supabase.client import SupabaseError, request

log = logging.getLogger(__name__)

CACHE_SECONDS = 10  # shortcut: a sign-out or role change made straight in Supabase can take this long to apply. 0 = ask on every request
ENDED = "Your sign-in has ended. Please sign in again."
NOT_NOW = "Your sign-in could not be checked right now. Please try again in a moment."
NOT_SET_UP = "Sign-in is not fully set up: run supabase/access_schema.sql in the Supabase SQL editor (see supabase/README.md)."

_cache: dict[tuple[str, str], tuple[float, dict]] = {}  # (user id, session id) -> (when asked, the answer)


class AccessError(Exception):
    """401 = sign in again, 403/404/409/422 = the database refused, 503 = it could not be asked. The message is plain text for the user."""

    def __init__(self, message: str, status: int = 503):
        super().__init__(message)
        self.status = status


def rpc(user: User, name: str, **args):
    """Call one of our database functions as this user."""
    try:
        reply = request("POST", f"/rest/v1/rpc/{name}", token=user.token, json=args)
        if reply.status_code < 300:
            return reply.json() if reply.content else None
        body = reply.json()
    except SupabaseError as exc:
        raise AccessError(NOT_NOW) from exc
    except ValueError as exc:
        raise AccessError(NOT_NOW) from exc
    code = str(body.get("code", "")) if isinstance(body, dict) else ""
    if code.startswith("PT"):  # our own refusals, written for the user
        raise AccessError(str(body.get("message", "")), reply.status_code)
    if code == "PGRST202":  # no such function
        raise AccessError(NOT_SET_UP)
    if reply.status_code == 401:
        raise AccessError(ENDED, 401)
    log.warning("Supabase answered HTTP %s %s to %s", reply.status_code, code, name)
    raise AccessError(NOT_NOW)


def lookup(user: User) -> dict:
    """{"role": "user" | "staff" | "admin", "only_admin": bool} for a live sign-in. Raises AccessError(401) when it has ended."""
    key, now = (user.id, user.session_id), time.monotonic()
    found = _cache.get(key)
    if not found or now - found[0] >= CACHE_SECONDS:
        answer = rpc(user, "my_access")
        if not (isinstance(answer, dict) and answer.get("live") is True):
            _cache.pop(key, None)
            raise AccessError(ENDED, 401)
        if len(_cache) >= 1000:
            _cache.clear()
        found = _cache[key] = (now, answer)
    return found[1]


def forget() -> None:
    """Ask the database again next time (after a sign-out, a suspension or a role change made here)."""
    _cache.clear()
