"""What the Staff Portal reads about other people: the messages of a saved chat (its answers) and the email of each account.

Asked AS the signed-in staff member, through database functions that check the role themselves (and two-step sign-in for an admin)
(supabase/access_schema.sql). No secret key, and nothing read here is written to disk or to a log.
"""
import time

from app.config import get_settings
from app.supabase import access
from app.supabase.auth import User

CACHE_SECONDS = 300  # emails rarely change, and every staff page shows them
RETRY_SECONDS = 30  # after a failure, so a page does not wait on Supabase again straight away
NEEDS_ACCOUNT = "Sign in with your staff account to see answers and emails. The emergency key cannot read them."

_emails: tuple[float, str, dict[str, str]] | None = None  # (read at, project address, {user id: email})
_failed: tuple[float, str, str] | None = None  # (failed at, project address, message)


class StaffReadError(RuntimeError):
    """The chats or accounts could not be read. The message is plain text for the staff page and never holds a key."""


def _ask(staff: User, name: str, **args):
    if not (staff and staff.token):
        raise StaffReadError(NEEDS_ACCOUNT)
    try:
        return access.rpc(staff, name, **args)
    except access.AccessError as exc:
        raise StaffReadError(str(exc)) from exc


def messages(conversation_id: str, staff: User) -> list[dict]:
    """The newest messages of one chat (500 at most), oldest first. A chat its owner deleted gives an empty list."""
    return (_ask(staff, "staff_messages", p_conversation=conversation_id) or [])[::-1]


def emails(staff: User) -> dict[str, str]:
    """{user id: email} for every account, kept in memory for a few minutes."""
    global _emails, _failed
    if not (staff and staff.token):
        raise StaffReadError(NEEDS_ACCOUNT)
    url, now = get_settings().supabase_url, time.monotonic()
    if _emails and _emails[1] == url and now - _emails[0] < CACHE_SECONDS:
        return _emails[2]
    if _failed and _failed[1] == url and now - _failed[0] < RETRY_SECONDS:
        raise StaffReadError(_failed[2])
    try:
        found = _ask(staff, "staff_emails") or {}
    except StaffReadError as exc:
        _failed = (now, url, str(exc))
        raise
    _emails = (now, url, found)
    return found


def forget() -> None:
    """Drop what is kept (after an account is deleted, and in tests)."""
    global _emails, _failed
    _emails = _failed = None
