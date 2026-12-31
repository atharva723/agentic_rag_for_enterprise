"""The whole agent flow on one screen. Nodes do the work; the two rules below decide what runs next."""
import logging
from functools import lru_cache
from typing import Callable, Literal

from langchain_core.callbacks import get_usage_metadata_callback
from langgraph.graph import END, START, StateGraph

from app import studio
from app.agent import memory, progress
from app.agent.nodes.answerer import answer_direct, fallback_answer, generate_answer
from app.agent.nodes.files import read_file, write_document
from app.agent.nodes.grader import grade_evidence
from app.agent.nodes.retriever import retrieve_kb, search_web
from app.agent.nodes.rewriter import rewrite_query
from app.agent.nodes.router import route_question
from app.agent.nodes.tickets import draft_ticket, show_tickets
from app.agent.state import AgentState

log = logging.getLogger(__name__)


def after_router(state: AgentState) -> Literal["retrieve_kb", "answer_direct", "draft_ticket", "show_tickets", "read_file", "write_document"]:
    return {"kb": "retrieve_kb", "direct": "answer_direct", "ticket": "draft_ticket", "my_tickets": "show_tickets", "file": "read_file", "document": "write_document"}[state["route"]]


def after_grade(state: AgentState) -> Literal["generate_answer", "search_web", "rewrite_query", "fallback_answer"]:
    weak = [part for part in state["parts"] if part["grade"] != "good"]
    if not weak:
        return "generate_answer"
    if any(part["public"] and not part["web"] for part in weak):
        return "search_web"  # public pages could help a part the company documents did not cover
    if state["retries"] < studio.value("max_retries"):
        return "rewrite_query"  # still weak: rewrite those searches once, then search the KB again
    if len(weak) < len(state["parts"]):
        return "generate_answer"  # answer the part with good evidence, and say which part could not be confirmed
    return "fallback_answer"  # nothing good: answer as best we can, and say so


def build_graph():
    g = StateGraph(AgentState)
    g.add_node(route_question)
    g.add_node(retrieve_kb)
    g.add_node(search_web)
    g.add_node(grade_evidence)
    g.add_node(rewrite_query)
    g.add_node(generate_answer)
    g.add_node(answer_direct)
    g.add_node(fallback_answer)
    g.add_node(draft_ticket)
    g.add_node(show_tickets)
    g.add_node(read_file)
    g.add_node(write_document)

    g.add_edge(START, "route_question")
    g.add_conditional_edges("route_question", after_router)
    g.add_edge("retrieve_kb", "grade_evidence")
    g.add_edge("search_web", "grade_evidence")
    g.add_conditional_edges("grade_evidence", after_grade)
    g.add_edge("rewrite_query", "retrieve_kb")
    g.add_edge("generate_answer", END)
    g.add_edge("answer_direct", END)
    g.add_edge("fallback_answer", END)
    for action in ("draft_ticket", "show_tickets", "read_file", "write_document"):
        g.add_edge(action, END)
    return g.compile()


@lru_cache
def _graph():
    return build_graph()


def _tell(on_step: Callable[[dict], None], event: dict) -> None:
    """Pass one progress event on. A callback that fails must never cost the person their answer, so it only logs."""
    try:
        on_step(event)
    except Exception as exc:
        log.warning("Progress callback failed, carrying on: %s", exc)


def _invoke_with_progress(start: dict, on_step: Callable[[dict], None]) -> AgentState:
    """The same run as invoke(), told step by step. LangGraph's "tasks" stream says when a step is about to run (before it does the work)
    and when it finished, with what it wrote. The "values" stream carries the notes after each step, so the last one is the final state."""
    result = start
    for mode, chunk in _graph().stream(start, stream_mode=["tasks", "values"]):
        if mode == "values":
            result = chunk
        elif "result" in chunk:  # a step finished
            if chunk.get("error"):
                continue  # it failed. The error is raised in a moment, and the caller reports it
            written = chunk["result"] if isinstance(chunk["result"], dict) else {}
            _tell(on_step, {"step": chunk["name"], "status": "done", "lines": list(written.get("trace", []))})
        else:  # a step is about to run
            _tell(on_step, {"step": chunk["name"], "status": "start", "label": progress.running_label(chunk["name"], chunk["input"])})
    return result


def ask(
    question: str, history: list[dict] | None = None, on_step: Callable[[dict], None] | None = None, web: bool = False, user=None, file_id: str = ""
) -> AgentState:
    """Run the agent on one question and return the final state.

    history = the earlier exchanges of the SAME chat, oldest first: [{"question": ..., "answer": ...}]. Pass nothing for a chat's first message.
    Only the last MEMORY_TURNS are used, cut short, and only to understand a follow-up. Nothing is kept after the answer is written.

    on_step = optional. Called with a small dict as each step starts and finishes, so a page can show the path live (see progress.py).
    The answer is the same with or without it.

    web = True when the person turned web search on for this question. The company documents are still searched first, but the web may
    then be used even for a question the router judged company-only (see route_question). The search text is still the router's cleaned one.

    user = the signed-in person (app/supabase/auth.py), for their tickets and files. file_id = the document attached to this question.
    result["action"] is a draft (a ticket or a document) that the person must confirm before anything is created or changed.

    result["tokens"] says how many LLM tokens each model used for this question. It is also logged, so you can watch the free budget.

    The prompts, models and numbers are the ones published on the Agent Studio page (app/studio.py), the same from start to end.
    """
    with studio.pinned(), get_usage_metadata_callback() as usage:
        recent = memory.recent(history)
        start = {
            "question": question,
            "history": recent,
            "user": user,
            "file_id": file_id,
            "last_answer": history[-1]["answer"] if recent else "",
            "action": None,
            "query": question,
            "also": "",
            "public": False,
            "also_public": False,
            "web_allowed": web,
            "retries": 0,
            "parts": [],
            "docs": [],
            "citations": [],
            "trace": [],
        }
        result = _graph().invoke(start) if on_step is None else _invoke_with_progress(start, on_step)
    result["tokens"] = {model: counts["total_tokens"] for model, counts in usage.usage_metadata.items()}
    log.info("Tokens used: %s", result["tokens"] or "none")
    return result
