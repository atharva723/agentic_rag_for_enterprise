"""What staff can change on the Agent Studio page without a code change: the prompts, which of the two models each step asks, and a few numbers.

Publishing makes a new numbered version and it is live at once. A version holds only what differs from the code, and the newest one wins,
so with nothing published the code and .env decide, as before. Old versions are never changed or removed, so any of them can be made live
again. They are kept in a small SQLite file on this server (STUDIO_DB).
"""
import difflib
import json
import logging
import sqlite3
import string
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

from app.agent import prompts
from app.config import get_settings

log = logging.getLogger(__name__)

PROMPTS = {  # name in app/agent/prompts.py -> what people call it
    "ROUTER": "Prompt: understand the question",
    "FOLLOW_UP": "Prompt: follow-up text",
    "GRADER": "Prompt: check the evidence",
    "KB_GRADER_RULE": "Prompt: extra rule for documents",
    "WEB_GRADER_RULE": "Prompt: extra rule for web pages",
    "REWRITER": "Prompt: rewrite the search",
    "ANSWER": "Prompt: write the answer",
    "WEB_RULE": "Prompt: extra rule for web answers",
    "FALLBACK": "Prompt: answer, not confirmed",
    "DIRECT": "Prompt: reply in chat",
}
MODELS = {  # each AI call -> (the model it asks in the code: "fast" is the small one, "answer" the big one; what people call it)
    "route_question": ("fast", "Model: understand the question"),
    "grade_documents": ("fast", "Model: check documents"),
    "grade_web": ("answer", "Model: check web pages"),
    "rewrite_query": ("fast", "Model: rewrite the search"),
    "generate_answer": ("answer", "Model: write the answer"),
    "answer_direct": ("fast", "Model: reply in chat"),
    "fallback_answer": ("answer", "Model: answer, not confirmed"),
}
NUMBERS = {  # setting in app/config.py -> (lowest, highest, what people call it)
    "top_k": (1, 10, "Results per search (top-K)"),
    "max_retries": (0, 3, "Rewrites allowed"),
    "memory_turns": (0, 10, "Earlier turns a follow-up reads"),
}
SWITCHES = {"fallback_model": "Use the other model when one is over its limit"}  # off in the code
MAX_PROMPT = 5000  # characters: prompts are sent with each question, so they are kept short
SHOWN = 20  # versions listed on the page

SCHEMA = "CREATE TABLE IF NOT EXISTS versions (version INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, changes_json TEXT NOT NULL)"
_pinned: ContextVar[dict | None] = ContextVar("studio_settings", default=None)


class Conflict(Exception):
    """Another version was published while this person was editing."""


def label(name: str) -> str:
    if name.startswith("model:"):
        return MODELS[name.removeprefix("model:")][1]
    return PROMPTS.get(name) or SWITCHES.get(name) or NUMBERS[name][2]


def blanks(text: str) -> set[str]:
    """The {blanks} in a prompt. Raises ValueError for a stray brace, or for anything more than a plain name inside one."""
    found = set()
    for _, name, spec, conversion in string.Formatter().parse(text):
        if name is None:
            continue
        if not name.isidentifier() or spec or conversion:
            raise ValueError("not a plain blank")
        found.add(name)
    return found


def _check_prompt(name: str, value) -> str:
    original, title = getattr(prompts, name), PROMPTS[name]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{title}: the text cannot be empty")
    # the code joins some prompts to others by their first space or last line end, so those stay as the code has them
    text = original[: len(original) - len(original.lstrip())] + value.replace("\r\n", "\n").strip() + original[len(original.rstrip()) :]
    if len(text) > MAX_PROMPT:
        raise ValueError(f"{title}: longer than {MAX_PROMPT:,} characters")
    wanted = blanks(original)
    try:
        found = blanks(text)
    except ValueError:
        raise ValueError(f"{title}: it has a {{ or }} that is not one of its blanks") from None
    if wanted - found:
        raise ValueError(f"{title}: it lost the blank {{{min(wanted - found)}}}")
    if found - wanted:
        raise ValueError(f"{title}: the app cannot fill the blank {{{min(found - wanted)}}}")
    for line in prompts.LOCKED:
        if line in original and line not in text:
            raise ValueError(f'{title}: it lost the safety line "{line}"')
    return text


def check(name: str, value):
    """The value as it will be used, or ValueError saying in plain words why it cannot be."""
    if name in PROMPTS:
        return _check_prompt(name, value)
    if name.startswith("model:") and name.removeprefix("model:") in MODELS:
        if value not in ("fast", "answer"):
            raise ValueError(f"{label(name)} must be one of the two models")
        return value
    if name in NUMBERS:
        low, high, title = NUMBERS[name]
        if type(value) is not int or not low <= value <= high:  # type(), because True is an int too
            raise ValueError(f"{title} must be a whole number from {low} to {high}")
        return value
    if name in SWITCHES:
        if type(value) is not bool:
            raise ValueError(f"{SWITCHES[name]} must be on or off")
        return value
    raise ValueError(f"{name} is not a setting")


def defaults() -> dict:
    """Every setting as the code and .env have it."""
    s = get_settings()
    return {
        **{name: getattr(prompts, name) for name in PROMPTS},
        **{f"model:{step}": role for step, (role, _) in MODELS.items()},
        **{name: getattr(s, name) for name in NUMBERS},
        **{name: False for name in SWITCHES},
    }


