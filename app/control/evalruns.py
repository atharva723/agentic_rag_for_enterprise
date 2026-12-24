"""What the staff Evaluation page shows: the runs of the evaluation tool (evals/), and the button that starts one.

Where the runs come from. The tool saves every run as a file in data/evals/ and copies it to the Supabase table eval_runs (supabase/eval_schema.sql).
When copying is on and the table works, the page lists the table's runs, plus any run that is only on this computer (a copy that failed), each one
marked. When the table cannot be used, it lists the files and says why. Everything here only reads, except start() and sync().

How a run starts. The button calls start(), which runs `python -m evals` as a process of its own. An evaluation takes minutes, spends the free Groq
tokens and loads its own copy of the search model, so it must not live inside the web server. Nothing in app/ imports the evaluation tool: the layout
of a run (evals/results.py) and of the status file (evals/status.py) is all the two share, and a test keeps it that way.
"""
import json
import logging
import os
import re
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone

from app.config import ROOT, get_settings
from app.supabase import audit_store

log = logging.getLogger(__name__)

LIST_LIMIT = 60  # runs the page lists
LOCAL_LIMIT = 300  # saved files read at most, newest first
SYNC_TIMEOUT = 90  # seconds the "Sync now" button may take
ID = r"(?:retrieval|agent)-\d{8}T\d{6}Z(?:-\d+)?"  # a run's id: its file name without .json (evals/results.py)
KINDS = ("retrieval", "agent")
SUMMARY = "id,kind,started_at,seconds,note,config,scores,stopped,not_run"  # the table's columns without the questions, which are the heavy part
LEVELS = {"search": [], "agent": ["--agent"], "judge": ["--agent", "--judge"], "followups": ["--agent", "--followups"]}  # what a button can start, as options of `python -m evals`
NOTE = "started from the Staff Portal"
DRAFT_NOTE = "draft test from Agent Studio"
DRAFT_FILE = "draft.json"  # the unpublished Agent Studio changes a test is trying
STALE_AFTER = timedelta(minutes=10)  # a "running" note with no news for this long is not a run (the same number as evals/status.py)
SHOWN_FOR = timedelta(hours=1)  # how long the page keeps saying how the last run ended
STATUS_FILE, LOG_FILE = "status.json", "last-run.log"


