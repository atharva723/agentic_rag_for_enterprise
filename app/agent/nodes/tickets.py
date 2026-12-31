"""Ticket steps: write a ticket draft for the person to check, or show their tickets. Nothing is created or changed here: that happens only
when the person presses Confirm (app/api/actions.py)."""
import re
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from app import mcp_client
from app.agent import llm, prompts
from app.agent.state import AgentState, asked
from app.mcp_client import tickets

URGENT_PHONE = "+1-555-0142"  # the 24x7 line, from data/kb "Contacting IT Support"


class TicketDraft(BaseModel):
    change: Literal["new", "comment", "close", "reopen"]
    number: int = Field(description="The existing ticket's number, or 0 for a new ticket.")
    title: str
    description: str
    category: Literal["hardware", "software", "network", "account", "security", "other"]
    affected: Literal["me", "team", "many", "site"]
    workaround: bool
    security: bool


def _reply(answer: str, line: str, action: dict | None = None) -> dict:
    return {"answer": answer, "source_used": "action", "citations": [], "action": action, "trace": [line]}


def draft_ticket(state: AgentState) -> dict:
    """Reads: question, history. Writes: answer, action (the draft), source_used, citations, trace."""
    question = asked(state)
    history = prompts.format_history(state.get("history") or []) or "(none)"
    default = TicketDraft(change="new", number=0, title=question[:80], description=question, category="other", affected="me", workaround=False, security=False)
    draft = llm.decide(TicketDraft, prompts.TICKET.format(question=question, history=history), default)
    if draft.change != "new":
        if draft.number <= 0:
            return _reply("Which ticket? Say “show my tickets” to see their numbers.", "Ticket → which one?")
        status = {"close": "closed", "reopen": "open"}.get(draft.change)
        action = {"kind": "update_ticket", "number": draft.number, "status": status, "comment": draft.description.strip()[:2000] if draft.change == "comment" else ""}
        verb = {"comment": "add a note to", "close": "close", "reopen": "reopen"}[draft.change]
        return _reply(f"I can {verb} ticket T-{draft.number}. Check it below and press Confirm. Nothing changes until you do.", "Ticket change → waiting for your confirmation", action)
    title, description = draft.title.strip() or question, draft.description.strip() or question
    action = {
        "kind": "create_ticket",
        "request_id": str(uuid4()),  # pressing Confirm twice makes one ticket
        "title": (title if len(title) >= 3 else "Support request")[:120],
        "description": (description if len(description) >= 10 else f"Reported: {description}")[:4000],
        "category": draft.category,
        "affected": draft.affected,
        "workaround": draft.workaround,
        "security": draft.security,
    }
    answer = "I drafted a ticket below. Check it, then press Confirm. Nothing is sent until you do."
    if draft.security or draft.affected in ("many", "site"):  # the tickets server's rule for P1
        answer = f"This looks urgent. Call {URGENT_PHONE} now: do not wait for a ticket.\n\n{answer}"
    return _reply(answer, "Ticket draft → waiting for your confirmation", action)


def show_tickets(state: AgentState) -> dict:
    """Reads: question, user. Writes: answer, source_used, citations, trace. Only reads tickets, so nothing needs confirming."""
    number = re.search(r"\b(?:ticket\s*#?\s*|t-)(\d+)\b", asked(state), re.IGNORECASE)
    try:
        if number:
            ticket = tickets.get(state["user"], int(number[1]))
            history = [f"- {e['at'][:10]} {e['text']}" for e in ticket["events"]]
            return _reply("\n".join([_line(ticket), "", ticket["description"], "", "History:", *history]), f"Looked up ticket T-{ticket['number']}")
        found = tickets.find(state["user"], limit=10)
    except mcp_client.McpRefused as exc:
        return _reply(str(exc), "Ticket lookup refused")
    except mcp_client.McpDown:
        return _reply(f"The ticket service is not available right now. Try again in a moment, or call {URGENT_PHONE}.", "Ticket service not available")
    if not found:
        return _reply("You have no tickets. Say “raise a ticket” and describe the problem to make one.", "Looked up your tickets → none")
    return _reply("Your tickets, newest change first:\n" + "\n".join(f"- {_line(t)}" for t in found), f"Looked up your tickets → {len(found)}")


def _line(ticket: dict) -> str:
    return f"T-{ticket['number']} · {ticket['priority']} · {ticket['status'].replace('_', ' ')} · {ticket['title']}"
