"""How evaluation runs are kept: the status file that holds the lock and reports progress (evals/status.py), the copy of every saved run to the
Supabase table eval_runs (evals/results.py, app/supabase/audit_store.py), and the --sync command. A fake Supabase holds the table."""
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.config import get_settings
from app.supabase import audit_store
from eval_helpers import ROOT, SECRET, install_ask, question, reply
from evals import results, runner, status
from evals.__main__ import main

pytestmark = pytest.mark.usefixtures("results_folder", "no_waiting")


def a_run(kind="retrieval", started="2026-06-01T12:30:05+00:00", **more):
    """A run as the evaluation tool saves it."""
    scores = (
        {"questions": 2, "k": 4, "recall": 0.9, "precision": 0.6, "mrr": 0.95}
        if kind == "retrieval"
        else {
            "questions": 10, "passed": 8, "right_path": 9, "clean": 10, "kb_questions": 6, "right_files": 6, "facts_present": 5,
            "tokens": {"big": 12000, "small": 8000},
            "judge": {"judged": 8, "faithfulness": 4.5, "relevance": 4.8, "correctness": 4.1, "hallucinated": 1},
        }
    )
    return {
        "version": 1, "kind": kind, "started_at": started, "note": "a note", "config": {"embedding_model": "m", "top_k": 4}, "seconds": 3.2,
        "scores": scores, "cases": [{"id": "Q1", "answer": "text"}], "stopped": None, "not_run": [], **more,
    }


def hello():
    return reply(source="direct", answer="Hi!", cited=[])


# ---- the lock and the progress report ---------------------------------------------------------------------------------------------


def test_a_run_takes_the_lock_and_tells_how_far_it_is_and_how_it_ended():
    note = status.begin("agent", True, 10, "a note")
    begun = status.read()
    assert (begun["state"], begun["kind"], begun["judge"], begun["total"], begun["done"], begun["note"]) == ("running", "agent", True, 10, 0, "a note")
    assert begun["pid"] > 0 and datetime.fromisoformat(begun["started_at"]).utcoffset() == timedelta(0)
    note.update(4, 10, "Q05")
    assert (status.read()["done"], status.read()["current"]) == (4, "Q05")
    note.finish("done", "", "agent-20260601T123005Z")
    ended = status.read()
    assert (ended["state"], ended["run_id"], ended["current"], ended["message"], ended["done"]) == ("done", "agent-20260601T123005Z", "", "", 10)


def test_a_second_run_is_refused_while_the_first_is_going_and_let_in_once_it_has_ended():
    first = status.begin("agent", False, 10)
    assert status.begin("retrieval", False, 5) is None
    assert status.read()["kind"] == "agent"  # the second did not touch the file
    first.finish("done")
    assert status.begin("retrieval", False, 5) is not None


def test_a_lock_with_no_news_for_ten_minutes_is_not_a_lock():
    status.begin("agent", False, 10)
    stale = {**status.read(), "updated_at": (datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat()}
    status.path().write_text(json.dumps(stale), encoding="utf-8")
    assert status.begin("retrieval", False, 5) is not None  # a killed run must not hold everybody up for ever
    assert status.read()["kind"] == "retrieval" and status.working(status.read())  # and the old note is replaced by the new run's


def test_every_update_counts_as_news_so_a_long_run_keeps_its_lock(monkeypatch):
    note = status.begin("agent", True, 10)
    monkeypatch.setattr(status, "_now", lambda: "2099-01-01T00:00:00+00:00")
    note.update(1, 10, "Q1")
    assert status.read()["updated_at"] == "2099-01-01T00:00:00+00:00"  # without it a run of more than ten minutes would lose its lock while it still works


def test_a_long_reason_is_cut_so_the_file_stays_small():
    note = status.begin("agent", False, 1)
    note.finish("failed", "x" * 500)
    assert len(status.read()["message"]) == 300


def test_working_means_running_with_news_in_the_last_ten_minutes():
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)

    def at(minutes, state="running"):
        return {"state": state, "updated_at": (now - timedelta(minutes=minutes)).isoformat()}

    assert status.working(at(9), now) and not status.working(at(10), now)
    assert not status.working(at(0, "done"), now) and not status.working(at(0, "failed"), now)
    assert not status.working(None, now) and not status.working({"state": "running"}, now) and not status.working({"state": "running", "updated_at": "not a time"}, now)


