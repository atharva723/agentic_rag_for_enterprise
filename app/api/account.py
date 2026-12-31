"""Accounts: who is signed in and what they may do, their devices, a copy of their data, deleting their account, and what the sign-in
page needs to know.

A route asks for one of three things: current_user (anyone signed in), require_staff (staff or admin) or require_admin. The token is checked
here (app/supabase/auth.py), and the database says whether that sign-in is still live and what role the person has (app/supabase/access.py).
Only admin accounts need two-step sign-in. An employee can ask for staff access, which an admin approves (app/api/users.py).
"""
import logging
import secrets
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from app import audit, mcp_client
from app.config import get_settings
from app.mcp_client import documents, tickets
from app.ratelimit import RateLimiter, wait_text
from app.supabase import access, accounts, audit_store, auth, conversations, staff_reads
from app.supabase.client import configured, key_kind

log = logging.getLogger(__name__)

router = APIRouter()
bearer = HTTPBearer(auto_error=False)  # a missing token is answered below, in plain words
password_tries = RateLimiter()

SECOND_STEP = "Finish two-step sign-in to do this."


@contextmanager
def refusals():
    """Turn "Supabase said no" and "Supabase could not be asked" into the plain HTTP answer."""
    try:
        yield
    except (auth.AuthError, access.AccessError, accounts.AccountError, conversations.ChatStoreError) as exc:
        headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else None
        raise HTTPException(status_code=exc.status, detail=str(exc), headers=headers) from exc
    except audit_store.AuditStoreError as exc:
        log.warning("Deleting a person's records failed: %s", exc)
        raise HTTPException(status_code=503, detail="The data could not be deleted right now. Nothing else was changed: please try again.") from exc


def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> auth.User:
    """The signed-in user, with their role. Add `user: auth.User = Depends(current_user)` to a route to make it need a sign-in.

    The browser sends `Authorization: Bearer <login token>`. Answers 401 when there is no valid token or the sign-in has ended (sign in
    again), and 503 when the check cannot be done right now (accounts are switched off, or Supabase cannot be reached).
    """
    if credentials is None:
        raise HTTPException(status_code=401, detail="Please sign in.", headers={"WWW-Authenticate": "Bearer"})
    with refusals():
        user = auth.verify_token(credentials.credentials)
        return replace(user, role=access.lookup(user)["role"])


def _require(roles: tuple[str, ...], x_admin_key: str, credentials: HTTPAuthorizationCredentials | None) -> auth.User:
    if x_admin_key:  # the emergency key: a way in when accounts cannot be used. Off unless ADMIN_API_KEY is set
        key = get_settings().admin_api_key
        if not key:
            raise HTTPException(status_code=403, detail="The emergency admin key is switched off.")
        if not secrets.compare_digest(x_admin_key.encode(), key.encode()):
            raise HTTPException(status_code=401, detail="Invalid admin key")
        log.warning("A staff route was opened with the emergency admin key")
        return auth.User(id="", email="emergency key", token="", role="admin")
    user = current_user(credentials)
    if user.role not in roles:
        raise HTTPException(status_code=403, detail="Only an admin can do this." if roles == ("admin",) else "This is for IT staff only.")
    if user.role == "admin" and user.aal != "aal2":
        raise HTTPException(status_code=403, detail=SECOND_STEP)
    return user