def _laid_over(changes: dict, version: int) -> dict:
    """defaults() with one version's changes over them. A change that can no longer be used (the code's prompt gained a blank or a safety
    line since it was published) is left out, so the code's own is used."""
    values = defaults()
    for name, value in changes.items():
        try:
            values[name] = check(name, value)
        except ValueError as exc:
            log.warning("Agent Studio: version %s is partly ignored. %s", version, exc)
    return values


def _connect() -> sqlite3.Connection:
    path = get_settings().studio_db
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute(SCHEMA)
    return con


def _saved(limit: int) -> list[tuple[int, str, dict]]:
    """The newest versions as (number, when, changes). Reading never creates the file, and a file that cannot be read means no versions."""
    if not get_settings().studio_db.exists():
        return []
    try:
        with closing(_connect()) as con:
            rows = con.execute("SELECT version, created_at, changes_json FROM versions ORDER BY version DESC LIMIT ?", (limit,)).fetchall()
        return [(number, at, dict(json.loads(text))) for number, at, text in rows]
    except (sqlite3.Error, ValueError, TypeError) as exc:
        log.warning("Agent Studio: the versions could not be read (%s), so the code's own settings are used.", type(exc).__name__)
        return []


def current() -> dict:
    """The live settings. "version" is 0 while nothing is published."""
    for number, _, changes in _saved(1):
        return {"version": number, **_laid_over(changes, number)}
    return {"version": 0, **defaults()}


def live() -> dict:
    """The settings in use here: the pinned ones inside pinned(), else the published ones."""
    return _pinned.get() or current()


@contextmanager
def pinned(**over):
    """Everything inside uses the same settings from start to end, even if someone publishes meanwhile. One question runs inside this.

    over = settings to change for the inside only. A pinned() within another keeps the outer one's, which is how an evaluation tries a draft."""
    token = _pinned.set({**live(), **over})
    try:
        yield _pinned.get()
    finally:
        _pinned.reset(token)


def value(name: str):
    return live()[name]


def fast(step: str) -> bool:
    """Whether this AI call asks the small model."""
    return value(f"model:{step}") == "fast"


def _check_base(base: int, number: int) -> None:
    if base != number:
        raise Conflict(f"Version {number} was published while you were editing. Press Refresh, check your changes, then try again.")


NOTHING_NEW = "Nothing is different from the live settings."


def _save(base: int, make) -> int:
    """Save make(live settings) as the next version and return its number."""
    with closing(_connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")  # one publish at a time, so two people cannot both build on the same version
        now = current()
        _check_base(base, now["version"])
        number = now.pop("version")
        new, code = make(now), defaults()
        if new == now:
            raise ValueError(NOTHING_NEW)
        changes = {name: value for name, value in new.items() if value != code[name]}
        saved = con.execute("INSERT INTO versions (created_at, changes_json) VALUES (?, ?)", (datetime.now(timezone.utc).isoformat(), json.dumps(changes)))
    log.info("Agent Studio: version %s published", saved.lastrowid)
    return saved.lastrowid


def publish(base: int, changes: dict) -> int:
    """Make the live settings with `changes` ({setting: value}) the new version. base = the version the person was looking at.
    Raises Conflict if another has been published since, and ValueError (plain words) if a value cannot be used."""
    checked = {name: check(name, value) for name, value in changes.items()}
    return _save(base, lambda now: {**now, **checked})


def draft(base: int, changes: dict) -> dict:
    """The changes, checked as publish() checks them but not saved, for the evaluation to try. Raises as publish() does."""
    checked = {name: check(name, value) for name, value in changes.items()}
    now = current()
    _check_base(base, now["version"])
    if all(now[name] == value for name, value in checked.items()):
        raise ValueError(NOTHING_NEW)
    return checked


def restore(base: int, version: int) -> int:
    """Publish an earlier version's settings as a new version (0 = the code's own). Raises LookupError when there is no such version."""
    old = defaults()
    if version:
        with closing(_connect()) as con:
            row = con.execute("SELECT changes_json FROM versions WHERE version = ?", (version,)).fetchone()
        if row is None:
            raise LookupError(version)
        old = _laid_over(json.loads(row[0]), version)
    return _save(base, lambda now: old)


def _lines(value) -> list[str]:
    if isinstance(value, bool):
        return ["on" if value else "off"]
    return str({"fast": "small model", "answer": "big model"}.get(value, value)).strip().splitlines()


def history() -> list[dict]:
    """The newest versions, each with what it changed from the one before: [{"version", "created_at", "changes": [{"label", "diff"}]}]."""
    saved = _saved(SHOWN + 1)
    values = [_laid_over(changes, number) for number, _, changes in saved]
    if len(saved) <= SHOWN:
        values.append(defaults())  # what the oldest one changed
    out = []
    for i, (number, at, _) in enumerate(saved[:SHOWN]):
        before, after = values[i + 1], values[i]
        changes = [
            {"label": label(name), "diff": list(difflib.unified_diff(_lines(before[name]), _lines(after[name]), lineterm="", n=1))[2:]}
            for name in after
            if after[name] != before[name]
        ]
        out.append({"version": number, "created_at": at, "changes": changes})
    return out