@pytest.mark.parametrize("content", ["", "not json", "[1, 2]", "null"])
def test_a_damaged_status_file_is_no_lock(content):
    status.path().parent.mkdir(parents=True, exist_ok=True)
    status.path().write_text(content, encoding="utf-8")
    assert status.read() is None and status.begin("agent", False, 1) is not None


def test_a_note_that_cannot_be_written_never_stops_a_run(monkeypatch):
    note = status.begin("agent", False, 10)

    def in_use(self, target):
        raise PermissionError("the portal is reading the file")

    monkeypatch.setattr(Path, "replace", in_use)
    note.update(1, 10, "Q1")
    note.finish("done")  # neither raises
    assert status.read()["done"] == 0  # the file is as it was


def test_a_run_reports_how_far_it_is_and_how_it_ended(monkeypatch):
    seen = []

    def ask(text, history=None):
        now = status.read()
        seen.append((now["state"], now["done"], now["total"], now["current"]))
        return hello()

    monkeypatch.setattr("app.agent.graph.ask", ask)
    assert main(["--agent", "Q27", "Q28", "Q29"]) == 0
    assert seen == [("running", 0, 3, "Q27"), ("running", 1, 3, "Q28"), ("running", 2, 3, "Q29")]
    (saved,) = results.saved_files()
    ended = status.read()
    assert (ended["state"], ended["done"], ended["total"], ended["message"], ended["run_id"]) == ("done", 3, 3, "", saved.stem)


def test_a_search_run_reports_its_progress_too(perfect_kb):
    assert main(["Q01", "Q02"]) == 0
    ended = status.read()
    assert (ended["state"], ended["kind"], ended["done"], ended["total"]) == ("done", "retrieval", 2, 2)


def test_a_search_run_reports_its_progress_while_it_goes(perfect_kb, monkeypatch):
    seen, real = [], runner.store.search

    def spy(*args, **kwargs):
        now = status.read()
        seen.append((now["done"], now["total"], now["current"]))
        return real(*args, **kwargs)

    monkeypatch.setattr(runner.store, "search", spy)
    assert main(["Q01", "Q02"]) == 0
    assert seen == [(0, 2, "Q01"), (1, 2, "Q02")]


def test_the_status_says_whether_the_judge_is_on_and_keeps_the_note(monkeypatch):
    seen = []

    def ask(text, history=None):
        now = status.read()
        seen.append((now["judge"], now["note"]))
        return hello()

    monkeypatch.setattr("app.agent.graph.ask", ask)
    assert main(["--agent", "--judge", "--note", "chunk size 800", "Q27"]) == 0
    assert seen == [(True, "chunk size 800")]  # this is what the portal shows while a run goes


def test_a_run_that_stopped_early_is_reported_as_failed_with_its_reason(monkeypatch):
    install_ask(monkeypatch, hello(), RuntimeError("boom"))
    assert main(["--agent", "Q27", "Q28"]) == 1
    ended = status.read()
    assert (ended["state"], ended["message"], ended["done"]) == ("failed", "Q28 failed: RuntimeError: boom", 1)
    assert ended["run_id"] is not None  # the first answer was saved, so there is a run to look at


def test_a_run_that_made_no_run_says_so(monkeypatch):
    install_ask(monkeypatch, RuntimeError("GROQ_API_KEY is missing"))
    assert main(["--agent", "Q27"]) == 1
    ended = status.read()
    assert (ended["state"], ended["run_id"]) == ("failed", None) and "GROQ_API_KEY is missing" in ended["message"]


def test_ctrl_c_says_how_it_ended_and_lets_go_of_the_lock(monkeypatch):
    def interrupted(text, history=None):
        raise KeyboardInterrupt()

    monkeypatch.setattr("app.agent.graph.ask", interrupted)
    with pytest.raises(KeyboardInterrupt):
        main(["--agent", "Q27"])
    ended = status.read()
    assert (ended["state"], ended["message"]) == ("failed", "KeyboardInterrupt")
    assert status.begin("retrieval", False, 1) is not None