def require_staff(x_admin_key: str = Header(default=""), credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> auth.User:
    """A staff or admin account. An admin must have passed two-step sign-in."""
    return _require(("staff", "admin"), x_admin_key, credentials)


def require_admin(x_admin_key: str = Header(default=""), credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> auth.User:
    """An admin account that has passed two-step sign-in."""
    return _require(("admin",), x_admin_key, credentials)


def erase(user_id: str) -> None:
    """Delete all of one person's data: their tickets and files (on the MCP servers), their logged questions (Supabase and this server),
    then the account, which takes their chats, messages, role and sign-ins with it. The account goes last, so a failure leaves it there
    to try again."""
    accounts.ready()
    person = auth.User(id=user_id, email="", token="")  # the servers only read the id and role from a pass
    for server in (documents, tickets):
        if mcp_client.enabled(server.SERVER):
            try:
                server.delete_all(person)
            except (mcp_client.McpDown, mcp_client.McpRefused) as exc:
                raise HTTPException(status_code=503, detail=f"The data could not be deleted right now ({server.SERVER} service). Please try again.") from exc
    audit.erase_person(user_id)
    accounts.delete(user_id)
    staff_reads.forget()
    access.forget()


# ---- the signed-in person's own account ---------------------------------------------------------------------------------------


@router.get("/me")
def me(user: auth.User = Depends(current_user)):
    return {"id": user.id, "email": user.email, "role": user.role, "aal": user.aal}


@router.get("/me/sessions")
def my_sessions(user: auth.User = Depends(current_user)):
    """The devices signed in to this account, the most recently used first."""
    with refusals():
        return {"items": access.rpc(user, "my_sessions")}


@router.delete("/me/sessions/{session_id}")
def end_session(session_id: UUID, user: auth.User = Depends(current_user)):
    with refusals():
        ended = access.rpc(user, "end_session", p_session=str(session_id))
    access.forget()
    if not ended:
        raise HTTPException(status_code=404, detail="That sign-in has already ended.")
    return {"ok": True}


@router.delete("/me/sessions")
def sign_out_everywhere(user: auth.User = Depends(current_user)):
    with refusals():
        access.rpc(user, "end_all_sessions")
    access.forget()
    return {"ok": True}


@router.get("/me/staff-request")
def my_staff_request(user: auth.User = Depends(current_user)):
    """`{"request": {"status", "requested_at", "again_at"}}`, or `{"request": null}` when this person never asked."""
    with refusals():
        return {"request": access.rpc(user, "my_staff_request")}


@router.post("/me/staff-request")
def ask_for_staff_access(user: auth.User = Depends(current_user)):
    """Ask an admin for staff access. The database allows one waiting request, and none for a while after a rejection."""
    with refusals():
        request = access.rpc(user, "request_staff_access")
    log.info("Account %s asked for staff access", user.id)
    return {"request": request}


@router.get("/me/export")
def export(user: auth.User = Depends(current_user)):
    """A copy of this person's data: their chats with every message, and the questions the audit log holds."""
    with refusals():
        chats = conversations.everything(user)
    raised = []
    if mcp_client.enabled("tickets"):
        try:
            raised = tickets.find(user, limit=500)
        except (mcp_client.McpDown, mcp_client.McpRefused) as exc:
            raise HTTPException(status_code=503, detail="Your tickets could not be read right now. Please try again.") from exc
    return {
        "account": {"email": user.email, "id": user.id},
        "made_at": datetime.now(timezone.utc).isoformat(),
        "chats": chats,
        "tickets": raised,  # files are not included: they are forgotten within 24 hours
        "logged_questions": audit.records_of(user.id),
    }


class Password(BaseModel):
    password: str = Field(min_length=1, max_length=200)


@router.post("/me/delete")
def delete_me(body: Password, user: auth.User = Depends(current_user)):
    """Delete this account and all its data. Needs the password again, so a browser left signed in is not enough."""
    if user.role == "admin" and user.aal != "aal2":
        raise HTTPException(status_code=403, detail=SECOND_STEP)
    with refusals():
        if access.lookup(user).get("only_admin"):
            raise HTTPException(status_code=409, detail="You are the only admin. Make someone else an admin first.")
        refused = password_tries.take(user.id, {60: 5})
        if refused:
            raise HTTPException(status_code=429, detail=f"Too many tries. Please wait {wait_text(refused.wait)}.")
        accounts.ready()
        if not accounts.password_ok(user.email, body.password):
            raise HTTPException(status_code=403, detail="That password is not right.")
        erase(user.id)
    log.info("Account %s deleted by its owner", user.id)
    return {"ok": True}


@router.get("/config")
def sign_in_settings():
    """What the sign-in page needs to talk to Supabase. It is all safe to show to anyone, so no sign-in is needed to read it."""
    if not configured():
        return {"supabase": None}  # accounts are switched off: the chat page says so instead of asking for a sign-in
    settings = get_settings()
    if key_kind(settings.supabase_publishable_key) != "publishable":  # a secret key here would be handed to every visitor
        raise HTTPException(
            status_code=503,
            detail="SUPABASE_PUBLISHABLE_KEY in .env is not a publishable key (sb_publishable_...). The secret key must never be shown in a browser.",
        )
    return {"supabase": {"url": settings.supabase_url.rstrip("/"), "publishable_key": settings.supabase_publishable_key}}
