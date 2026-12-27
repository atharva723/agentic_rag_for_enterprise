"""The staff portal's data: what the Overview, Sessions, Knowledge Base, Agent Studio, Evaluation and System Health pages show. Every route needs
a staff or admin account. They only read, except the ones that publish Agent Studio settings (admins only), start an evaluation (also to test a
draft), copy evaluation runs to Supabase and mark a question as reviewed."""
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field

from app import audit, studio
from app.api.account import require_admin, require_staff
from app.control import agent_map, evalruns, failures, kb, people, runs, sessions, system
from app.supabase.auth import User

router = APIRouter(prefix="/staff", dependencies=[Depends(require_staff)])
Staff = Annotated[User, Depends(require_staff)]  # for the routes that read other people's chats or emails, as this person

# tz = the viewer's time zone in minutes east of UTC (the browser's -getTimezoneOffset()), so a "day" in a report is the viewer's own day.
# The widest zones are UTC-12:00 and UTC+14:00.
# start and end are days the viewer picked (both included). Either one replaces `days`.
OutcomeName = Literal["company_docs", "web", "chat", "unconfirmed", "busy", "error", "failed", "problem", "attention"]
FIRST_DAY, LAST_DAY = date(2000, 1, 1), date(2100, 1, 1)
Day = Annotated[date | None, Query(ge=FIRST_DAY, le=LAST_DAY)]


def list_filters(
    staff: Staff,
    days: int = Query(30, ge=1, le=3650),
    tz: int = Query(0, ge=-720, le=840),
    user: str = Query("", max_length=100, description="the start of a user id, or part of an email"),
    q: str = Query("", max_length=200, description="part of a question"),
    limit: int = Query(25, ge=1, le=100),
    before: int | None = Query(None, ge=1, description="where the page before this one ended (its `next`)"),
    start: Day = None,
    end: Day = None,
    min_tokens: int = Query(0, ge=0, le=10_000_000, description="on the sessions list, for the whole chat"),
) -> dict:
    """The filters the three lists share, under the names the reports take."""
    user = user.strip()
    return {
        "days": days, "tz_minutes": tz, "user": user, "user_ids": people.ids_for(user, staff), "text": q.strip(), "limit": limit, "before": before,
        "start": start, "end": end, "min_tokens": min_tokens,
    }  # fmt: skip


Filters = Annotated[dict, Depends(list_filters)]


@router.get("/overview")
def overview(staff: Staff, days: int = Query(30, ge=1, le=365), tz: int = Query(0, ge=-720, le=840)):
    """Questions, outcomes, where answers came from, how long they took, a count per day, the latest executions and the Groq tokens used in the
    last 24 hours (questions and evaluation runs)."""
    report = runs.overview(days, tz)
    since = datetime.now(timezone.utc) - timedelta(days=1)
    return {**report, "recent": people.named(report["recent"], staff), "usage": runs.usage_since(since, evalruns.tokens_since(since))}


@router.get("/executions")
def executions(
    staff: Staff,
    filters: Filters,
    status: Literal["ok", "busy", "error"] | None = None,
    source: Literal["private_kb", "web_search", "fallback", "direct", "none"] | None = None,
    outcome: OutcomeName | None = None,
):
    """One page of executions, newest first, that match every filter given: `{"items", "total", "next"}`."""
    found = runs.executions(status=status, source=source, outcome=outcome, **filters)
    return {**found, "items": people.named(found["items"], staff)}


@router.get("/executions/{run_id}")
def execution(staff: Staff, run_id: int = Path(ge=1)):
    """One execution in full: its steps with their times, the router's decision, the evidence the grader saw, the sources and any error."""
    found = runs.execution(run_id)
    if found is None:
        raise HTTPException(status_code=404, detail="No such execution")
    return people.named([found], staff)[0]


class Review(BaseModel):
    reviewed: bool


@router.post("/executions/{run_id}/review")
def review(body: Review, run_id: int = Path(ge=1)):
    """Mark a question as reviewed (or take the mark off). The mark is kept on this server only."""
    if not audit.set_reviewed(run_id, body.reviewed):
        raise HTTPException(status_code=404, detail="No such execution")
    return {"id": run_id, "reviewed": body.reviewed}


@router.get("/agent")
def agent():
    """The Agent Studio page: the agent's steps and arrows, what each step is told and asks (the live settings), and the published versions."""
    return agent_map.agent_map()


class Publish(BaseModel):
    base: int = Field(ge=0)  # the version the person was editing
    changes: dict[str, str | int | bool] = Field(min_length=1, max_length=50)  # {setting: new value}, see app/studio.py


class TestDraft(Publish):
    level: Literal["search", "agent", "judge", "followups"]


class Restore(BaseModel):
    base: int = Field(ge=0)
    version: int = Field(ge=0)  # 0 = the code's own settings


def _studio(make):
    """make(), with app/studio.py's refusals turned into replies in plain words."""
    try:
        return make()
    except studio.Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="No such version") from exc


@router.post("/agent/publish", dependencies=[Depends(require_admin)])
def publish_settings(body: Publish):
    """Make the changes a new version, live from the next question. 409 when another version was published since `base`, 422 (in plain words)
    when a value cannot be used, such as a prompt that lost a safety line or a blank."""
    return {"version": _studio(lambda: studio.publish(body.base, body.changes))}


@router.post("/agent/restore", dependencies=[Depends(require_admin)])
def restore_settings(body: Restore):
    """Make an earlier version live again, as a new version (history is never rewritten)."""
    return {"version": _studio(lambda: studio.restore(body.base, body.version))}


