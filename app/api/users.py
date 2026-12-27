"""Admin-only: manage accounts and decide requests for staff access (the Users page). The database checks the caller is an admin with two-step
sign-in before anything changes."""
import logging
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.account import erase, refusals, require_admin
from app.supabase import access, accounts
from app.supabase.auth import User

log = logging.getLogger(__name__)


def admin_account(user: User = Depends(require_admin)) -> User:
    if not user.token:
        raise HTTPException(status_code=403, detail="Sign in with an admin account to manage users. The emergency key cannot.")
    return user


router = APIRouter(prefix="/admin/users")


def done(admin: User, what: str, user_id: UUID) -> dict:
    access.forget()  # the change applies from the next request
    log.info("Admin %s: %s account %s", admin.id, what, user_id)
    return {"ok": True}


class Role(BaseModel):
    role: Literal["user", "staff", "admin"]


class Suspend(BaseModel):
    suspended: bool


class Decision(BaseModel):
    approve: bool


@router.get("")
def list_users(admin: User = Depends(admin_account)):
    with refusals():
        return {"items": access.rpc(admin, "admin_users")}


@router.get("/requests")
def waiting_requests(admin: User = Depends(admin_account)):
    """Who is waiting for staff access, the longest wait first."""
    with refusals():
        return {"items": access.rpc(admin, "admin_requests")}


@router.get("/role-log")
def role_log(admin: User = Depends(admin_account)):
    """The newest requests, rejections and role changes."""
    with refusals():
        return {"items": access.rpc(admin, "admin_role_log")}


@router.post("/{user_id}/request")
def decide(user_id: UUID, body: Decision, admin: User = Depends(admin_account)):
    """Approve (the person becomes staff, never admin) or reject a waiting request."""
    with refusals():
        access.rpc(admin, "admin_decide", p_user=str(user_id), p_approve=body.approve)
    return done(admin, "approved" if body.approve else "rejected", user_id)


@router.put("/{user_id}/role")
def set_role(user_id: UUID, body: Role, admin: User = Depends(admin_account)):
    with refusals():
        access.rpc(admin, "admin_set_role", p_user=str(user_id), p_role=body.role)
    return done(admin, f"made {body.role}", user_id)


@router.post("/{user_id}/suspend")
def suspend(user_id: UUID, body: Suspend, admin: User = Depends(admin_account)):
    with refusals():
        access.rpc(admin, "admin_check", p_user=str(user_id))
        accounts.suspend(str(user_id), body.suspended)
        if body.suspended:
            access.rpc(admin, "admin_end_sessions", p_user=str(user_id))
    return done(admin, "suspended" if body.suspended else "unsuspended", user_id)


@router.post("/{user_id}/sign-out")
def sign_out(user_id: UUID, admin: User = Depends(admin_account)):
    with refusals():
        access.rpc(admin, "admin_end_sessions", p_user=str(user_id))
    return done(admin, "signed out", user_id)


@router.post("/{user_id}/reset-two-step")
def reset_two_step(user_id: UUID, admin: User = Depends(admin_account)):
    with refusals():
        access.rpc(admin, "admin_check", p_user=str(user_id))
        accounts.reset_two_step(str(user_id))
        access.rpc(admin, "admin_end_sessions", p_user=str(user_id))
    return done(admin, "reset two-step sign-in of", user_id)


@router.delete("/{user_id}")
def delete_user(user_id: UUID, admin: User = Depends(admin_account)):
    """Delete the account and all of the person's data."""
    with refusals():
        access.rpc(admin, "admin_check", p_user=str(user_id))
        erase(str(user_id))
    return done(admin, "deleted", user_id)