def test_a_crash_says_how_it_ended_and_lets_go_of_the_lock(monkeypatch):
    def crash(*args, **kwargs):
        raise ValueError("bad")

    monkeypatch.setattr(runner, "retrieval", crash)
    with pytest.raises(ValueError):
        main([])
    ended = status.read()
    assert (ended["state"], ended["message"]) == ("failed", "ValueError: bad")
    assert status.begin("agent", False, 1) is not None


def test_a_second_run_is_refused_while_one_is_going(monkeypatch, capsys):
    status.begin("agent", False, 10)
    ask = install_ask(monkeypatch, hello())
    assert main(["--agent", "Q27"]) == 1
    assert ask.asked == [] and "Another evaluation is running" in capsys.readouterr().out
    assert (status.read()["state"], status.read()["kind"]) == ("running", "agent")  # the one that was going is untouched


# ---- the rows of the table ------------------------------------------------------------------------------------------------------


def table_columns():
    """The columns of eval_runs, read from supabase/eval_schema.sql."""
    sql = (ROOT / "supabase" / "eval_schema.sql").read_text(encoding="utf-8")
    body = re.search(r"create table if not exists public\.eval_runs \((.*?)\n\);", sql, re.S).group(1)
    return {found.group(1) for found in re.finditer(r"^\s{2}([a-z_]+)\s+(?:text|numeric|integer|timestamptz|jsonb)\b", body, re.M)}


@pytest.mark.parametrize("kind", ["retrieval", "agent"])
def test_a_row_has_exactly_the_columns_of_the_table(kind):
    assert set(results.row("x-1", a_run(kind))) == table_columns() - {"created_at"}  # the table fills in created_at itself


def test_a_row_puts_the_headline_numbers_in_columns_and_keeps_the_whole_run():
    search = results.row("retrieval-1", a_run("retrieval"))
    assert (search["recall_at_k"], search["precision_at_k"], search["mrr"], search["k"], search["questions"]) == (0.9, 0.6, 0.95, 4, 2)
    assert (search["passed"], search["tokens"], search["faithfulness"], search["judged"]) == (None, None, None, None)
    agent = results.row("agent-1", a_run("agent"))
    assert (agent["passed"], agent["right_path"], agent["tokens"], agent["judged"], agent["faithfulness"], agent["hallucinated"]) == (8, 9, 20000, 8, 4.5, 1)
    assert (agent["relevance"], agent["correctness"], agent["right_files"], agent["facts_present"], agent["kb_questions"], agent["clean"]) == (4.8, 4.1, 6, 5, 6, 10)
    assert agent["recall_at_k"] is None
    assert (agent["id"], agent["kind"], agent["note"], agent["seconds"], agent["started_at"]) == ("agent-1", "agent", "a note", 3.2, "2026-06-01T12:30:05+00:00")
    assert agent["config"] == {"embedding_model": "m", "top_k": 4} and agent["cases"] == [{"id": "Q1", "answer": "text"}]
    assert agent["scores"]["tokens"] == {"big": 12000, "small": 8000} and agent["stopped"] is None and agent["not_run"] == []


def test_a_run_that_stopped_early_keeps_why_and_what_was_not_run():
    row = results.row("agent-1", a_run("agent", stopped="a Groq limit", not_run=["Q05", "Q06"]))
    assert row["stopped"] == "a Groq limit" and row["not_run"] == ["Q05", "Q06"]


def test_a_nul_character_is_taken_out_because_postgres_would_refuse_the_whole_run():
    row = results.row("agent-1", a_run("agent", cases=[{"id": "Q1", "answer": "bad\x00text"}], note="n\x00ote"))
    assert row["cases"][0]["answer"] == "badtext" and row["note"] == "note"


def test_only_saved_runs_are_listed(results_folder):
    results.save(a_run("agent"))
    results.save(a_run("agent"))  # begun in the same second: -2
    for name in ("status.json", "notes.json", "agent-today.json", "retrieval-20260601T123005Z.json.tmp", "last-run.log"):
        (results_folder / name).write_text("{}", encoding="utf-8")
    assert [path.name for path in results.saved_files()] == ["agent-20260601T123005Z-2.json", "agent-20260601T123005Z.json"]


