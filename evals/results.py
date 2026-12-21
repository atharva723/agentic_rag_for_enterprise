"""Saved runs. Each run of `python -m evals` is written to its own JSON file in `eval_dir` (data/evals/ unless the setting says otherwise), and
copied to the Supabase table `eval_runs` (supabase/eval_schema.sql) when copying is on, so the history is kept even if this folder is lost.

The Staff Portal reads the table, or these files when the table cannot be used, and never writes either. Nothing here imports the portal:
the layout below is the only thing the two share.

    {
      "version": 1,
      "kind": "retrieval" | "agent",
      "started_at": "2025-06-01T12:30:05+00:00",     (UTC)
      "note": "",                                    (the --note text)
      "config": {"embedding_model", "top_k", "max_retries", "groq_model", "groq_fast_model", "index", "namespace", "chunks", "judge_model"},
      "seconds": 12.4,
      "scores": {...},                               (the headline numbers: see metrics.py)
      "cases": [...],                                (one per question: see runner.py)
      "stopped": null | "why the run ended early",
      "not_run": ["Q05", ...]
    }

No key or secret is ever part of a run: `config` lists model and index names only. (`chunks` is only in a search run, `judge_model` only in a
run that used the AI judge.)
"""
import json
import re
from datetime import datetime
from pathlib import Path

from app.config import get_settings
from app.supabase import audit_store

FILE = re.compile(r"(?:retrieval|agent)-\d{8}T\d{6}Z(?:-\d+)?\.json")  # a saved run. Anything else in the folder (the status file, the log) is not one


def save(run: dict) -> Path:
    """Write the run to a new file and return its path. The file appears whole or not at all, so a reader never sees half a run."""
    folder = get_settings().eval_dir
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromisoformat(run["started_at"]).strftime("%Y%m%dT%H%M%SZ")
    path, number = folder / f"{run['kind']}-{stamp}.json", 1
    while path.exists():  # two runs begun in the same second
        number += 1
        path = folder / f"{run['kind']}-{stamp}-{number}.json"
    part = path.with_suffix(".tmp")
    part.write_text(json.dumps(run, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    part.replace(path)
    return path


def saved_files() -> list[Path]:
    """The saved runs in eval_dir, in name order."""
    folder = get_settings().eval_dir
    return sorted(path for path in folder.glob("*.json") if FILE.fullmatch(path.name)) if folder.is_dir() else []


def row(run_id: str, run: dict) -> dict:
    """The run as a row of eval_runs (supabase/eval_schema.sql): its headline numbers in columns, so SQL can chart them, and the whole run as
    it was saved. A NUL character is taken out, because Postgres refuses it in text and would refuse the whole run."""
    scores, judge = run.get("scores") or {}, (run.get("scores") or {}).get("judge") or {}
    found = {
        "id": run_id,
        "kind": run["kind"],
        "started_at": run["started_at"],
        "seconds": run.get("seconds"),
        "note": run.get("note") or "",
        "questions": scores.get("questions", 0),
        "k": scores.get("k"),
        "recall_at_k": scores.get("recall"),
        "precision_at_k": scores.get("precision"),
        "mrr": scores.get("mrr"),
        "passed": scores.get("passed"),
        "right_path": scores.get("right_path"),
        "right_files": scores.get("right_files"),
        "facts_present": scores.get("facts_present"),
        "kb_questions": scores.get("kb_questions"),
        "clean": scores.get("clean"),
        "tokens": sum(scores["tokens"].values()) if isinstance(scores.get("tokens"), dict) else None,
        "judged": judge.get("judged"),
        "faithfulness": judge.get("faithfulness"),
        "relevance": judge.get("relevance"),
        "correctness": judge.get("correctness"),
        "hallucinated": judge.get("hallucinated"),
        "config": run.get("config") or {},
        "scores": scores,
        "cases": run.get("cases") or [],
        "stopped": run.get("stopped"),
        "not_run": run.get("not_run") or [],
    }
    return json.loads(json.dumps(found).replace("\\u0000", ""))


def sync() -> tuple[int, str] | None:
    """Copy the saved runs that the Supabase table does not have yet, so nothing stays only on this computer.

    None when copying is off (AUDIT_SYNC is False, or there is no secret key). Otherwise (how many runs were copied, why it stopped early or
    skipped something, in plain words; empty when all went well). A table that is missing or a Supabase that cannot be reached is a reason,
    never an error: the runs are still in their files, and the next run copies them."""
    if not audit_store.enabled():
        return None
    files = {path.stem: path for path in saved_files()}
    copied, skipped = 0, 0
    try:
        have = {found["id"] for found in audit_store.select(audit_store.EVAL_TABLE, {"select": "id", "limit": 10_000})} if files else set()
        for run_id in sorted(set(files) - have):
            try:
                run = json.loads(files[run_id].read_text(encoding="utf-8"))
                if not isinstance(run, dict):
                    raise ValueError("not a run")
                audit_store.insert(audit_store.EVAL_TABLE, [row(run_id, run)])
            except (OSError, ValueError, KeyError, TypeError):  # a file that is gone, damaged, or not a run
                skipped += 1
            except audit_store.AuditStoreError as exc:
                if not exc.bad_rows:
                    raise
                skipped += 1  # Supabase refuses this one run for good, and the others can still go
            else:
                copied += 1
    except audit_store.AuditStoreError as exc:
        if exc.table_missing:
            return copied, "the Supabase table does not exist yet: run supabase/eval_schema.sql in the Supabase SQL editor"
        return copied, f"Supabase did not take it: {exc}"
    return copied, f"{skipped} saved run{'s' if skipped != 1 else ''} could not be copied (a damaged file, or one that Supabase refuses)" if skipped else ""
