"""The run in progress. While `python -m evals` works, it keeps one small file, `status.json`, in eval_dir. The file does two jobs:

1. It is the lock. Only one run goes at a time, because every run spends Groq tokens. A second run is refused while the first has had news in
   the last 10 minutes. A run that is killed leaves "running" behind, so nobody waits for it for ever: after 10 without news it is not a lock.
2. It is the progress report. The Staff Portal reads it to show "question 4 of 10" and how the last run ended. The portal never writes it
   (it only starts a run, by running this command), and nothing here imports the portal: the file is the only thing the two share.

    {"state": "running" | "done" | "failed", "kind": "retrieval" | "agent", "judge": false, "note": "", "pid": 4321,
     "started_at": "...", "updated_at": "...", "done": 4, "total": 10, "current": "Q05", "message": "", "run_id": null}

`message` is why a run failed (empty otherwise), and `run_id` is the saved run it made (the file name without .json), when one was saved.
"""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import get_settings

STALE_AFTER = timedelta(minutes=10)  # the Staff Portal uses the same number


def path() -> Path:
    return get_settings().eval_dir / "status.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read() -> dict | None:
    """The status file as it is, or None when there is none or it cannot be read."""
    try:
        found = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def working(status: dict | None, now: datetime | None = None) -> bool:
    """True when the file says a run is going and has had news lately."""
    if not status or status.get("state") != "running":
        return False
    try:
        return (now or datetime.now(timezone.utc)) - datetime.fromisoformat(status["updated_at"]) < STALE_AFTER
    except (KeyError, TypeError, ValueError):
        return False


def _write(status: dict) -> None:
    """Replace the file whole. Best effort: a note that cannot be written (the portal is reading the file at that very moment) must never stop a run."""
    part = path().with_suffix(".tmp")
    try:
        part.write_text(json.dumps(status), encoding="utf-8")
        part.replace(path())
    except OSError:
        pass


class Note:
    """The status file of the run that holds the lock."""

    def __init__(self, status: dict):
        self.status = status

    def update(self, done: int, total: int, current: str) -> None:
        self.status.update(done=done, total=total, current=current, updated_at=_now())
        _write(self.status)

    def finish(self, state: str, message: str = "", run_id: str | None = None) -> None:
        """Say how the run ended: "done" or "failed". It stays in the file, so the portal can tell, until the next run begins."""
        self.status.update(state=state, message=message[:300], run_id=run_id, current="", updated_at=_now())
        if state == "done":
            self.status["done"] = self.status["total"]
        _write(self.status)


def begin(kind: str, judge: bool, total: int, note: str = "") -> Note | None:
    """Take the lock and say that a run starts. None when another run holds it. The note of a run that ended is replaced."""
    path().parent.mkdir(parents=True, exist_ok=True)
    now = _now()
    status = {
        "state": "running", "kind": kind, "judge": judge, "note": note, "pid": os.getpid(),
        "started_at": now, "updated_at": now, "done": 0, "total": total, "current": "", "message": "", "run_id": None,
    }
    try:
        with open(path(), "x", encoding="utf-8") as file:  # "x": fails when the file is already there, so two runs cannot both take the lock
            json.dump(status, file)
    except FileExistsError:
        if working(read()):
            return None
        _write(status)
    return Note(status)