class EvalError(Exception):
    """The button could not start a run. `status_code` and `detail` become the reply."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code, self.detail = status_code, detail


# ---- the runs ---------------------------------------------------------------------------------------------------------------------


def _valid(run) -> bool:
    return isinstance(run, dict) and run.get("kind") in KINDS and isinstance(run.get("started_at"), str)


def _part(value, kind, empty):
    return value if isinstance(value, kind) else empty


def _when(run: dict) -> datetime:
    try:
        return datetime.fromisoformat(run["started_at"])
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)  # a time nobody can read sorts as the oldest


def _summary(run_id: str, run: dict, synced: bool | None) -> dict:
    """A run without its questions: what the list and the charts need. synced says whether it is in the Supabase table (None: the table is not in use)."""
    seconds = run.get("seconds")
    return {
        "id": run_id,
        "kind": run["kind"],
        "started_at": run["started_at"],
        "seconds": seconds if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) else None,
        "note": _part(run.get("note"), str, ""),
        "config": _part(run.get("config"), dict, {}),
        "scores": _part(run.get("scores"), dict, {}),
        "stopped": _part(run.get("stopped"), str, None),
        "not_run": len(run["not_run"]) if isinstance(run.get("not_run"), list) else 0,
        "synced": synced,
    }


def _full(run_id: str, run: dict) -> dict:
    """A run with all its questions, in the layout of evals/results.py. (A table row also has the headline numbers as columns: the page does not use them.)"""
    summary = {key: value for key, value in _summary(run_id, run, None).items() if key != "synced"}
    return {**summary, "not_run": _part(run.get("not_run"), list, []), "cases": [case for case in _part(run.get("cases"), list, []) if isinstance(case, dict)]}


def _saved() -> list[tuple[str, dict]]:
    """(id, run) for the saved run files that can be read, newest first. A file that is damaged, or is not a run, is skipped."""
    folder = get_settings().eval_dir
    if not folder.is_dir():
        return []
    paths = sorted((p for p in folder.glob("*.json") if re.fullmatch(ID, p.stem)), key=lambda p: p.stem.partition("-")[2], reverse=True)[:LOCAL_LIMIT]
    found = []
    for path in paths:
        try:
            run = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if _valid(run):
            found.append((path.stem, run))
    return sorted(found, key=lambda pair: _when(pair[1]), reverse=True)


def _table() -> list[tuple[str, dict]]:
    rows = audit_store.select(audit_store.EVAL_TABLE, {"select": SUMMARY, "order": "started_at.desc", "limit": LIST_LIMIT})
    return [(row["id"], row) for row in rows if _valid(row) and isinstance(row.get("id"), str) and re.fullmatch(ID, row["id"])]


def _unreadable(exc: audit_store.AuditStoreError) -> str:
    if exc.table_missing:
        return (
            "The history table (eval_runs) does not exist in Supabase yet, so these are the runs saved on this computer. "
            "Run supabase/eval_schema.sql once in the Supabase SQL editor to keep the history there too."
        )
    return f"Supabase could not be read ({exc}), so these are the runs saved on this computer."


def runs() -> dict:
    """The page's list: {"source": "supabase" | "local", "notice", "unsynced", "items", "status"}, newest first. It never raises.

    source is "supabase" when the table could be read. Its list is the table's runs plus the ones that are only on this computer (their `synced`
    is False, and `unsynced` counts them), so a run whose copy failed is still seen. It is "local" when the table is off or cannot be read, and the
    notice says why."""
    saved, table, notice = _saved(), None, None
    if audit_store.enabled():
        try:
            table = _table()
        except audit_store.AuditStoreError as exc:
            notice = _unreadable(exc)
    if table is None:
        return {"source": "local", "notice": notice, "unsynced": 0, "items": [_summary(i, r, None) for i, r in saved[:LIST_LIMIT]], "status": status()}
    have = {run_id for run_id, _ in table}
    oldest = min(_when(run) for _, run in table) if len(table) >= LIST_LIMIT else None  # a full page: older runs are further back in the table, not missing from it
    only_here = [(i, r) for i, r in saved if i not in have and (oldest is None or _when(r) > oldest)]
    both = sorted([(i, r, True) for i, r in table] + [(i, r, False) for i, r in only_here], key=lambda entry: _when(entry[1]), reverse=True)
    if only_here:
        notice = f"{len(only_here)} saved run{'s are' if len(only_here) != 1 else ' is'} only on this computer, not in the history in Supabase yet."
    return {"source": "supabase", "notice": notice, "unsynced": len(only_here), "items": [_summary(i, r, synced) for i, r, synced in both[:LIST_LIMIT]], "status": status()}


def tokens_since(moment: datetime) -> dict[str, int]:
    """{model: tokens} that the saved evaluation runs started since `moment` used."""
    spent: dict[str, int] = {}
    for _, run in _saved():
        scores = run.get("scores")
        used = scores.get("tokens") if isinstance(scores, dict) else None
        if not isinstance(used, dict) or _when(run).tzinfo is None or _when(run) < moment:
            continue
        for model, tokens in used.items():
            if isinstance(tokens, int) and not isinstance(tokens, bool) and tokens > 0:
                spent[str(model)] = spent.get(str(model), 0) + tokens
    return spent


def run(run_id: str) -> dict | None:
    """One run in full, or None when there is no such run. The file on this computer is read first (no network), then the Supabase table."""
    if not re.fullmatch(ID, run_id):  # the id becomes a file name and a filter: only a real id gets that far
        return None
    try:
        found = json.loads((get_settings().eval_dir / f"{run_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        found = None
    if not _valid(found) and audit_store.enabled():
        try:
            rows = audit_store.select(audit_store.EVAL_TABLE, {"id": f"eq.{run_id}", "select": "*", "limit": 1})
        except audit_store.AuditStoreError:
            rows = []
        found = rows[0] if rows else None
    return _full(run_id, found) if _valid(found) else None


# ---- the run in progress ----------------------------------------------------------------------------------------------------------

_child: subprocess.Popen | None = None  # the process of the run this server started, to tell a crash from a slow start
_launched: dict = {}  # what that run was: {"kind", "judge", "at"}
_starting = threading.Lock()  # two clicks at once must not start two runs


def _noted() -> dict | None:
    """The status file of the evaluation tool (evals/status.py), or None when there is none or it cannot be read."""
    try:
        found = json.loads((get_settings().eval_dir / STATUS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def _age(note: dict) -> timedelta | None:
    try:
        return datetime.now(timezone.utc) - datetime.fromisoformat(note["updated_at"])
    except (KeyError, TypeError, ValueError):
        return None


def _tail() -> str:
    """The last lines the tool printed, for a run that died before it could say why. Only staff see it."""
    try:
        with open(get_settings().eval_dir / LOG_FILE, "rb") as file:
            file.seek(0, os.SEEK_END)
            file.seek(max(0, file.tell() - 2000))
            text = file.read().decode("utf-8", "replace")
    except OSError:
        return ""
    return " | ".join(line.strip() for line in text.splitlines() if line.strip())[-300:]


def _count(note: dict, key: str) -> int:
    value = note.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _shape(state: str, note: dict | None = None, **over) -> dict:
    """The status the page gets: always the same fields, whatever the file said."""
    note = note or {}
    return {
        "state": state,
        "kind": note["kind"] if note.get("kind") in KINDS else None,
        "judge": note.get("judge") is True,
        "note": _part(note.get("note"), str, ""),
        "started_at": _part(note.get("started_at"), str, None),
        "done": _count(note, "done"),
        "total": _count(note, "total"),
        "current": _part(note.get("current"), str, ""),
        "message": _part(note.get("message"), str, ""),
        "run_id": note["run_id"] if isinstance(note.get("run_id"), str) and re.fullmatch(ID, note["run_id"]) else None,
        **over,
    }


def _failed(note: dict, why: str) -> dict:
    return _shape("failed", note, message=f"{why} {_tail()}".strip()[:300])


def status() -> dict:
    """Is an evaluation running (and how far), or how did the last one end? {"state": "idle" | "running" | "done" | "failed", "kind", "judge", "note",
    "started_at", "done", "total", "current", "message", "run_id"}. A run started by a terminal shows here too, because it keeps the same status file."""
    note = _noted()
    state = note.get("state") if note else None
    age = _age(note) if note else None
    exited = _child is not None and _child.poll() is not None
    ours = bool(note) and _child is not None and note.get("pid") == _child.pid
    if state == "running":
        if ours and exited:  # the process this server started is gone and never said it had finished
            return _failed(note, "The evaluation stopped without finishing.")
        if (age is not None and age < STALE_AFTER) or (ours and not exited):
            return _shape("running", note)
        if age is not None and age < SHOWN_FOR:
            return _failed(note, "The last evaluation stopped without finishing: there was no news for 10 minutes.")
        return _shape("idle")
    if state in ("done", "failed"):
        return _shape(state, note) if age is not None and age < SHOWN_FOR else _shape("idle")
    if _child is not None and _launched:  # started here, and the tool has not written its first note yet
        if not exited:
            return _shape("running", _launched, message="Starting…")
        if datetime.now(timezone.utc) - _launched["at"] < SHOWN_FOR:
            return _failed(_launched, "The evaluation stopped before it began.")
    return _shape("idle")


def _installed() -> None:
    if not (ROOT / "evals" / "__main__.py").is_file():
        raise EvalError(503, "The evaluation tool (the evals/ folder) is not installed with this server.")


def _environment() -> dict:
    return {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}


def sync() -> dict:
    """Copy the runs saved on this computer to the Supabase table, as `python -m evals --sync` does: {"ok", "message"}. Raises EvalError."""
    _installed()
    try:
        done = subprocess.run(
            [sys.executable, "-m", "evals", "--sync"],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=SYNC_TIMEOUT,
            env=_environment(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise EvalError(504, "Copying took too long and was stopped. Try again in a moment.") from exc
    except OSError as exc:
        raise EvalError(500, f"The copy could not be started ({type(exc).__name__}).") from exc
    said = " ".join(line.strip() for line in done.stdout.decode("utf-8", "replace").splitlines() if line.strip())
    if done.returncode and not said:
        log.warning("python -m evals --sync failed: %s", done.stderr.decode("utf-8", "replace")[-500:])
    return {"ok": done.returncode == 0, "message": said[-300:] or ("Copied." if done.returncode == 0 else "Copying failed. See the server log.")}


def start(level: str, draft: dict | None = None) -> dict:
    """Start the evaluation tool as its own process and return the status. Raises EvalError: 503 when the tool is not installed with this server,
    409 when a run is going already (every run spends tokens, so only one goes at a time), 500 when the process could not be started.
    draft = unpublished Agent Studio changes the run tries (app/studio.py), so nothing is published."""
    global _child, _launched
    _installed()
    with _starting:
        if status()["state"] == "running":
            raise EvalError(409, "An evaluation is already running. Wait for it to finish.")
        folder = get_settings().eval_dir
        note = NOTE if draft is None else DRAFT_NOTE
        command = [sys.executable, "-m", "evals", *LEVELS[level], "--note", note]
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if draft is not None:
                path = (folder / DRAFT_FILE).resolve()
                path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
                command += ["--draft", str(path)]
            (folder / STATUS_FILE).unlink(missing_ok=True)  # how the last run ended: this one is about to begin
            with open(folder / LOG_FILE, "wb") as log:
                _child = subprocess.Popen(
                    command,
                    cwd=ROOT,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env=_environment(),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),  # no console window on Windows
                )
        except OSError as exc:
            _child = None
            raise EvalError(500, f"The evaluation could not be started ({type(exc).__name__}).") from exc
        _launched = {"kind": "retrieval" if level == "search" else "agent", "judge": level == "judge", "note": note, "at": datetime.now(timezone.utc)}
        return status()


# ---- testing an Agent Studio draft --------------------------------------------------------------------------------------------


def _tested(run: dict) -> list:
    """What a draft test tried, as the settings' names. Empty for a run of the published settings."""
    return _part(_part(run.get("config"), dict, {}).get("draft"), list, [])