# ---- copying the runs to the table ----------------------------------------------------------------------------------------------


def test_sync_copies_the_runs_the_table_lacks_and_nothing_twice(eval_table):
    first, second = results.save(a_run("retrieval")), results.save(a_run("agent", started="2026-06-02T09:00:00+00:00"))
    eval_table.rows[first.stem] = {"id": first.stem, "started_at": "kept", "kind": "retrieval"}  # already there
    assert results.sync() == (1, "")
    assert set(eval_table.rows) == {first.stem, second.stem} and eval_table.rows[first.stem]["started_at"] == "kept"
    seen = len(eval_table.calls)
    assert results.sync() == (0, "") and len(eval_table.calls) == seen + 1  # one read of the ids, and no write


@pytest.mark.parametrize(
    "change",
    [{"audit_sync": False}, {"supabase_secret_key": ""}, {"supabase_secret_key": "sb_publishable_not_a_secret"}, {"supabase_url": ""}],
    ids=["switched off", "no secret key", "a publishable key in the secret slot", "accounts not set up"],
)
def test_sync_is_off_without_the_switch_accounts_or_a_secret_key(eval_table, monkeypatch, change):
    results.save(a_run())
    for name, value in change.items():
        monkeypatch.setattr(get_settings(), name, value)
    assert results.sync() is None and eval_table.calls == []


def test_nothing_is_called_when_nothing_is_saved(eval_table):
    assert results.sync() == (0, "") and eval_table.calls == []


def test_a_table_that_does_not_exist_is_a_reason_and_not_an_error(eval_table):
    results.save(a_run())
    eval_table.missing = True
    copied, why = results.sync()
    assert copied == 0 and "eval_schema.sql" in why


@pytest.mark.parametrize("status_code", [401, 503])
def test_a_supabase_that_is_down_or_refuses_the_key_is_a_reason_and_not_an_error(eval_table, status_code):
    results.save(a_run())
    eval_table.down = status_code
    copied, why = results.sync()
    assert copied == 0 and why.startswith("Supabase did not take it") and str(status_code) in why


def test_a_run_that_supabase_refuses_does_not_stop_the_others(eval_table):
    first, second, third = (results.save(a_run("retrieval", started=f"2026-06-0{day}T12:00:00+00:00")) for day in (1, 2, 3))
    eval_table.refuse = second.stem
    copied, why = results.sync()
    assert copied == 2 and set(eval_table.rows) == {first.stem, third.stem} and why.startswith("1 saved run could not be copied")


def test_a_supabase_that_fails_while_writing_stops_the_copy_with_a_reason(eval_table, monkeypatch):
    for day in (1, 2, 3):
        results.save(a_run("retrieval", started=f"2026-06-0{day}T12:00:00+00:00"))
    writes = []

    def fails(table, rows):
        writes.append(rows[0]["id"])
        raise audit_store.AuditStoreError("Supabase answered HTTP 503", 503)

    monkeypatch.setattr(audit_store, "insert", fails)
    copied, why = results.sync()
    assert copied == 0 and why.startswith("Supabase did not take it") and "503" in why
    assert len(writes) == 1  # a Supabase that is down is not asked again for every other run: the next run catches up


def test_a_damaged_saved_file_is_skipped_and_counted(eval_table, results_folder):
    good = results.save(a_run())
    (results_folder / "agent-20260601T000000Z.json").write_text("{ not json", encoding="utf-8")
    (results_folder / "agent-20260601T000001Z.json").write_text("[1, 2]", encoding="utf-8")
    copied, why = results.sync()
    assert copied == 1 and set(eval_table.rows) == {good.stem} and why.startswith("2 saved runs could not be copied")


