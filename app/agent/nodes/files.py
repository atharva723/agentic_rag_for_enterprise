"""File steps: answer about the person's attached file, or write a document for them to check. The documents server keeps files; all the
writing is done here. Nothing is saved until the person presses Save (app/api/actions.py). File text never reaches the web."""
import re
from uuid import uuid4

from pydantic import BaseModel, Field

from app import mcp_client
from app.agent import llm, prompts
from app.agent.nodes.answerer import LOOK_ALIKES, citations_of, plain, plain_reply
from app.agent.state import AgentState, asked, take_turns
from app.mcp_client import documents
from app.rag import store

READ_CHARS = 12_000  # of a file, to answer about it: about 3,000 tokens
EDIT_CHARS = 8_000  # of a file or draft, to rewrite it, so the whole reply fits the free plan's per-minute limit
EVIDENCE_CHARS = 8_000  # of company documents, to write a document from
UNAVAILABLE = "The file service is not available right now. Try again in a moment."


class DocumentPlan(BaseModel):
    title: str
    topics: list[str] = Field(description="Up to 4 short searches of the company documents. Empty when the request only saves or reformats what is already written.")


def _reply(answer: str, line: str, action: dict | None = None, citations: list | None = None, docs: list | None = None) -> dict:
    return {"answer": answer, "source_used": "action", "citations": citations or [], "action": action, "docs": docs or [], "trace": [line]}


def _attached(state: AgentState) -> dict | str:
    """The attached file, or the words that say why it cannot be read."""
    try:
        return documents.read(state["user"], state["file_id"])
    except mcp_client.McpRefused:
        return "That file is no longer available (files are kept for 24 hours). Please attach it again."
    except mcp_client.McpDown:
        return UNAVAILABLE


def read_file(state: AgentState) -> dict:
    """Reads: question, query, user, file_id. Writes: answer, source_used, citations, trace."""
    file = _attached(state)
    if isinstance(file, str):
        return _reply(file, "Attached file could not be read")
    docs = prompts.fitting(store.search(state["query"]))  # company rules to check the file against. No model call
    prompt = prompts.FILE.format(question=asked(state), name=file["title"].replace('"', "'"), content=file["content"][:READ_CHARS], evidence=prompts.format_evidence(docs))
    answer = plain_reply(prompt, llm.writer())
    if len(file["content"]) > READ_CHARS:
        answer += "\n\nThe file is long, so only its first part was read."
    return _reply(answer, "Answered from your file")


def write_document(state: AgentState) -> dict:
    """Reads: question, last_answer, user, file_id. Writes: answer (the document), action (the draft), docs, source_used, citations, trace.

    With a file attached, the request changes that document. Otherwise it writes a new one, from the company documents where needed.
    """
    question, previous, current = asked(state), state.get("last_answer") or "", None
    if state.get("file_id") and state.get("user"):
        current = _attached(state)
        if isinstance(current, str):
            return _reply(current, "Attached file could not be read")
        if len(current["content"]) > EDIT_CHARS:
            return _reply("That file is too long for me to rewrite (about three pages at most). Ask me about a part of it instead.", "File too long to rewrite")
    start = current["content"][:600] if current else "(none)"
    plan = llm.decide(DocumentPlan, prompts.DOCUMENT_PLAN.format(question=question, previous=previous[:600] or "(none)", current=start), DocumentPlan(title=question[:80], topics=[question]))
    topics = [topic for topic in (llm.one_line(t, "") for t in plan.topics[:4]) if topic]
    if current and not topics:  # a changed file is always checked against the company's documents, whatever the plan says
        topics = [llm.one_line(current["content"], current["title"])]
    docs = prompts.fitting(take_turns([store.search(topic) for topic in topics]), EVIDENCE_CHARS)
    prompt = prompts.DOCUMENT.format(
        question=question,
        current=current["content"] if current else "(none)",
        previous=previous[:EDIT_CHARS] if previous and not current else "(none)",
        evidence=prompts.format_evidence(docs, EVIDENCE_CHARS) or "(none)",
    )
    text = str(llm.writer(max_tokens=2000).invoke(prompt).content).translate(LOOK_ALIKES).strip()
    text = re.sub(r"^```\w*\n|\n```$", "", text).strip()  # some models wrap the whole reply in a code block
    if not text:
        return _reply("The assistant sent an empty reply. Please ask again.", "Document could not be written")
    heading = re.match(r"#\s+(.+)", text)
    title = (heading[1] if heading else (current["title"] if current else plan.title)).replace("*", "").strip()[:150] or "Document"
    action = {"kind": "update_document" if current else "create_document", "title": title, "content": text}
    action |= {"document_id": state["file_id"]} if current else {"request_id": str(uuid4())}
    # The file keeps the Markdown. The chat shows plain text, like every other answer
    return _reply(plain(text), f"Document draft → {len(docs)} company document chunks used", action, citations_of(docs), docs)
