"""Step 1: decide what the message needs: the knowledge base, just chat, or an action (a ticket, a document, the attached file). Tidy the
search query and split it into parts."""
from app import mcp_client, studio
from app.agent import llm, prompts
from app.agent.state import AgentState, FollowUpDecision, RouteDecision, new_part

WEB_ON = "Web search turned on by you"
ACTIONS = {"ticket": "tickets", "my_tickets": "tickets", "document": "documents", "file": "documents"}  # route -> the MCP server it needs


def _possible(route: str, state: AgentState) -> bool:
    """An action whose server is off (or that needs a signed-in person, or an attached file, and has none) is answered from the KB."""
    if route not in ACTIONS:
        return True
    if not mcp_client.enabled(ACTIONS[route]):
        return False
    if route == "my_tickets":
        return bool(state.get("user"))
    return route != "file" or bool(state.get("user") and state.get("file_id"))


def route_question(state: AgentState) -> dict:
    """Reads: question, history, web_allowed. Writes: route, parts, query, also, public, also_public, trace. A follow-up also writes: standalone.

    parts = what the question asks for: one, or two when it holds two questions or problems (query and also).
    public = can public web pages answer that part at all?
    web_allowed = the person turned web search on for this question: the web may then be used even if the router judged it company-only.
    A follow-up ("what if it keeps disconnecting?") is restated so it makes sense on its own, and every later step works on that.
    The first message of a chat has no history, so it is routed exactly as before.
    """
    question = state["question"]
    history = state.get("history")
    message = question + prompts.ATTACHED if state.get("file_id") else question
    unsure = dict(route="kb", query=question, also="", public=False, also_public=False)  # unreadable reply: search the KB only, never the web
    if history:
        follow_up = studio.value("FOLLOW_UP").format(question=message, history=prompts.format_history(history))
        prompt = studio.value("ROUTER").format(question=follow_up)
        default = FollowUpDecision(**unsure, standalone=question)
        decision = llm.decide(FollowUpDecision, prompt, default, fast=studio.fast("route_question"))
        standalone = llm.one_line(decision.standalone, question)
    else:
        default = RouteDecision(**unsure)
        decision = llm.decide(RouteDecision, studio.value("ROUTER").format(question=message), default, fast=studio.fast("route_question"))
        standalone = question
    route = decision.route if _possible(decision.route, state) else "kb"
    kb = route == "kb"
    query = llm.one_line(decision.query, standalone) if kb or route == "file" else standalone
    also = llm.one_line(decision.also, "") if kb else ""
    if also == query:
        also = ""
    line = f"Router → {route.upper().replace('_', ' ')}"
    if kb and query != standalone:
        line += f" (search: {query})"
    if also:
        line += f" + also: {also}"
    trace = [f"Follow-up understood as: {standalone}", line] if standalone != question else [line]
    # A blank search means `query` is the message as typed, never cleaned of names and secrets, so it must stay off the web.
    cleaned = bool(decision.query.strip())
    # The person turned web search on, so a question that looks company-only may use the web. Not when the router's reply was unreadable
    # (the decision is the default), for the same reason.
    company_only = not decision.public or (bool(also) and not decision.also_public)  # either part of the question
    opened = kb and company_only and bool(state.get("web_allowed")) and decision is not default
    public = kb and cleaned and (decision.public or opened)
    also_public = bool(also) and (decision.also_public or opened)
    if opened and (cleaned or also):
        trace.append(WEB_ON)
    parts = [new_part(query, public)] + ([new_part(also, also_public)] if also else []) if kb else []
    out = {"route": route, "parts": parts, "query": query, "also": also, "public": public, "also_public": also_public, "trace": trace}
    if history:
        out["standalone"] = standalone
    return out
