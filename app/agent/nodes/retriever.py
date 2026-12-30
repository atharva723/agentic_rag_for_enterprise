"""Steps 2 and 5: collect evidence. First the private knowledge base, then the web. Each part of the question keeps its own evidence."""
import logging

from app.agent.state import AgentState, summary
from app.rag import store
from app.tools import web_search
from app.tools.web_search import WebSearchError

log = logging.getLogger(__name__)


def retrieve_kb(state: AgentState) -> dict:
    """Reads: parts. Writes: parts (new evidence), the summary fields, source_used="private_kb", trace.

    Searches the company documents for every part that is not good yet. A good part keeps what it has.
    """
    parts = [p if p["grade"] == "good" else {**p, "docs": store.search(p["query"]), "web": False, "grade": None} for p in state["parts"]]
    found = sum(len(p["docs"]) for p in parts if p["grade"] is None)
    return {"parts": parts, **summary(parts), "source_used": "private_kb", "trace": [f"Private KB retrieval → {found} chunks"]}


def search_web(state: AgentState) -> dict:
    """Reads: parts. Writes: parts (new evidence), the summary fields, source_used="web_search", trace.

    Only weak parts that may use the web are searched (one search credit each), and only their own evidence is replaced.
    If a search fails, the flow carries on (and says why in the trace) instead of crashing the chat.
    """
    parts, found, failed = [], 0, None
    for part in state["parts"]:
        if part["grade"] == "weak" and part["public"] and not part["web"]:
            try:
                docs = web_search.search(part["query"])
            except WebSearchError as exc:
                log.warning("Web search failed: %s", exc)
                docs, failed = [], exc
            found += len(docs)
            part = {**part, "docs": docs, "web": True, "grade": None}
        parts.append(part)
    line = f"Web search failed → {failed}" if failed else f"Web search → {found} results"
    return {"parts": parts, **summary(parts), "source_used": "web_search", "trace": [line]}