def test_the_evaluation_table_can_be_read_and_written_but_no_other_table_can(eval_table):
    audit_store.insert(audit_store.EVAL_TABLE, [{"id": "agent-1", "kind": "agent", "started_at": "2026-06-01T00:00:00+00:00"}])
    assert audit_store.select("eval_runs", {"select": "id"}) == [{"id": "agent-1"}]
    with pytest.raises(ValueError):
        audit_store.select("messages", {})  # the chat tables are not ours to touch with the secret key
    assert audit_store.probe("eval_runs") == ""
    eval_table.missing = True
    assert "supabase/eval_schema.sql" in audit_store.probe("eval_runs") and "supabase/audit_schema.sql" in audit_store.probe("query_audit")


def test_an_answer_that_is_not_a_list_of_records_is_a_plain_error(supabase, monkeypatch):
    monkeypatch.setattr(get_settings(), "supabase_secret_key", SECRET)
    supabase.payload = {"not": "a list"}
    with pytest.raises(audit_store.AuditStoreError, match="not a list"):
        audit_store.select("eval_runs", {})


# ---- the command line copies runs --------------------------------------------------------------------------------------------------


def test_a_run_is_copied_to_the_table_when_it_is_saved(perfect_kb, eval_table, capsys):
    assert main(["Q01"]) == 0
    (run_id,) = eval_table.rows
    assert run_id.startswith("retrieval-") and "copied 1 run to the Supabase table eval_runs" in capsys.readouterr().out
    assert eval_table.rows[run_id]["recall_at_k"] == 1.0 and eval_table.rows[run_id]["cases"][0]["id"] == "Q01"


def test_no_sync_and_no_save_leave_the_table_alone(perfect_kb, eval_table):
    main(["Q01", "--no-sync"])
    assert eval_table.calls == [] and len(results.saved_files()) == 1
    main(["Q01", "--no-save"])
    assert eval_table.calls == [] and len(results.saved_files()) == 1


def test_a_copy_that_fails_never_fails_the_run_and_the_next_run_catches_up(perfect_kb, eval_table, capsys):
    eval_table.missing = True
    assert main(["Q01"]) == 0
    out = capsys.readouterr().out
    assert "saved:" in out and "Not copied to Supabase: the Supabase table does not exist yet: run supabase/eval_schema.sql" in out
    eval_table.missing = False
    assert main(["Q01"]) == 0
    assert len(eval_table.rows) == 2 and "copied 2 runs to the Supabase table eval_runs" in capsys.readouterr().out


def test_the_sync_command_copies_what_is_missing_and_runs_nothing(eval_table, capsys, monkeypatch):
    saved = results.save(a_run())
    ask = install_ask(monkeypatch)
    assert main(["--sync"]) == 0
    assert set(eval_table.rows) == {saved.stem} and "copied 1 run to the Supabase table eval_runs" in capsys.readouterr().out
    assert main(["--sync"]) == 0 and "Nothing to copy" in capsys.readouterr().out
    assert ask.asked == [] and status.read() is None  # nothing was asked, and no lock was taken


def test_the_sync_command_says_why_it_could_not_copy(eval_table, capsys, monkeypatch):
    results.save(a_run())
    eval_table.missing = True
    assert main(["--sync"]) == 1 and "eval_schema.sql" in capsys.readouterr().out
    monkeypatch.setattr(get_settings(), "audit_sync", False)
    assert main(["--sync"]) == 1 and "Copying to Supabase is off" in capsys.readouterr().out


@pytest.mark.parametrize(
    "more", [["Q01"], ["--agent"], ["--judge"], ["--all"], ["--followups"], ["--note", "x"], ["--no-save"], ["--no-sync"], ["--k", "2"], ["--budget", "5"]]
)
def test_the_sync_command_is_used_on_its_own(more, capsys):
    with pytest.raises(SystemExit) as stop:
        main(["--sync", *more])
    assert stop.value.code == 2 and "use it on its own" in capsys.readouterr().err


def test_the_secret_key_is_never_printed_saved_or_sent_in_a_body(perfect_kb, eval_table, capsys):
    main(["Q01"])
    sent = [call.content.decode() for call in eval_table.calls if call.method == "POST"]
    assert sent and not any(SECRET in body for body in sent)  # it is only a header
    assert SECRET not in capsys.readouterr().out and SECRET not in results.saved_files()[0].read_text(encoding="utf-8")
