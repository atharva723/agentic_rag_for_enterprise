"""What the System Health page and the Overview's health strip show: are the services the assistant depends on working?

health() runs five read-only checks side by side (one for each service) and keeps the answer for 30 seconds, so the pages can ask as often as
they like without calling anyone's API each time. Tavily's own answer is kept longer (USAGE_KEEP): it lets its usage page be read only 10
times in 10 minutes. A check changes nothing, spends no AI token and uses no search credit: Groq is asked
for its list of models, Pinecone to describe the index, Tavily for its usage figures and Supabase for its public settings.

A check never raises. Whatever goes wrong becomes a status and a plain sentence for the page. The sentences are our own words: a service's
reply is never passed on as it is, so a service cannot put its own text, or a key it echoes back, on the page. Keys are never in them.
"""
import logging
import re
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

import httpx

from app.config import get_settings
from app.control import runs
from app.rag import store
from app.supabase import health as supabase_health
from app.supabase.client import SupabaseError, configured
from app.tools import web_search
from app.tools.web_search import WebSearchError

log = logging.getLogger(__name__)

STARTED_AT = datetime.now(timezone.utc)  # this module is imported as the app starts, so this is when the server began

GROQ_MODELS = "https://api.groq.com/openai/v1/models"
HTTP_TIMEOUT = 8  # seconds for the one call to Groq
CACHE_SECONDS = 30  # an answer is reused this long
REFRESH_EVERY = 5  # the Refresh button checks again, but never more often than this
DEADLINE = 10  # seconds to wait for all the checks together. Pinecone's own client keeps retrying for about 15 seconds when it cannot connect
USAGE_KEEP = 300  # seconds Tavily's answer is reused: it lets its usage page be read only 10 times in 10 minutes, and every page of the portal asks
LOW_CREDITS = 0.8  # Tavily: this share of the plan used counts as running low
STATUSES = ("ok", "warn", "bad", "off")  # ok = working. warn = works but needs attention. bad = a problem. off = not set up
PAUSED = "A free Supabase project pauses after a week without use: open the Supabase dashboard to wake it."
USAGE_LIMITED = "The credits could not be counted: Tavily lets this count be read only 10 times in 10 minutes, and that is used up for now. Web searches are not affected."

_lock = threading.Lock()  # one set of checks at a time: a second visitor waits for the first one's answer instead of starting more
_cache: dict = {}  # {"at": when (by _clock), "value": the last answer}
_usage: dict = {}  # {"at": when (by _clock), "result": what the Tavily check made of Tavily's last answer}
_clock = time.monotonic  # tests move it


def forget() -> None:
    """Drop the kept answers, so the next call checks again. For tests."""
    with _lock:
        _cache.clear()
        _usage.clear()


def _result(status: str, detail: str, *notes: str) -> dict:
    return {"status": status, "detail": detail, "notes": list(notes)}


def _plural(n: int, word: str) -> str:
    return f"{n:,} {word}" + ("" if n == 1 else "s")


def _network_problem(exc: BaseException) -> bool:
    """Did the call fail because the network did (no connection, a timeout)? The services' own libraries wrap those in their own types, so
    look through the whole chain of causes."""
    for _ in range(6):
        if isinstance(exc, (httpx.HTTPError, OSError)):  # OSError covers a timeout and a refused connection
            return True
        exc = exc.__cause__ or exc.__context__
        if exc is None:
            return False
    return False


def _problem(service: str, status: int, key_name: str) -> dict:
    """A reply that was not a success, in plain words. Only the status number is used, never the service's own message."""
    if status in (401, 403):
        return _result("bad", f"{service} refused the API key. Check {key_name} in .env.")
    if status == 429:
        return _result("warn", f"{service} is limiting requests right now. Questions may be refused for a minute.")
    if status >= 500:
        return _result("bad", f"{service} had a problem on its side (HTTP {status}). Try again later.")
    return _result("bad", f"{service} rejected the check (HTTP {status}).")


