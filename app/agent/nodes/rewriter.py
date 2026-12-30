"""Retry step: rewrite the searches that did not find good evidence."""
from app import studio
from app.agent import llm
from app.agent.state import AgentState, QueryRewrite, asked, summary


def rewrite_query(state: AgentState) -> dict:
    """Reads: question (restated, for a follow-up), parts, retries. Writes: parts (new searches), the summary fields, retries (+1), trace.

    Only weak parts are rewritten, each from its own search, so two topics are never merged into one.
    retries always goes up, even if the reply is unreadable, so the retry limit in graph.py can never be skipped.
    """
    many = len(state["parts"]) > 1
    parts, lines = [], []
    for part in state["parts"]:
        if part["grade"] != "good":
            prompt = studio.value("REWRITER").format(question=part["query"] if many else asked(state), query=part["query"])
            decision = llm.decide(QueryRewrite, prompt, QueryRewrite(query=part["query"]), fast=studio.fast("rewrite_query"))
            part = {**part, "query": llm.one_line(decision.query, part["query"])}
            lines.append(f"Query rewritten → {part['query']}")
        parts.append(part)
    return {"parts": parts, **summary(parts), "retries": state["retries"] + 1, "trace": lines}
