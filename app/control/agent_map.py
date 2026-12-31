"""What the staff Agent Studio page shows: the agent's steps and arrows, what each step is told and asks (all of which can be changed there,
see app/studio.py), and the published versions.

The steps and arrows are read from the built graph, so a change to the flow shows up by itself. What each step asks and reads is written
here by hand, and tests/test_agent_map.py checks it against the code.
"""
from app import studio
from app.agent import prompts
from app.agent.graph import build_graph
from app.config import get_settings

# step -> (what it does, its AI calls as (name in studio.MODELS, what for), the prompts it sends, the numbers that change it)
STEPS = {
    "route_question": (
        "Decides if this is an IT question or small talk, writes the search words (splitting two problems), and judges if the web may be used.",
        [("route_question", "")], ["ROUTER", "FOLLOW_UP"], ["memory_turns"],
    ),  # fmt: skip
    "retrieve_kb": ("Finds the pieces of the company documents closest to the search words.", [], [], ["top_k"]),
    "search_web": ("Searches public web pages, only when that is allowed.", [], [], ["top_k"]),
    "grade_evidence": (
        "Checks whether the evidence for each part of the question is good enough to answer from.",
        [("grade_documents", "for documents"), ("grade_web", "for web pages")], ["GRADER", "KB_GRADER_RULE", "WEB_GRADER_RULE"], ["max_retries"],
    ),  # fmt: skip
    "rewrite_query": ("Writes a different search when the evidence was weak.", [("rewrite_query", "")], ["REWRITER"], []),
    "generate_answer": ("Writes the answer using only the evidence.", [("generate_answer", "")], ["ANSWER", "WEB_RULE"], []),
    "answer_direct": ("Replies to greetings and small talk.", [("answer_direct", "")], ["DIRECT"], []),
    "fallback_answer": ("Says plainly that it could not confirm an answer.", [("fallback_answer", "")], ["FALLBACK"], []),
    # The actions. Their AI model and wording are fixed in the code. They only write drafts: nothing changes until the person confirms
    "draft_ticket": ("Writes a ticket draft for the person to check (the small model).", [], [], []),
    "show_tickets": ("Looks up the person's tickets.", [], [], []),
    "read_file": ("Answers about the attached file, checking it against company documents (the big model).", [], [], []),
    "write_document": ("Writes a document draft from the company documents (the big model).", [], [], []),
}
TITLES = {
    "ROUTER": "Instructions", "FOLLOW_UP": "Added for a follow-up question", "GRADER": "Instructions", "KB_GRADER_RULE": "Extra rule for documents",
    "WEB_GRADER_RULE": "Extra rule for web pages", "REWRITER": "Instructions", "ANSWER": "Instructions", "WEB_RULE": "Extra rule for web answers",
    "DIRECT": "Instructions", "FALLBACK": "Instructions",
}  # fmt: skip
WHEN = {  # when an arrow that is not always taken is taken (the rules are after_router and after_grade in app/agent/graph.py)
    ("route_question", "retrieve_kb"): "IT question",
    ("route_question", "answer_direct"): "small talk",
    ("route_question", "draft_ticket"): "raise or change a ticket",
    ("route_question", "show_tickets"): "my tickets",
    ("route_question", "read_file"): "about the file",
    ("route_question", "write_document"): "make a document",
    ("grade_evidence", "generate_answer"): "good",
    ("grade_evidence", "search_web"): "weak, public",
    ("grade_evidence", "rewrite_query"): "weak, retry",
    ("grade_evidence", "fallback_answer"): "weak, give up",
}


def agent_map() -> dict:
    """{"version", "fallback_model", "models", "nodes", "edges", "history"}: the graph as LangGraph has it (with its start and end), what
    each step does with the live settings, and the published versions."""
    s, live = get_settings(), studio.current()
    graph = build_graph().get_graph()
    nodes = []
    for node in graph.nodes:
        does, calls, sends, numbers = STEPS.get(node, ("", [], [], []))  # the start and the end have nothing to show
        nodes.append({
            "id": node,
            "does": does,
            "models": [{"name": f"model:{call}", "title": f"AI model {what}".strip(), "value": live[f"model:{call}"]} for call, what in calls],
            "prompts": [{
                "name": name,
                "title": TITLES[name],
                "text": live[name],
                "blanks": sorted(studio.blanks(live[name])),
                "locked": [line for line in prompts.LOCKED if line in getattr(prompts, name)],
            } for name in sends],
            "settings": [{"name": n, "title": studio.label(n), "value": live[n], "min": studio.NUMBERS[n][0], "max": studio.NUMBERS[n][1]} for n in numbers],
        })  # fmt: skip
    edges = [{"from": e.source, "to": e.target, "conditional": e.conditional, "when": WHEN.get((e.source, e.target), "")} for e in graph.edges]
    return {
        "version": live["version"],
        "fallback_model": live["fallback_model"],
        "models": {"fast": s.groq_fast_model, "answer": s.groq_model},
        "nodes": nodes,
        "edges": edges,
        "history": studio.history(),
    }