def _failed(service: str, exc: Exception, key_name: str) -> dict:
    """A call that raised, in plain words: from its status number or the kind of failure, never from its message."""
    code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return _problem(service, code, key_name)
    if _network_problem(exc):
        return _result("bad", f"{service} could not be reached ({type(exc).__name__}). Check the internet connection.")
    log.warning("The %s check failed in an unexpected way: %s at %s", service, type(exc).__name__, _where(exc))
    log.debug("The %s check, in full:", service, exc_info=exc)
    return _result("bad", f"{service} answered in a way this page did not expect ({type(exc).__name__}). See the server log.")


def _where(exc: BaseException) -> str:
    """Where an unexpected error was raised (file and line), for the log. Not its message: a message could quote a key."""
    frames = traceback.extract_tb(exc.__traceback__)
    return f"{Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else "unknown"


# ---- the five checks ----------------------------------------------------------------------------------------------------------


def _groq() -> dict:
    s = get_settings()
    if not s.groq_api_key:
        return _result("off", "No GROQ_API_KEY is set, so the assistant cannot write answers. Put it in .env and restart the app.")
    try:
        with httpx.Client(timeout=HTTP_TIMEOUT) as client:  # the list of models: it spends no tokens
            reply = client.get(GROQ_MODELS, headers={"Authorization": f"Bearer {s.groq_api_key}"})
    except httpx.HTTPError as exc:
        return _failed("Groq", exc, "GROQ_API_KEY")
    if reply.status_code != 200:
        return _problem("Groq", reply.status_code, "GROQ_API_KEY")
    try:
        usable = {m["id"] for m in reply.json()["data"] if m.get("active", True) is not False}
    except (ValueError, KeyError, TypeError, AttributeError):
        return _result("bad", "Groq sent a reply that could not be read.")
    absent = [f"{model} (set by {var})" for var, model in (("GROQ_MODEL", s.groq_model), ("GROQ_FAST_MODEL", s.groq_fast_model)) if model not in usable]
    if absent:
        return _result("bad", f"Groq does not offer {' or '.join(dict.fromkeys(absent))} to this key, so questions will fail. Change it in .env.")
    both = s.groq_model != s.groq_fast_model
    return _result("ok", f"The key works and {'both models are' if both else 'the model is'} available.", f"answers: {s.groq_model}", f"decisions: {s.groq_fast_model}")


def _pinecone() -> dict:
    if not get_settings().pinecone_api_key:
        return _result("off", "No PINECONE_API_KEY is set, so the assistant cannot search the company documents. Put it in .env and restart the app.")
    try:
        index = store.status()
    except store.IndexProblem as exc:
        return _result("bad", str(exc))
    except Exception as exc:
        return _failed("Pinecone", exc, "PINECONE_API_KEY")
    state = index["state"] if isinstance(index["state"], str) and re.fullmatch(r"[A-Za-z ]{1,30}", index["state"]) else "unknown"
    notes = [f"index {index['index']}", f"namespace {index['namespace']}"]
    if index["dimension"]:
        notes.append(f"{index['dimension']} numbers per vector")
    notes.append("embedding model loaded" if index["model_loaded"] else "embedding model not loaded yet (it loads in the background after a start)")
    if index["model_loaded"] and index["model_dimension"] != index["dimension"]:
        return _result(
            "bad",
            f"The index holds {index['dimension']}-number vectors but the embedding model makes {index['model_dimension']}-number ones, so searches fail. "
            "Set a new PINECONE_INDEX_NAME in .env and ingest again.",
            *notes,
        )
    if not index["ready"]:
        return _result("warn", f"The index is not ready yet (state: {state}). Searches may fail for a short while.", *notes)
    if not index["chunks"]:
        return _result("warn", f"The index is ready but the namespace '{index['namespace']}' is empty, so every question will end as \"not confirmed\". Run: python -m app.rag.ingest", *notes)
    return _result("ok", f"The index is ready and holds {_plural(index['chunks'], 'chunk')}.", *notes)