def _results(run: dict) -> dict[str, bool]:
    """{question id: did it do what it should}, by the rule of the Evaluation page's "questions to look at"."""
    found = {}
    for case in _part(run.get("cases"), list, []):
        if isinstance(case, dict) and isinstance(case.get("id"), str):
            judge = _part(case.get("judge"), dict, {})
            found[case["id"]] = case.get("recall") == 1 if run["kind"] == "retrieval" else bool(case.get("ok")) and not judge.get("hallucinated")
    return found


def draft_test() -> dict | None:
    """The newest test of a draft saved on this computer, beside the newest run of published settings of the same kind that asked the same
    questions: which got worse and which got better. None when no draft has been tested."""
    saved = _saved()
    newest = next(((run_id, run) for run_id, run in saved if _tested(run)), None)
    if newest is None:
        return None
    run_id, run = newest
    now = _results(run)
    before = next((r for _, r in saved if not _tested(r) and r["kind"] == run["kind"] and now.keys() & _results(r).keys()), None)
    published = None
    if before is not None:
        then = _results(before)
        both = sorted(now.keys() & then.keys())
        published = {
            "started_at": before["started_at"],
            "version": _part(before.get("config"), dict, {}).get("settings_version", 0),
            "scores": _part(before.get("scores"), dict, {}),
            "compared": len(both),
            "passed": sum(then[i] for i in both),
            "worse": [i for i in both if then[i] and not now[i]],
            "better": [i for i in both if now[i] and not then[i]],
        }
    return {
        "id": run_id,
        "kind": run["kind"],
        "started_at": run["started_at"],
        "tested": _tested(run),
        "stopped": _part(run.get("stopped"), str, None),
        "scores": _part(run.get("scores"), dict, {}),
        "questions": len(now),
        "passed": sum(now.values()),
        "failed": [i for i, fine in now.items() if not fine],
        "published": published,
    }
