"""What went wrong, and why: the "problem" view of the staff Sessions page.

There are two kinds, the same two the Overview counts:

- a failed response: the run ended with no answer. Its status is busy (the AI service said no, usually a rate limit) or error (something broke);
- a failed retrieval: the run was answered, but no good evidence was found, so the answer says it is "not confirmed" (the fallback path).

Each failure opens its full path in the session view. This module adds what a list cannot show at a glance: how many there are of each kind,
the most common reasons, the step an error stopped at, and what a not-confirmed search had tried. Everything here only reads the audit log.
"""
import re
from collections import Counter
from datetime import date, datetime

from app.control import runs

REASONS = 8  # how many reasons the summary lists
KINDS = {  # what each filter keeps. "attention" keeps every kind, but only what no staff member has marked as reviewed
    "responses": ("busy", "error"),
    "retrievals": ("unconfirmed",),
    "busy": ("busy",),
    "error": ("error",),
    "attention": ("busy", "error", "unconfirmed"),
}


def _kind(status) -> str:
    """busy, error or unconfirmed. Only a row that is a failure is asked: an answered one is there because its path was fallback."""
    if status in (None, "", "ok"):
        return "unconfirmed"
    return "busy" if status == "busy" else "error"  # a status this code does not know is an error, as in the Overview


def _reason(kind: str, error) -> str:
    """Why it failed, as a short key: busy, unconfirmed, the kind of error ("ValueError"), or unknown when no kind was recorded. An error is
    stored as "Kind: what it said", so the part before the colon groups the same problem together."""
    if kind != "error":
        return kind
    name = str(error or "").partition(":")[0].strip()
    return name if re.fullmatch(r"[A-Za-z_]\w{0,59}", name) else "unknown"


def _item(row, kind: str, error) -> dict:
    """One failure as the page lists it: the fields of an execution in a list, and what this kind of failure adds. A step the agent never
    reached, or a record from before details were kept, gives None: "not recorded", never a guess."""
    detail = runs.read_json(row["detail_json"], dict) or {}
    steps = [step for step in detail["steps"] if isinstance(step, dict)] if isinstance(detail.get("steps"), list) else []
    decision = detail["decision"] if isinstance(detail.get("decision"), dict) else {}
    stopped = next((step.get("step") for step in steps if step.get("failed")), None)
    retries = decision.get("retries")
    searched = any(step.get("step") == "search_web" for step in steps) if steps else None
    return {
        **runs.list_item(row),
        "kind": kind,
        "error": error,
        "step": stopped if kind != "unconfirmed" and isinstance(stopped, str) else None,  # where a run that gave no answer stopped
        "web_searched": searched if kind == "unconfirmed" else None,
        "rewrites": retries if kind == "unconfirmed" and isinstance(retries, int) and not isinstance(retries, bool) else None,
    }


def failures(
    days: int = 30,
    tz_minutes: int = 0,
    kind: str | None = None,
    user: str = "",
    limit: int = 25,
    before: int | None = None,
    now: datetime | None = None,
    *,
    user_ids=(),
    text: str = "",
    start: date | None = None,
    end: date | None = None,
    min_tokens: int = 0,
) -> dict:
    """One page of failures, newest first: `{"items", "total", "next", "counts", "reasons", "truncated"}`.

    `kind` is a key of KINDS: the failed responses ("responses"), the failed retrievals ("retrievals"), one of busy or error, or what is still
    waiting for a review ("attention"). The other filters are those of runs.match(). `before` is the `next` of the page before this one.
    `counts` is how many there are of each kind (busy, error, unconfirmed) that match, whatever `kind` says (with "attention", only the ones
    not reviewed), and `total` and `reasons` (the most common reasons, as {kind, reason, count}) are for the kind asked for. Only the newest
    MAX_SCAN failures of a period are read, and `truncated` says when there were more."""
    where, args = runs.match(
        days, tz_minutes, now, user=user, user_ids=user_ids, text=text, outcome="attention" if kind == "attention" else "problem",
        start=start, end=end, min_tokens=min_tokens,
    )  # fmt: skip
    rows = runs.read(f"SELECT id, status, error FROM query_audit WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?", [*args, runs.MAX_SCAN + 1])
    found = [(row, _kind(row["status"])) for row in rows[: runs.MAX_SCAN]]
    chosen = [(row, k) for row, k in found if not kind or k in KINDS[kind]]
    reasons = Counter((k, _reason(k, row["error"])) for row, k in chosen)
    page = [(row, k) for row, k in chosen if before is None or row["id"] < before][: limit + 1]
    ids = [row["id"] for row, _ in page[:limit]]
    full = {r["id"]: r for r in runs.read(f"SELECT {runs.LIST_COLUMNS}, detail_json FROM query_audit WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else {}
    items = [_item(full[row["id"]], k, row["error"]) for row, k in page[:limit] if row["id"] in full]  # a row the clean-up deleted in between is skipped
    return {
        "items": items,
        "total": len(chosen),
        "next": page[limit - 1][0]["id"] if len(page) > limit else None,
        "counts": {name: sum(1 for _, k in found if k == name) for name in ("busy", "error", "unconfirmed")},
        "reasons": [{"kind": k, "reason": reason, "count": n} for (k, reason), n in sorted(reasons.items(), key=lambda entry: (-entry[1], entry[0]))[:REASONS]],
        "truncated": len(rows) > runs.MAX_SCAN,
    }