def _credits(use: dict) -> dict:
    """What Tavily's usage figures mean for the page."""
    used, limit = use["used"], use["limit"]
    notes = [f"plan: {use['plan']}"] if use["plan"] else []
    if limit is None:
        return _result("ok", f"{_plural(used, 'credit')} used this billing cycle (no limit is set).", *notes)
    if used >= limit:
        return _result("bad", f"All {limit:,} credits of the plan are used. Web searches are refused until it renews, unless pay-as-you-go is on.", *notes)
    text = f"{used:,} of {limit:,} credits used this billing cycle."
    if used / limit >= LOW_CREDITS:
        return _result("warn", f"{text} Running low.", *notes)
    return _result("ok", text, *notes)


def _tavily() -> dict:
    if not get_settings().tavily_api_key:
        return _result("off", "No TAVILY_API_KEY is set, so web search is off. When the company documents fall short, the assistant cannot look at the web.")
    kept = _usage.get("result")
    if kept is not None:
        age = _clock() - _usage["at"]
        if age < USAGE_KEEP:  # whatever Tavily last answered, so the 10 reads in 10 minutes are never used up by the portal's own pages
            return kept if age < 60 else {**kept, "notes": [*kept["notes"], f"answer from {_plural(int(age // 60), 'minute')} ago"]}
    try:
        result, answered = _credits(web_search.usage()), True
    except WebSearchError as exc:  # plain text by its own rule, and never the key
        result = _result("warn", USAGE_LIMITED) if exc.status == 429 else _result("bad", str(exc))  # a 429 here is the limit on this page, not on searches
        answered = exc.status is not None  # Tavily said something, so ask again only after USAGE_KEEP. Not answering at all is asked again next time
    except Exception as exc:
        result, answered = _failed("Tavily", exc, "TAVILY_API_KEY"), False
    if answered:
        _usage.update(at=_clock(), result=result)
    return result


def _supabase() -> dict:
    if not configured():
        return _result("off", "Accounts are not set up (SUPABASE_URL or SUPABASE_PUBLISHABLE_KEY is missing), so nobody can sign in. See supabase/README.md.")
    try:
        project = supabase_health.status()
    except SupabaseError as exc:  # plain text by its own rule, and never a key
        hint = f" {PAUSED}" if isinstance(exc.__cause__, httpx.HTTPError) else ""
        return _result("bad", f"{exc}{hint}")
    except Exception as exc:
        return _failed("Supabase", exc, "SUPABASE_PUBLISHABLE_KEY")
    notes = [f"sign-ups: {'open' if project['sign_ups_open'] else 'closed'}", f"email confirmation: {'on' if project['email_confirmation'] else 'off'}"]
    if not project["email_login"]:
        return _result("bad", "Email sign-in is switched off in the project, so nobody can sign in with a password.", *notes)
    if project["chat_tables"] == "missing":
        return _result("bad", "The project answers, but the chat tables are missing. Run supabase/schema.sql in the Supabase SQL editor.", *notes)
    if project["chat_tables"] == "open":
        return _result("bad", "The chat tables can be read by someone who is not signed in. Run supabase/schema.sql again to switch row-level security on.", *notes)
    if project["chat_tables"] == "unknown":
        return _result("warn", "The project answers and sign-in is on, but the chat tables could not be checked.", *notes)
    if project["sign_ups_open"]:
        return _result("warn", "Sign-in works and the chat tables are in place, but anyone can create an account. If only your employees should use this, switch sign-ups off in the Supabase dashboard.", *notes)
    return _result("ok", "The project answers, sign-in is on and the chat tables are in place.", *notes)


