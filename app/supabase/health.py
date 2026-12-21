"""Read-only facts about the Supabase project, for the staff health page. Nothing is created, changed or deleted, and no login is needed:
the two calls are made as nobody, with the publishable key, like the sign-in page's own.

It does not repeat `python -m app.supabase.check`, which proves the set-up in depth. This answers the smaller question "is it working
right now?": the project answers, sign-in is on, and the chat tables are there and closed to anyone who is not signed in.
"""
from app.config import get_settings
from app.supabase.client import SupabaseError, key_kind, request


def _refused(status: int) -> str:
    """Plain words for a reply that is not a success. Never holds a key."""
    if status in (401, 403):
        return "Supabase refused the publishable key. Check SUPABASE_PUBLISHABLE_KEY in .env."
    if status == 404:
        return "Supabase says there is nothing at that address. Check SUPABASE_URL in .env."
    if status >= 500:
        return f"Supabase had a problem on its side (HTTP {status}). Try again later."
    return f"Supabase rejected the check (HTTP {status})."


def status() -> dict:
    """What the project says about itself.

    Returns {"email_login": bool, "sign_ups_open": bool, "email_confirmation": bool, "chat_tables": "ok" | "missing" | "open" | "unknown"}.
    "open" means someone who is not signed in can read chats, which must never happen. Raises SupabaseError (plain text, never a key) when
    Supabase is not set up, the publishable key is really the secret key, the project cannot be reached, or it does not answer as expected."""
    key = get_settings().supabase_publishable_key
    if key and key_kind(key) == "secret":  # the one dangerous mistake: /api/config would hand it to every visitor, so it refuses
        raise SupabaseError("SUPABASE_PUBLISHABLE_KEY holds a secret key. Swap them: only the publishable key may be shown in a browser.")
    reply = request("GET", "/auth/v1/settings")
    if reply.status_code != 200:
        raise SupabaseError(_refused(reply.status_code))
    try:
        project = reply.json()
        email_login = bool(project.get("external", {}).get("email"))
        sign_ups_open, email_confirmation = not project.get("disable_signup"), not project.get("mailer_autoconfirm")
    except (ValueError, AttributeError) as exc:
        raise SupabaseError("Supabase sent a reply that could not be read.") from exc

    tables = request("GET", "/rest/v1/conversations", params={"select": "id", "limit": 1})
    if tables.status_code == 404:
        chat_tables = "missing"
    elif tables.status_code in (401, 403):
        chat_tables = "ok"  # closed to anyone who is not signed in: exactly right
    elif tables.status_code == 200:
        try:
            chat_tables = "ok" if tables.json() == [] else "open"
        except ValueError:
            chat_tables = "unknown"
    else:
        chat_tables = "unknown"
    return {"email_login": email_login, "sign_ups_open": sign_ups_open, "email_confirmation": email_confirmation, "chat_tables": chat_tables}
