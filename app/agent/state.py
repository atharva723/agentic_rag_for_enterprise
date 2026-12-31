"""The shared notes every step reads from and writes to, plus the shapes of the LLM's decisions."""
import operator
from itertools import zip_longest
from typing import Annotated, Literal

from langchain_core.documents import Document
from pydantic import BaseModel, Field
from typing_extensions import TypedDict

Route = Literal["kb", "direct", "ticket", "my_tickets", "file", "document"]  # the last four are actions (see router.py)
Grade = Literal["good", "weak"]
Source = Literal["private_kb", "web_search", "direct", "fallback", "action"]


class RouteDecision(BaseModel):
    """What the router LLM returns."""

    route: Route
    query: str = Field(description="A short search query for the message. For 'direct', repeat the message.")
    also: str = Field(description="A second short search query, only if the message asks about two separate things. Otherwise an empty string.")
    public: bool = Field(description="True if public web pages could answer it. False if it needs the company's own information.")
    also_public: bool = Field(description="The same test as public, for the second query alone. False if there is no second query.")


class Restated(BaseModel):
    """Listed first on purpose: the model fills the fields in order, so it has understood the message before it decides anything else."""

    standalone: str = Field(description="The new message rewritten as one complete question that makes sense without the earlier messages. The same words only if it is about a new topic.")


class FollowUpDecision(RouteDecision, Restated):
    """What the router LLM returns when the message is part of a conversation: the usual decision, plus the restated message."""


class EvidenceGrade(BaseModel):
    """What the grader LLM returns."""

    grade: Grade


class QueryRewrite(BaseModel):
    """What the rewriter LLM returns."""

    query: str = Field(description="The new search query.")


class Part(TypedDict):
    """One thing the question asks for (at most two). It has its own search, evidence and grade, so a part with no evidence never sinks
    or replaces the evidence of the other."""

    query: str  # what we search with (changes when the search is rewritten)
    public: bool  # may the web be searched for this part? False means it needs company information
    docs: list[Document]  # its current evidence, from the KB or the web
    web: bool  # is that evidence from the web?
    grade: Grade | None  # None = new evidence, not checked yet


def new_part(query: str, public: bool) -> Part:
    return {"query": query, "public": public, "docs": [], "web": False, "grade": None}


def take_turns(lists: list[list[Document]]) -> list[Document]:
    """Take turns from each list, so every part is represented even when the evidence is cut short. Repeats are skipped."""
    merged, seen = [], set()
    for group in zip_longest(*lists):
        for doc in group:
            if doc is not None and (doc.metadata["source"], doc.page_content) not in seen:
                seen.add((doc.metadata["source"], doc.page_content))
                merged.append(doc)
    return merged


def summary(parts: list[Part]) -> dict:
    """The flat fields the log, the evaluation and the staff pages read, worked out from the parts in this one place."""
    first, second = parts[0], parts[1] if len(parts) > 1 else None
    out = {
        "query": first["query"], "also": second["query"] if second else "",
        "public": first["public"], "also_public": bool(second and second["public"]),
        "docs": take_turns([p["docs"] for p in parts]),
    }  # fmt: skip
    if all(p["grade"] for p in parts):
        out["grade"] = "good" if all(p["grade"] == "good" for p in parts) else "weak"
    return out


class AgentState(TypedDict):
    question: str  # what the user asked (never changes)
    history: list[dict]  # earlier exchanges of this chat, oldest first: [{"question": ..., "answer": ...}]. Empty for a first message
    standalone: str  # a follow-up restated so it makes sense on its own. Only set for a follow-up: read it with asked()
    web_allowed: bool  # the person turned web search on for this question. Set by ask(), read only by the router, which then opens the web
    route: Route
    parts: list[Part]  # what the question asks for. Set by the router, filled in by search and grading. This is what the steps work on
    # The next six are copies of the parts, for the log, the evaluation and the staff pages (see summary())
    query: str
    also: str
    public: bool
    also_public: bool
    docs: list[Document]  # once answered: exactly the evidence the answer model read
    grade: Grade  # "good" only when every part is good
    retries: int  # how many times weak searches were rewritten
    answer: str
    source_used: Source  # "web_search" when any of the answer comes from the web
    citations: list[dict]  # [{"source": file or url, "type": "kb" | "web"}]
    trace: Annotated[list[str], operator.add]  # decision path; steps return new lines, they are appended
    tokens: dict[str, int]  # LLM tokens used per model for this question. Filled in by ask(), not by the steps
    user: object  # who is asking (app/supabase/auth.py User), for the MCP servers. None in the evaluation: the LLM never supplies it
    file_id: str  # the document attached to this question in the documents server, or ""
    last_answer: str  # the previous answer in full, so it can be saved or shortened as a document
    action: dict | None  # a draft the person must confirm before anything is created or changed


def asked(state: AgentState) -> str:
    """The question every step after the router works on: a follow-up restated to stand alone, otherwise what the user typed."""
    return state.get("standalone") or state["question"]
