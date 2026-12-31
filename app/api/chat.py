"""What the saved-chat routes share: run_agent() (the one place the agent is called from) and the health check."""
from collections.abc import Callable

from fastapi import APIRouter, HTTPException

from app import mcp_client
from app.agent.graph import ask

router = APIRouter()
FEATURES = {"tickets": "tickets", "files": "documents"}  # what the chat page calls it -> the MCP server that does it


def run_agent(question: str, history: list[dict], on_step: Callable[[dict], None] | None = None, web: bool = False, user=None, file_id: str = "") -> dict:
    """Run the agent. The AI provider's rate limit (free plans are small) becomes a plain 429 "busy" message.
    on_step, when given, hears about each step as it starts and finishes (see app/agent/progress.py).
    web = the person turned web search on for this question (see ask() in app/agent/graph.py).
    user and file_id are for the actions: the signed-in person and the document attached to the question."""
    options = {}  # only what is used is passed on, so a stand-in agent that takes just (question, history) keeps working
    if on_step:
        options["on_step"] = on_step
    if web:
        options["web"] = True
    if user and (mcp_client.enabled("tickets") or mcp_client.enabled("documents")):
        options["user"] = user
    if file_id:
        options["file_id"] = file_id
    try:
        return ask(question, history, **options)
    except Exception as exc:
        if getattr(exc, "status_code", None) == 429:
            raise HTTPException(
                status_code=429, detail="The AI service is busy or its daily limit is used up. Please try again in a few minutes."
            ) from exc
        raise


@router.get("/health")
def health():
    on = [feature for feature, server in FEATURES.items() if mcp_client.enabled(server)]
    return {"status": "ok", **({"features": on} if on else {})}  # the chat page shows only the buttons that work