def _audit() -> dict:
    s = get_settings()
    facts = runs.log_facts()
    copy = facts["copy"]
    notes = [f"{_plural(facts['questions'], 'question')} and {_plural(facts['uploads'], 'upload')} saved here"]
    if not copy["enabled"]:
        if s.audit_sync:  # switched on in .env, but it cannot run
            return _result("warn", "Records stay in this server's file only. The copy to Supabase is on in .env but needs accounts and SUPABASE_SECRET_KEY.", *notes)
        return _result("ok", "Records stay in this server's file. The copy to Supabase is switched off (AUDIT_SYNC).", *notes)
    if copy["problem"]:
        return _result("warn", f"Records are safe in this server's file, but the copy to Supabase is paused: {copy['problem']}", *notes)
    if copy["refused"]:
        return _result("warn", f"{_plural(copy['refused'], 'record')} refused by Supabase, kept in this server's file only. See the server log.", *notes)
    if copy["waiting"]:
        return _result("ok", f"Saved here and copied to Supabase in the background. {_plural(copy['waiting'], 'record')} waiting to be copied.", *notes)
    return _result("ok", "Saved here and copied to Supabase. Nothing is waiting.", *notes)


CHECKS = (  # (id, name, short name, the check)
    ("groq", "AI models (Groq)", "Groq", _groq),
    ("pinecone", "Knowledge base (Pinecone)", "Pinecone", _pinecone),
    ("tavily", "Web search (Tavily)", "Tavily", _tavily),
    ("supabase", "Accounts and chats (Supabase)", "Supabase", _supabase),
    ("audit", "Audit log", "Audit log", _audit),
)


# ---- running them -------------------------------------------------------------------------------------------------------------


def _clean(result) -> dict:
    """The one shape every check answers in, whatever it returned."""
    if not isinstance(result, dict) or result.get("status") not in STATUSES:
        return _result("bad", "The check gave an answer this page did not expect.")
    return {"status": result["status"], "detail": str(result.get("detail", "")), "notes": [str(n) for n in result.get("notes", [])]}


def _timed(check) -> dict:
    """Run one check and say how long it took. A check that raises is a problem to show, not an error for the page."""
    began = time.perf_counter()
    try:
        result = _clean(check())
    except Exception as exc:
        log.warning("A health check failed in an unexpected way: %s at %s", type(exc).__name__, _where(exc))
        log.debug("The health check, in full:", exc_info=exc)
        result = _result("bad", f"The check itself failed ({type(exc).__name__}). See the server log.")
    result["ms"] = round((time.perf_counter() - began) * 1000)
    return result


def _run() -> dict:
    answers: dict[str, dict] = {}

    def work(service: str, check) -> None:
        answers[service] = _timed(check)

    # Daemon threads, not a thread pool: a pool's threads are waited for when the process ends, and a service that hangs (Pinecone's own
    # client retries for about 15 seconds) must never hold up stopping the server.
    threads = [threading.Thread(target=work, args=(service, check), name=f"health-{service}", daemon=True) for service, _, _, check in CHECKS]
    for thread in threads:
        thread.start()
    end = time.monotonic() + DEADLINE
    for thread in threads:
        thread.join(max(0.0, end - time.monotonic()))
    services = []
    for service, name, short, _ in CHECKS:
        result = answers.get(service) or _result("bad", f"No answer within {DEADLINE} seconds. The service is slow or down.") | {"ms": round(DEADLINE * 1000)}
        services.append({"id": service, "name": name, "short": short, **result})
    return {"checked_at": datetime.now(timezone.utc).isoformat(), "started_at": STARTED_AT.isoformat(), "services": services}


def health(fresh: bool = False) -> dict:
    """The five checks: {"checked_at", "started_at" (when this server began), "services": [{"id", "name", "short", "status", "detail", "notes", "ms"}]}.

    An answer is kept for CACHE_SECONDS. `fresh` (the Refresh button) asks for a new one, but an answer under REFRESH_EVERY seconds old
    is kept even then, so a page that asks in a loop cannot make us call the services all the time."""
    with _lock:
        age = _clock() - _cache["at"] if _cache else None
        if age is not None and age < (REFRESH_EVERY if fresh else CACHE_SECONDS):
            return _cache["value"]
        value = _run()
        _cache.update(at=_clock(), value=value)
        return value
