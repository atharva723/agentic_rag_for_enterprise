"""Account actions that need the secret key (Supabase's admin API): suspend, reset two-step sign-in, delete. The caller asks the database
first whether it may (access.rpc(user, "admin_check", ...)). Also checks a password, before a person deletes their own account.
"""
import logging

from app.config import get_settings
from app.supabase.client import SupabaseError, key_kind, request

log = logging.getLogger(__name__)

FOREVER = "876000h"  # 100 years


class AccountError(Exception):
    """The message is plain text for the user and never holds a key."""

    def __init__(self, message: str, status: int = 503):
        super().__init__(message)
        self.status = status


def ready() -> None:
    """Raise before anything is changed when the secret key is missing."""
    if key_kind(get_settings().supabase_secret_key) != "secret":
        raise AccountError("Accounts cannot be managed here: SUPABASE_SECRET_KEY is not set in .env.")


def _send(method: str, path: str, **kwargs):
    try:
        return request(method, path, **kwargs)
    except SupabaseError as exc:
        raise AccountError(str(exc)) from exc


def _admin(method: str, path: str, *, may_be_gone: bool = False, **kwargs):
    ready()
    reply = _send(method, f"/auth/v1/admin/users/{path}", key=get_settings().supabase_secret_key, **kwargs)
    if reply.status_code >= 300 and not (may_be_gone and reply.status_code == 404):
        log.warning("Supabase answered HTTP %s to an account change (%s)", reply.status_code, method)
        raise AccountError(f"Supabase refused this (HTTP {reply.status_code}).")
    return reply


def suspend(user_id: str, suspended: bool) -> None:
    _admin("PUT", user_id, json={"ban_duration": FOREVER if suspended else "none"})


def reset_two_step(user_id: str) -> None:
    """Remove the person's authenticator, so they set up a new one at their next staff sign-in."""
    for factor in _admin("GET", f"{user_id}/factors").json():
        _admin("DELETE", f"{user_id}/factors/{factor['id']}", may_be_gone=True)


def delete(user_id: str) -> None:
    """The account and, through the database, its chats, messages, role and sign-ins."""
    _admin("DELETE", user_id, may_be_gone=True)


def password_ok(email: str, password: str) -> bool:
    """Is this the account's password? Tried as a sign-in of its own, which is ended again at once."""
    reply = _send("POST", "/auth/v1/token", params={"grant_type": "password"}, json={"email": email, "password": password})
    if reply.status_code == 200:
        _send("POST", "/auth/v1/logout", token=reply.json().get("access_token"), params={"scope": "local"})
        return True
    if reply.status_code in (400, 401):
        return False
    raise AccountError("The password could not be checked right now. Wait a minute and try again.")
