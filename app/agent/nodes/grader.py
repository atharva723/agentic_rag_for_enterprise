"""Steps 3 and 6: is the evidence good enough to answer? Each part of the question is judged on its own."""
from app import studio
from app.agent import llm, prompts
from app.agent.state import AgentState, EvidenceGrade, Part, asked, summary


def grade_evidence(state: AgentState) -> dict:
    """Reads: question (restated, for a follow-up), parts. Writes: parts (a grade for each part with new evidence), the summary fields, trace.

    One part with no good evidence never sinks a part that has it.
    """
    many = len(state["parts"]) > 1
    parts, lines = [], []
    for part in state["parts"]:
        if part["grade"] is None:
            part = {**part, "grade": _grade(part, part["query"] if many else asked(state))}
            lines.append(_line(part, many))
        parts.append(part)
    return {"parts": parts, **summary(parts), "trace": lines}


def _grade(part: Part, question: str) -> str:
    if not part["docs"]:  # nothing to judge, so don't spend tokens
        return "weak"
    web = part["web"]
    prompt = studio.value("GRADER").format(
        question=question,
        evidence=prompts.format_evidence(part["docs"]),
        extra=studio.value("WEB_GRADER_RULE" if web else "KB_GRADER_RULE"),  # each stage has its own extra rule: live/private data for documents, news for web pages
    )
    step = "grade_web" if web else "grade_documents"  # as the code has it, web pages get the bigger model: they are noisier than our own documents
    return llm.decide(EvidenceGrade, prompt, EvidenceGrade(grade="weak"), fast=studio.fast(step)).grade  # unsure: weak


def _line(part: Part, many: bool) -> str:
    notes = [] if part["docs"] else ["nothing found"]
    if part["grade"] == "weak" and not part["web"] and not part["public"]:
        notes.append("company-only question, so no web search")
    which = f" for “{part['query']}”" if many else ""
    suffix = f" ({', '.join(notes)})" if notes else ""
    return f"{'Web' if part['web'] else 'KB'} evidence grade → {part['grade'].upper()}{which}{suffix}"
