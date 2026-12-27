"""Who asked: the email of each account, put beside the numbers from the audit log. Emails come from Supabase (app/supabase/staff_reads.py,
asked as the staff member looking) and are never stored. When they cannot be read, a person shows as their id."""
from app.control import runs
from app.supabase import staff_reads
from app.supabase.auth import User

LIMIT = 500  # people the filter suggests, the most recently active first


def _emails(staff: User) -> tuple[dict[str, str], str | None]:
    try:
        return staff_reads.emails(staff), None
    except staff_reads.StaffReadError as exc:
        return {}, str(exc)


def named(items: list[dict], staff: User) -> list[dict]:
    """The items with an `email` beside each user_id (None when it is not known)."""
    if not any(item.get("user_id") for item in items):
        return items
    names = _emails(staff)[0]
    return [{**item, "email": names.get(item.get("user_id"))} for item in items]


def ids_for(text: str, staff: User) -> list[str]:
    """The ids of the accounts whose email holds this text, so a person can be asked for by email."""
    if not text:
        return []
    wanted = text.lower()
    return [user_id for user_id, email in _emails(staff)[0].items() if wanted in email.lower()][:LIMIT]


def users(staff: User) -> dict:
    """Everyone who has asked something: {"items": [{"id", "email", "questions", "last_at"}], "problem": why there are no emails, or None}."""
    rows = runs.read(
        "SELECT user_id, COUNT(*) AS questions, MAX(created_at) AS last_at FROM query_audit WHERE user_id <> '' GROUP BY user_id ORDER BY MAX(id) DESC LIMIT ?",
        (LIMIT,),
    )
    names, problem = _emails(staff)
    return {"items": [{"id": row["user_id"], "email": names.get(row["user_id"]), "questions": row["questions"], "last_at": row["last_at"]} for row in rows], "problem": problem}
