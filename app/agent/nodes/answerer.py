"""Final steps: write the reply. One function for each way the flow can end."""
import re
from datetime import date

from langchain_core.documents import Document

from app import studio
from app.agent import llm, prompts
from app.agent.state import AgentState, asked, take_turns

WEB_NOTICE = "No company document answers this, so the answer below comes from public web sources. Please check it before acting on it."
MIXED_NOTICE = "Part of this answer comes from public web pages, not company documents. Please check that part before acting on it."
MISSING_NOTICE = "Not confirmed: {parts}. Please ask the IT Service Desk about that."
MIXED_RULE = "- Only some of the evidence is from web pages. Items named by file are company documents: follow them for company rules.\n"
MISSING_RULE = "- The evidence does not cover: {parts}. Do not answer or guess that part. A note about it is added after your answer.\n"
FALLBACK_NOTICE = "I could not confirm this from the company documents or the web, so treat the answer below as general guidance only."
COMPANY_ONLY_NOTICE = "I could not confirm this from the company documents, so treat the answer below as general guidance only."
LIVE_WORDS = re.compile(r"\b(now|today|current|currently|latest|newest|recent|recently|this (?:week|month|year))\b", re.IGNORECASE)
STALE_AFTER_DAYS = 7

# The models like to write look-alike characters. They show up as odd gaps, and copying a file name or link from the page breaks.
LOOK_ALIKES = str.maketrans(
    {"\u2010": "-", "\u2011": "-", "\u00a0": " ", "\u2009": " ", "\u202f": " ", "\u200b": None}  # hyphens, no-break and thin spaces, zero-width space
)


def _age_warning(question: str, docs: list[Document]) -> str:
    """For a "now" or "latest" question, say so when even the newest page is old. Done in code because the model can be fooled
    by a page that says "updated a minute ago" (that only says when the page was saved)."""
    if not LIVE_WORDS.search(question):
        return ""
    dates = []
    for doc in docs:
        try:
            dates.append(date.fromisoformat(doc.metadata.get("published_date") or ""))
        except ValueError:  # no date, or an odd one
            pass
    if not dates:
        return ""
    newest = max(dates)
    days = (date.today() - newest).days
    if days <= STALE_AFTER_DAYS:
        return ""
    return f"Heads up: the newest page I found is dated {newest.isoformat()} ({days} days ago), so it may not show the situation today. For the live state, check the service's own official website."


def plain(text: str) -> str:
    """The chat page shows plain text. Drop the markdown symbols the model sometimes adds anyway, and make look-alike characters plain."""
    text = text.translate(LOOK_ALIKES)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"(?<!\*)\*(?=\S)([^*\n]+?)(?<=\S)\*(?!\*)", r"\1", text)  # *italic*, but not "* bullet" lines
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
    return text.replace("`", "")


def plain_reply(prompt: str, model) -> str:
    text = plain(str(model.invoke(prompt).content).strip())
    return text or "The assistant sent an empty reply. Please ask again."


def _reply(prompt: str, step: str) -> str:
    return plain_reply(prompt, llm.writer(fast=studio.fast(step)))


def citations_of(docs: list[Document]) -> list[dict]:
    """One entry per source (a file name or a web address), in the order the evidence was found."""
    found: dict[str, dict] = {}
    for doc in docs:
        meta = doc.metadata
        kind = "web" if prompts.is_web(doc) else "kb"
        found.setdefault(meta["source"], {"source": meta["source"], "type": kind, "title": meta.get("title", "")})
    return list(found.values())


def generate_answer(state: AgentState) -> dict:
    """Reads: question (restated, for a follow-up), parts. Writes: answer, docs (what the model read), source_used, citations, trace.

    Answers ONLY from the parts with good evidence, and says which part could not be confirmed. An answer that uses web pages always
    starts with a notice that it is not all from company documents. Sources are cited only for evidence the model was given.
    """
    question = asked(state)
    good = [p for p in state["parts"] if p["grade"] == "good"]
    missing = "; ".join(f"“{p['query']}”" for p in state["parts"] if p["grade"] != "good")
    docs = prompts.fitting(take_turns([p["docs"] for p in good]))
    web_docs = [d for d in docs if prompts.is_web(d)]
    used_web, used_kb = bool(web_docs), len(web_docs) < len(docs)
    extra = studio.value("WEB_RULE").format(today=date.today().isoformat()) if used_web else ""  # the model cannot know the date, so a stale page would look current
    if used_web and used_kb:
        extra += MIXED_RULE
    if missing:
        extra += MISSING_RULE.format(parts=missing)
    prompt = studio.value("ANSWER").format(question=question, evidence=prompts.format_evidence(docs), extra=extra)
    answer = _reply(prompt, "generate_answer")
    if used_web:
        notices = [MIXED_NOTICE if used_kb else WEB_NOTICE, _age_warning(question, web_docs)]
        answer = "\n\n".join([n for n in notices if n] + [answer])
    if missing:
        answer += "\n\n" + MISSING_NOTICE.format(parts=missing)
    came_from = " and ".join(name for name, used in (("PRIVATE KB", used_kb), ("WEB SEARCH", used_web)) if used)
    return {
        "answer": answer,
        "docs": docs,
        "source_used": "web_search" if used_web else "private_kb",
        "citations": citations_of(docs),
        "trace": [f"Answer generated from {came_from}"],
    }


def answer_direct(state: AgentState) -> dict:
    """Reads: question (restated, for a follow-up). Writes: answer, source_used="direct", trace. Plain chat, no search."""
    return {
        "answer": _reply(studio.value("DIRECT").format(question=asked(state)), "answer_direct"),
        "source_used": "direct",
        "trace": ["Direct answer (no search)"],
    }


def fallback_answer(state: AgentState) -> dict:
    """Reads: question (restated, for a follow-up), parts. Writes: answer, source_used="fallback", citations, trace.

    Best-effort reply that always starts with a notice that the evidence was too weak. No sources are cited.
    The notice only mentions the web if the web could have helped (and was searched).
    """
    body = _reply(studio.value("FALLBACK").format(question=asked(state)), "fallback_answer")
    notice = FALLBACK_NOTICE if any(p["public"] for p in state["parts"]) else COMPANY_ONLY_NOTICE
    return {
        "answer": f"{notice}\n\n{body}",
        "source_used": "fallback",
        "citations": [],
        "trace": ["Fallback answer: not enough evidence"],
    }
