"""What a person does with their own click: confirm a draft, attach or download a file, and the staff's work on tickets.
The model only ever wrote a draft. These routes act on the click, through the MCP servers (app/mcp_client/)."""
import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, UploadFile
from fastapi import Path as PathParam
from pydantic import BaseModel, Field

from app import mcp_client
from app.api.account import require_staff
from app.api.limits import allow_requests
from app.control import people
from app.mcp_client import documents, tickets
from app.supabase.auth import User

log = logging.getLogger(__name__)
router = APIRouter()

MAX_FILE_BYTES = 5 * 1024 * 1024
UPLOAD_TYPES = (".pdf", ".docx", ".txt", ".md")
FILE_ID = r"^[A-Za-z0-9_-]{1,64}$"
MEDIA = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "md": "text/markdown; charset=utf-8"}

Text = Annotated[str, Field(min_length=1, max_length=100_000)]
Title = Annotated[str, Field(min_length=1, max_length=150)]
Status = Literal["open", "in_progress", "resolved", "closed"]


@contextmanager
def server_errors():
    """A server that says no is a plain 400 in its own words. One that is off or down is a 503."""
    try:
        yield
    except mcp_client.McpRefused as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except mcp_client.McpDown as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# ---- the Confirm button on a draft -------------------------------------------------------------------------------------


class NewTicket(BaseModel):
    kind: Literal["create_ticket"]
    request_id: str = Field(min_length=8, max_length=64)
    title: str = Field(min_length=3, max_length=120)
    description: str = Field(min_length=10, max_length=4000)
    category: Literal["hardware", "software", "network", "account", "security", "other"] = "other"
    affected: Literal["me", "team", "many", "site"] = "me"
    workaround: bool = False
    security: bool = False


class TicketChange(BaseModel):
    kind: Literal["update_ticket"]
    number: int = Field(ge=1)
    status: Literal["open", "closed"] | None = None
    comment: str = Field("", max_length=2000)


class NewDocument(BaseModel):
    kind: Literal["create_document"]
    request_id: str = Field(min_length=8, max_length=64)
    title: Title
    content: Text


class DocumentChange(BaseModel):
    kind: Literal["update_document"]
    document_id: str = Field(pattern=FILE_ID)
    title: Title
    content: Text


Action = Annotated[NewTicket | TicketChange | NewDocument | DocumentChange, Field(discriminator="kind")]
CONFIRM = {"create_ticket": tickets.create, "update_ticket": tickets.update, "create_document": documents.create, "update_document": documents.update}


@router.post("/actions")
def confirm(action: Action, user: User = Depends(allow_requests)):
    """The person pressed Confirm (or Save). Returns the ticket, or the saved document's id."""
    with server_errors():
        result = CONFIRM[action.kind](user, **action.model_dump(exclude={"kind"}, exclude_none=True))
    log.info("Account %s confirmed %s", user.id, action.kind)
    return result


# ---- attaching and downloading files ---------------------------------------------------------------------------------


@router.post("/files")
def upload(file: UploadFile, user: User = Depends(allow_requests)):
    """Attach a file to the chat. It goes to the documents server, never into the company knowledge base."""
    name = Path(file.filename or "").name
    if Path(name).suffix.lower() not in UPLOAD_TYPES:
        raise HTTPException(status_code=415, detail=f"Only {', '.join(UPLOAD_TYPES)} files can be attached.")
    data = file.file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="That file is larger than 5 MB.")
    with server_errors():
        made = documents.upload(user, name, data)
    return {"file_id": made["document_id"], "title": made["title"]}


@router.get("/files/{file_id}")
def download(file_id: str = PathParam(pattern=FILE_ID), format: Literal["docx", "md"] = "docx", user: User = Depends(allow_requests)):
    """Your document as a Word or Markdown file."""
    with server_errors():
        data = documents.download(user, file_id, format)
    return Response(data, media_type=MEDIA[format], headers={"Content-Disposition": f'attachment; filename="document-{file_id[:8]}.{format}"'})


# ---- the staff Tickets page --------------------------------------------------------------------------------------------


@router.get("/staff/tickets")
def staff_tickets(status: Status | None = None, limit: int = Query(200, ge=1, le=500), staff: User = Depends(require_staff)):
    """Everyone's tickets, the most recently changed first, with each person's email."""
    with server_errors():
        found = tickets.find(staff, everyone=True, status=status, limit=limit)
    return {"items": _with_emails(found, staff)}


@router.get("/staff/tickets/{number}")
def staff_ticket(number: int, staff: User = Depends(require_staff)):
    with server_errors():
        ticket = tickets.get(staff, number)
    involved = [{"owner": ticket["owner"]}, *({"owner": event["author"]} for event in ticket["events"])]
    emails = {person["user_id"]: person.get("email") for person in _with_emails(involved, staff)}
    events = [{**event, "email": emails.get(event["author"])} for event in ticket["events"]]
    return {**ticket, "email": emails.get(ticket["owner"]), "events": events}


class StaffChange(BaseModel):
    status: Status | None = None
    priority: Literal["P1", "P2", "P3", "P4"] | None = None
    comment: str = Field("", max_length=2000)


@router.post("/staff/tickets/{number}")
def change_ticket(number: int, change: StaffChange, staff: User = Depends(require_staff)):
    """Staff move a ticket on, set its priority or reply."""
    with server_errors():
        tickets.update(staff, number, **change.model_dump(exclude_none=True))
    return staff_ticket(number, staff)


def _with_emails(items: list[dict], staff: User) -> list[dict]:
    return people.named([{**item, "user_id": item["owner"]} for item in items], staff)