@router.post("/agent/test", status_code=202)
def test_draft(body: TestDraft):
    """Run an evaluation with the changes, without publishing them, as `python -m evals --draft` in a process of its own. The checks and their
    costs are the Evaluation page's, and `followups` asks the follow-up questions (about 35,000 tokens). Returns the status; refuses like publish,
    with 409 while a run goes and 422 for a search check of changes it cannot measure."""
    changes = _studio(lambda: studio.draft(body.base, body.changes))
    if body.level == "search" and "top_k" not in changes:
        raise HTTPException(status_code=422, detail="The search check only measures the results per search, so it cannot test these changes. Choose an agent check.")
    try:
        return evalruns.start(body.level, draft=changes)
    except evalruns.EvalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.get("/agent/test")
def draft_test():
    """How the run in progress is going (`draft` says whether it is a draft test) and the newest draft test beside the published settings:
    `{"status", "draft", "result"}`, where `result` is null until a draft has been tested."""
    state = evalruns.status()
    return {"status": state, "draft": state["note"] == evalruns.DRAFT_NOTE, "result": evalruns.draft_test()}


@router.get("/users")
def users(staff: Staff):
    """Everyone who has asked something, for the user filter: `{"items": [{"id", "email", "questions", "last_at"}], "problem"}`."""
    return people.users(staff)


@router.get("/sessions")
def chat_sessions(staff: Staff, filters: Filters, outcome: OutcomeName | None = None):
    """One page of chats, the one with the newest question first: `{"items", "totals", "next"}`. A chat is listed when one of its questions
    matches, and its numbers cover the whole chat. `totals` counts every match: the chats, the people, their questions, the failed ones and the
    ones that need attention."""
    found = sessions.sessions(outcome=outcome, **filters)
    return {**found, "items": people.named(found["items"], staff)}


@router.get("/sessions/{conversation_id}")
def chat_session(staff: Staff, conversation_id: str = Path(min_length=1, max_length=64)):
    """One chat in full: its facts and its questions oldest first, each with its flags and answer, or 404. `answers_problem` says why answers are
    missing."""
    found = sessions.session(conversation_id)
    if found is None:
        raise HTTPException(status_code=404, detail="No such session")
    return people.named([sessions.with_answers(found, staff)], staff)[0]


@router.get("/failures")
def failed_questions(
    staff: Staff,
    filters: Filters,
    kind: Literal["responses", "retrievals", "busy", "error", "attention"] | None = Query(None, description="which failures to keep"),
):
    """One page of failures, newest first: `{"items", "total", "next", "counts", "reasons", "truncated"}`. A failed response got no answer (the AI
    service was busy, or something broke). A failed retrieval was answered, but no good evidence was found, so the answer says it is not confirmed."""
    found = failures.failures(kind=kind, **filters)
    return {**found, "items": people.named(found["items"], staff)}


@router.get("/kb")
def knowledge_base():
    """The Knowledge Base page: the documents the assistant can search (read from Pinecone), the latest uploads and deletions, and how many
    uploads failed lately: `{"index", "documents", "truncated", "problem", "uploads", "problems"}`. When Pinecone cannot be read, `problem`
    says why and the uploads are still there."""
    return kb.report()


@router.get("/kb/documents")
def document_chunks(name: str = Query(min_length=1, max_length=300)):
    """The pieces the assistant searches for one document: `{"source", "chunks", "truncated", "problem"}`."""
    return kb.chunks(name)


@router.get("/health")
def health(fresh: bool = Query(False, description="check again now (at most once every few seconds)")):
    """Is each service the assistant depends on working? Groq, Pinecone, Tavily, Supabase and the audit log, each with a status, a plain
    sentence and the time its check took: `{"checked_at", "started_at", "services": [{"id", "name", "short", "status", "detail", "notes", "ms"}]}`.
    status is `ok`, `warn`, `bad` or `off` (not set up). The checks are read-only, cost nothing and are kept for 30 seconds."""
    return system.health(fresh)


@router.get("/evals")
def evaluations():
    """The Evaluation page: the runs of the evaluation tool (`python -m evals`), newest first, without their questions, and whether one is going now:
    `{"source": "supabase" | "local", "notice", "items", "status"}`. The runs come from the Supabase table eval_runs, or from the files in data/evals/
    when the table cannot be used (the notice says why)."""
    return evalruns.runs()


@router.get("/evals/status")
def evaluation_status():
    """Is an evaluation running (and how far), or how did the last one end? `{"state": "idle" | "running" | "done" | "failed", ...}`. The page asks every
    few seconds while a run goes."""
    return evalruns.status()


@router.get("/evals/{run_id}")
def evaluation(run_id: str = Path(max_length=60, pattern=f"^{evalruns.ID}$")):
    """One run in full, with the result of every question, or 404."""
    found = evalruns.run(run_id)
    if found is None:
        raise HTTPException(status_code=404, detail="No such evaluation run")
    return found


@router.post("/evals/sync")
def sync_evaluations():
    """Copy the runs saved on this computer to the Supabase table (`python -m evals --sync`): `{"ok", "message"}`."""
    try:
        return evalruns.sync()
    except evalruns.EvalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


class StartRun(BaseModel):
    level: Literal["search", "agent", "judge"]


@router.post("/evals/run", status_code=202)
def start_evaluation(body: StartRun):
    """Start an evaluation, as `python -m evals` in a process of its own: `search` is the free search check, `agent` asks the real agent a sample of
    questions (about 30,000 Groq tokens), `judge` adds the AI judge (about 40,000). One at a time: a second request is a 409 while a run goes.
    Returns the status."""
    try:
        return evalruns.start(body.level)
    except evalruns.EvalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
