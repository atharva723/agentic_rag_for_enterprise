"""The Evaluation page's data (app/control/evalruns.py) and its routes (/api/staff/evals...): the saved runs (from the Supabase table, or from the
files when the table cannot be used), the run in progress, and the button that starts one. The evaluation tool itself never runs here: a fake stands
in for its process, and a fake Supabase holds the table."""
import json
import re
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import studio
from app.config import ROOT, get_settings
from app.control import evalruns
from app.main import app

client = TestClient(app)
ADMIN = {"X-Admin-Key": "secret"}
SUMMARY_KEYS = {"id", "kind", "started_at", "seconds", "note", "config", "scores", "stopped", "not_run", "synced"}
STATUS_KEYS = {"state", "kind", "judge", "note", "started_at", "done", "total", "current", "message", "run_id"}

pytestmark = pytest.mark.usefixtures("results_folder")


@pytest.fixture(autouse=True)
def staff(monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_api_key", "secret")
    monkeypatch.setattr(evalruns, "_child", None)
    monkeypatch.setattr(evalruns, "_launched", {})


def a_run(kind="retrieval", day=1, hour=12, **more):
    """A run as evals/results.py saves it."""
    scores = {"questions": 2, "k": 4, "recall": 0.9, "precision": 0.6, "mrr": 0.95} if kind == "retrieval" else {"questions": 10, "passed": 8, "tokens": {"m": 5}}
    return {
        "version": 1, "kind": kind, "started_at": datetime(2026, 6, day, hour, tzinfo=timezone.utc).isoformat(), "note": "", "seconds": 3.0,
        "config": {"embedding_model": "m", "top_k": 4}, "scores": scores, "cases": [{"id": "Q1", "question": "q", "answer": "a"}], "stopped": None, "not_run": [], **more,
    }


def run_id_of(run):
    return f"{run['kind']}-{datetime.fromisoformat(run['started_at']).strftime('%Y%m%dT%H%M%SZ')}"


def save(run):
    """Write the run the way the tool does and return its id."""
    folder = get_settings().eval_dir
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{run_id_of(run)}.json").write_text(json.dumps(run), encoding="utf-8")
    return run_id_of(run)


def in_table(table, run, **columns):
    """Put the run in the fake Supabase table, as a row (the headline numbers are columns there too)."""
    table.rows[run_id_of(run)] = {"id": run_id_of(run), **run, **columns}
    return run_id_of(run)


def ago(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat()


def write_note(**more):
    """The status file of the evaluation tool (evals/status.py)."""
    note = {
        "state": "running", "kind": "agent", "judge": True, "note": "n", "pid": 4242, "started_at": ago(minutes=5), "updated_at": ago(),
        "done": 4, "total": 10, "current": "Q05", "message": "", "run_id": None, **more,
    }
    get_settings().eval_dir.mkdir(parents=True, exist_ok=True)
    (get_settings().eval_dir / "status.json").write_text(json.dumps(note), encoding="utf-8")


class FakeProcess:
    """Stands in for the process of the evaluation tool. code None means it is still going."""

    def __init__(self, pid=4242, code=None):
        self.pid, self.code = pid, code

    def poll(self):
        return self.code


@pytest.fixture
def popen(monkeypatch):
    """The processes the server would have started, as (command, keyword arguments)."""
    made = []

    def fake(command, **kwargs):
        made.append((command, kwargs))
        return FakeProcess()

    monkeypatch.setattr(evalruns.subprocess, "Popen", fake)
    return made


# ---- the list, from the saved files -----------------------------------------------------------------------------------------------


def test_with_no_runs_the_list_is_empty_and_idle():
    found = evalruns.runs()
    assert (found["source"], found["notice"], found["items"]) == ("local", None, [])
    assert found["status"]["state"] == "idle" and set(found["status"]) == STATUS_KEYS


def test_saved_files_are_listed_newest_first_whatever_their_kind_and_without_their_questions():
    ids = [save(a_run("agent", day=2)), save(a_run("retrieval", day=3)), save(a_run("agent", day=1))]
    found = evalruns.runs()
    assert [item["id"] for item in found["items"]] == [ids[1], ids[0], ids[2]]  # by when they began: not by name, where "agent" comes first
    assert all(set(item) == SUMMARY_KEYS and item["synced"] is None and "cases" not in item for item in found["items"])
    assert found["items"][0]["scores"]["recall"] == 0.9 and found["items"][0]["config"]["top_k"] == 4


def test_files_that_are_not_runs_are_skipped(results_folder):
    good = save(a_run())
    for name, text in {
        "status.json": "{}", "notes.json": "{}", "agent-today.json": "{}", "agent-20260601T000000Z.json": "{ damaged", "agent-20260601T000001Z.json": "[1, 2]",
        "agent-20260601T000002Z.json": json.dumps({"kind": "weird", "started_at": "x"}), "agent-20260601T000003Z.json": json.dumps({"kind": "agent"}),
        "copy of a run.json": json.dumps(a_run(day=9)),  # a real run under a name the tool never gives
    }.items():
        (results_folder / name).write_text(text, encoding="utf-8")
    assert [item["id"] for item in evalruns.runs()["items"]] == [good]


def test_odd_fields_in_a_run_never_break_the_list():
    odd = a_run(config="x", scores=[1], seconds="fast", not_run="no", stopped=5, note=3, cases="none")
    save(odd)
    (item,) = evalruns.runs()["items"]
    assert (item["config"], item["scores"], item["seconds"], item["not_run"], item["stopped"], item["note"]) == ({}, {}, None, 0, None, "")
    assert evalruns.run(run_id_of(odd))["cases"] == []


def test_the_list_is_cut_to_the_newest_runs(monkeypatch):
    monkeypatch.setattr(evalruns, "LIST_LIMIT", 2)
    ids = [save(a_run(day=day)) for day in (1, 2, 3)]
    assert [item["id"] for item in evalruns.runs()["items"]] == [ids[2], ids[1]]


def test_only_the_newest_saved_files_are_read(monkeypatch):
    monkeypatch.setattr(evalruns, "LOCAL_LIMIT", 2)  # so a folder of thousands of files is not read whole
    ids = [save(a_run(day=day)) for day in (1, 2, 3)]
    assert [item["id"] for item in evalruns.runs()["items"]] == [ids[2], ids[1]]


@pytest.mark.parametrize("seconds, shown", [("fast", None), (True, None), (None, None), (3.5, 3.5), (4, 4)])
def test_how_long_a_run_took_is_a_number_or_nothing(seconds, shown):
    save(a_run(seconds=seconds))
    assert evalruns.runs()["items"][0]["seconds"] == shown


def test_a_run_whose_time_cannot_be_read_is_listed_last_and_never_breaks_the_list(results_folder):
    newer, older = save(a_run(day=2)), save(a_run(day=1))
    (results_folder / "agent-20260603T120000Z.json").write_text(json.dumps(a_run("agent", started_at="yesterday")), encoding="utf-8")
    assert [item["id"] for item in evalruns.runs()["items"]] == [newer, older, "agent-20260603T120000Z"]


def test_the_list_says_how_many_questions_a_stopped_run_did_not_reach():
    save(a_run("agent", stopped="a Groq limit", not_run=["Q05", "Q06"]))
    (item,) = evalruns.runs()["items"]
    assert (item["stopped"], item["not_run"]) == ("a Groq limit", 2)


# ---- the list, from the Supabase table --------------------------------------------------------------------------------------------


def test_with_the_table_working_the_list_is_the_tables_runs_without_their_questions(eval_table):
    older, newer = in_table(eval_table, a_run(day=1), recall_at_k=0.9), in_table(eval_table, a_run("agent", day=2))
    found = evalruns.runs()
    assert (found["source"], found["notice"]) == ("supabase", None)
    assert [item["id"] for item in found["items"]] == [newer, older]
    assert all(set(item) == SUMMARY_KEYS and item["synced"] is True for item in found["items"])
    params = eval_table.calls[0].url.params
    assert params["select"] == "id,kind,started_at,seconds,note,config,scores,stopped,not_run"  # the questions are the heavy part: not asked for
    assert params["order"] == "started_at.desc" and params["limit"] == "60"


def test_a_run_only_on_this_computer_is_listed_marked_and_explained(eval_table):
    there = in_table(eval_table, a_run(day=1))
    here = save(a_run("agent", day=2))
    found = evalruns.runs()
    assert [(item["id"], item["synced"]) for item in found["items"]] == [(here, False), (there, True)]
    assert found["notice"] == "1 saved run is only on this computer, not in the history in Supabase yet." and found["unsynced"] == 1
    save(a_run("agent", day=3))
    assert evalruns.runs()["notice"].startswith("2 saved runs are only on this computer") and evalruns.runs()["unsynced"] == 2


def test_a_saved_run_that_the_table_has_is_listed_once(eval_table):
    run = a_run()
    save(run)
    in_table(eval_table, run)
    found = evalruns.runs()
    assert [(item["id"], item["synced"]) for item in found["items"]] == [(run_id_of(run), True)] and found["notice"] is None


def test_when_the_tables_page_is_full_older_saved_runs_are_not_called_missing(eval_table, monkeypatch):
    monkeypatch.setattr(evalruns, "LIST_LIMIT", 2)
    newest, middle = in_table(eval_table, a_run(day=5)), in_table(eval_table, a_run(day=4))
    old = save(a_run(day=1))  # the table has it too, further back than this page reaches
    assert [item["id"] for item in evalruns.runs()["items"]] == [newest, middle] and old not in str(evalruns.runs())
    assert evalruns.runs()["notice"] is None  # it is not called "only on this computer": the page cannot tell, so it says nothing
    fresh = save(a_run(day=6))  # newer than the oldest run listed: it cannot be in the table
    assert [item["id"] for item in evalruns.runs()["items"]] == [fresh, newest]


def test_a_missing_table_gives_the_saved_files_and_the_reason(eval_table):
    eval_table.missing = True
    here = save(a_run())
    found = evalruns.runs()
    assert (found["source"], [item["id"] for item in found["items"]], found["items"][0]["synced"]) == ("local", [here], None)
    assert "supabase/eval_schema.sql" in found["notice"]


def test_a_supabase_that_is_down_gives_the_saved_files_and_the_reason(eval_table):
    eval_table.down = 503
    save(a_run())
    found = evalruns.runs()
    assert found["source"] == "local" and found["notice"].startswith("Supabase could not be read") and "503" in found["notice"] and len(found["items"]) == 1


def test_with_copying_off_the_saved_files_are_listed_and_supabase_is_not_called(eval_table, monkeypatch):
    monkeypatch.setattr(get_settings(), "audit_sync", False)
    save(a_run())
    found = evalruns.runs()
    assert (found["source"], found["notice"], len(found["items"])) == ("local", None, 1) and eval_table.calls == []


def test_table_rows_that_are_not_runs_are_skipped(eval_table):
    good = in_table(eval_table, a_run())
    eval_table.rows["agent-20260601T000000Z"] = {"id": "agent-20260601T000000Z", "kind": "weird", "started_at": "2026-06-01T00:00:00+00:00", **{k: None for k in evalruns.SUMMARY.split(",")[3:]}}
    eval_table.rows["x"] = {"id": "x", "kind": "agent", "started_at": "2026-06-01T00:00:00+00:00", **{k: None for k in evalruns.SUMMARY.split(",")[3:]}}
    assert [item["id"] for item in evalruns.runs()["items"]] == [good]


# ---- one run ----------------------------------------------------------------------------------------------------------------------


def test_one_run_comes_back_with_its_questions_from_its_file_without_calling_supabase(eval_table):
    run_id = save(a_run("agent"))
    found = evalruns.run(run_id)
    assert found["id"] == run_id and found["cases"] == [{"id": "Q1", "question": "q", "answer": "a"}] and found["scores"]["passed"] == 8
    assert set(found) == {"id", "kind", "started_at", "seconds", "note", "config", "scores", "stopped", "not_run", "cases"} and eval_table.calls == []


def test_only_questions_that_are_objects_come_back_with_a_run():
    run_id = save(a_run("agent", cases=[{"id": "Q1"}, "junk", 7, None, ["x"]]))
    assert evalruns.run(run_id)["cases"] == [{"id": "Q1"}]


def test_a_run_only_in_the_table_is_read_from_it_without_the_columns_of_the_headline_numbers(eval_table):
    run_id = in_table(eval_table, a_run("agent"), recall_at_k=None, passed=8, created_at="2026-06-01T12:00:05+00:00")
    found = evalruns.run(run_id)
    assert found["cases"] == [{"id": "Q1", "question": "q", "answer": "a"}]
    assert set(found) == {"id", "kind", "started_at", "seconds", "note", "config", "scores", "stopped", "not_run", "cases"}
    assert eval_table.calls[0].url.params["id"] == f"eq.{run_id}"


def test_a_damaged_file_falls_back_to_the_table(eval_table, results_folder):
    run = a_run()
    in_table(eval_table, run)
    results_folder.mkdir(parents=True, exist_ok=True)
    (results_folder / f"{run_id_of(run)}.json").write_text("{ damaged", encoding="utf-8")
    assert evalruns.run(run_id_of(run))["cases"] == [{"id": "Q1", "question": "q", "answer": "a"}]


@pytest.mark.parametrize("run_id", ["../audit", "agent-1", "status", "retrieval-20260601T120000Z/../x", "agent-20260601T120000Z.json", "", "AGENT-20260601T120000Z"])
def test_an_id_that_is_not_a_run_id_is_nothing_and_touches_nothing(eval_table, run_id):
    assert evalruns.run(run_id) is None and eval_table.calls == []


def test_a_run_that_is_nowhere_is_nothing_and_a_down_table_does_not_raise(eval_table):
    assert evalruns.run("agent-20260601T120000Z") is None
    eval_table.down = 503
    assert evalruns.run("agent-20260601T120000Z") is None


# ---- the run in progress ----------------------------------------------------------------------------------------------------------


def test_with_no_note_nothing_is_running():
    assert evalruns.status() == {**{key: None for key in STATUS_KEYS}, "state": "idle", "judge": False, "note": "", "done": 0, "total": 0, "current": "", "message": ""}


def test_a_note_with_news_is_a_run_and_shows_how_far_it_is():
    write_note()
    found = evalruns.status()
    assert set(found) == STATUS_KEYS and (found["state"], found["kind"], found["judge"], found["done"], found["total"], found["current"]) == ("running", "agent", True, 4, 10, "Q05")


def test_a_run_with_news_nine_minutes_ago_is_still_running():
    write_note(updated_at=ago(minutes=9))
    assert evalruns.status()["state"] == "running"  # a question that waits for Groq's limit can be quiet for a while


def test_the_portal_and_the_tool_agree_on_how_long_no_news_is_too_long():
    from evals import status

    assert evalruns.STALE_AFTER == status.STALE_AFTER  # the portal cannot import the tool, so the two copies of the number are compared here


def test_a_run_with_no_news_for_ten_minutes_has_stopped_and_a_very_old_note_is_forgotten():
    write_note(updated_at=ago(minutes=11))
    assert evalruns.status()["state"] == "failed" and "no news for 10 minutes" in evalruns.status()["message"]
    write_note(updated_at=ago(hours=2))
    assert evalruns.status()["state"] == "idle"


@pytest.mark.parametrize("state, message, run_id", [("done", "", "agent-20260601T120000Z"), ("failed", "Q05 failed: RuntimeError: boom", None)])
def test_how_the_last_run_ended_is_shown_for_an_hour(state, message, run_id):
    write_note(state=state, message=message, run_id=run_id, updated_at=ago(minutes=30), current="")
    found = evalruns.status()
    assert (found["state"], found["message"], found["run_id"]) == (state, message, run_id)
    write_note(state=state, message=message, run_id=run_id, updated_at=ago(hours=2))
    assert evalruns.status()["state"] == "idle"


@pytest.mark.parametrize("text", ["", "garbage", "[1, 2]", json.dumps({"state": "running"}), json.dumps({"state": "running", "updated_at": "never"})])
def test_a_damaged_note_is_no_run(text):
    get_settings().eval_dir.mkdir(parents=True, exist_ok=True)
    (get_settings().eval_dir / "status.json").write_text(text, encoding="utf-8")
    assert evalruns.status()["state"] == "idle"


def test_a_note_with_odd_fields_gives_safe_ones():
    write_note(done="x", total=True, kind="weird", run_id="../x", note=5, current=[1], judge="yes", message=None)
    found = evalruns.status()
    assert (found["done"], found["total"], found["kind"], found["run_id"], found["note"], found["current"], found["judge"], found["message"]) == (0, 0, None, None, "", "", False, "")


def test_a_process_this_server_started_that_has_not_written_yet_is_starting(monkeypatch):
    monkeypatch.setattr(evalruns, "_child", FakeProcess())
    monkeypatch.setattr(evalruns, "_launched", {"kind": "agent", "judge": True, "at": datetime.now(timezone.utc)})
    found = evalruns.status()
    assert (found["state"], found["message"], found["kind"], found["judge"]) == ("running", "Starting…", "agent", True)


def test_a_process_that_is_still_alive_is_a_run_even_when_its_note_is_old(monkeypatch):
    monkeypatch.setattr(evalruns, "_child", FakeProcess(pid=4242))
    write_note(pid=4242, updated_at=ago(minutes=20))
    assert evalruns.status()["state"] == "running"


def test_a_process_that_is_gone_without_saying_it_finished_has_failed_and_the_end_of_its_log_says_why(monkeypatch, results_folder):
    monkeypatch.setattr(evalruns, "_child", FakeProcess(pid=4242, code=1))
    write_note(pid=4242)  # fresh, but the process behind it is gone
    (results_folder / "last-run.log").write_text("Traceback...\nRuntimeError: GROQ_API_KEY is missing\n", encoding="utf-8")
    found = evalruns.status()
    assert found["state"] == "failed" and found["message"].startswith("The evaluation stopped without finishing.") and "GROQ_API_KEY is missing" in found["message"]


def test_a_process_that_died_before_its_first_note_has_failed_for_an_hour(monkeypatch, results_folder):
    monkeypatch.setattr(evalruns, "_child", FakeProcess(code=1))
    monkeypatch.setattr(evalruns, "_launched", {"kind": "retrieval", "judge": False, "at": datetime.now(timezone.utc)})
    results_folder.mkdir(parents=True, exist_ok=True)
    (results_folder / "last-run.log").write_text("ModuleNotFoundError: No module named 'pinecone'\n", encoding="utf-8")
    assert evalruns.status()["state"] == "failed" and "No module named 'pinecone'" in evalruns.status()["message"]
    monkeypatch.setattr(evalruns, "_launched", {"kind": "retrieval", "judge": False, "at": datetime.now(timezone.utc) - timedelta(hours=2)})
    assert evalruns.status()["state"] == "idle"


def test_a_run_of_another_process_is_not_called_dead_because_this_servers_process_ended(monkeypatch):
    monkeypatch.setattr(evalruns, "_child", FakeProcess(pid=1111, code=0))
    write_note(pid=4242)  # a run started from a terminal
    assert evalruns.status()["state"] == "running"


def test_only_the_end_of_a_long_log_is_read(results_folder):
    results_folder.mkdir(parents=True, exist_ok=True)
    (results_folder / "last-run.log").write_text("x" * 10_000 + "\nthe last line\n", encoding="utf-8")
    assert evalruns._tail().endswith("the last line") and len(evalruns._tail()) <= 300
    (results_folder / "last-run.log").unlink()
    assert evalruns._tail() == ""


# ---- starting a run ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("level, options, kind, judge", [("search", [], "retrieval", False), ("agent", ["--agent"], "agent", False), ("judge", ["--agent", "--judge"], "agent", True)])
def test_each_level_starts_the_tool_with_its_own_options_as_a_process_of_its_own(popen, level, options, kind, judge):
    started = evalruns.start(level)
    ((command, kwargs),) = popen
    assert command == [sys.executable, "-m", "evals", *options, "--note", "started from the Staff Portal"]
    assert kwargs["cwd"] == ROOT and kwargs["stdin"] == subprocess.DEVNULL and kwargs["stderr"] == subprocess.STDOUT
    assert kwargs["env"]["PYTHONIOENCODING"] == "utf-8" and kwargs["stdout"].name.endswith("last-run.log") and kwargs["stdout"].closed
    assert (started["state"], started["kind"], started["judge"], started["message"]) == ("running", kind, judge, "Starting…")


def test_how_the_last_run_ended_is_cleared_when_a_new_one_starts(popen, results_folder):
    write_note(state="done", run_id="agent-20260601T120000Z", updated_at=ago(minutes=1))
    evalruns.start("search")
    assert not (results_folder / "status.json").exists()


def test_a_run_going_already_is_refused_and_nothing_starts_or_changes(popen, results_folder):
    write_note()
    before = (results_folder / "status.json").read_text(encoding="utf-8")
    with pytest.raises(evalruns.EvalError) as refused:
        evalruns.start("agent")
    assert (refused.value.status_code, "already running" in refused.value.detail) == (409, True)
    assert popen == [] and (results_folder / "status.json").read_text(encoding="utf-8") == before


def test_a_run_this_server_started_that_is_still_starting_also_refuses_a_second(popen):
    evalruns.start("search")
    with pytest.raises(evalruns.EvalError) as refused:
        evalruns.start("search")
    assert refused.value.status_code == 409 and len(popen) == 1


def test_two_clicks_at_the_same_moment_start_one_run(monkeypatch):
    made, entered, release, outcomes = [], threading.Event(), threading.Event(), []

    def slow(command, **kwargs):
        made.append(command)
        entered.set()
        release.wait(timeout=5)  # the first start is still starting when the second click arrives
        return FakeProcess()

    monkeypatch.setattr(evalruns.subprocess, "Popen", slow)

    def click():
        try:
            outcomes.append(evalruns.start("search")["state"])
        except evalruns.EvalError as refused:
            outcomes.append(refused.status_code)

    first = threading.Thread(target=click)
    first.start()
    assert entered.wait(timeout=5)
    second = threading.Thread(target=click)
    second.start()
    second.join(timeout=0.3)  # the second click has had plenty of time to start a process of its own, if nothing made it wait
    assert len(made) == 1 and second.is_alive()
    release.set()
    first.join(timeout=5)
    second.join(timeout=5)
    assert len(made) == 1 and sorted(map(str, outcomes)) == ["409", "running"]


def test_it_says_so_when_the_tool_is_not_installed_with_this_server(popen, monkeypatch, tmp_path):
    monkeypatch.setattr(evalruns, "ROOT", tmp_path)
    with pytest.raises(evalruns.EvalError) as refused:
        evalruns.start("search")
    assert refused.value.status_code == 503 and "evals/" in refused.value.detail and popen == []


def test_a_process_that_cannot_be_started_is_a_plain_error_that_leaks_no_path(monkeypatch):
    def broken(command, **kwargs):
        raise FileNotFoundError("C:/private/place/python.exe")

    monkeypatch.setattr(evalruns.subprocess, "Popen", broken)
    with pytest.raises(evalruns.EvalError) as failed:
        evalruns.start("search")
    assert (failed.value.status_code, failed.value.detail) == (500, "The evaluation could not be started (FileNotFoundError).")
    assert evalruns._child is None and evalruns.status()["state"] == "idle"


# ---- "Sync now", and the tokens a day used ----------------------------------------------------------------------------------------


def test_sync_runs_the_tools_own_copy_command_and_returns_what_it_said(monkeypatch):
    seen = []

    def run(command, **kwargs):
        seen.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, stdout=b"copied 1 run to the Supabase table eval_runs\n", stderr=b"")

    monkeypatch.setattr(evalruns.subprocess, "run", run)
    assert client.post("/api/staff/evals/sync", headers=ADMIN).json() == {"ok": True, "message": "copied 1 run to the Supabase table eval_runs"}
    ((command, kwargs),) = seen
    assert command == [sys.executable, "-m", "evals", "--sync"] and kwargs["cwd"] == ROOT and kwargs["timeout"] == evalruns.SYNC_TIMEOUT


@pytest.mark.parametrize("error, status", [(subprocess.TimeoutExpired("x", 90), 504), (FileNotFoundError("C:/private/python"), 500)])
def test_a_sync_that_cannot_finish_is_a_plain_error(monkeypatch, error, status):
    def run(command, **kwargs):
        raise error

    monkeypatch.setattr(evalruns.subprocess, "run", run)
    res = client.post("/api/staff/evals/sync", headers=ADMIN)
    assert res.status_code == status and "private" not in res.text


def test_the_tokens_of_recent_runs_add_up_by_model():
    for day, tokens in ((1, {"big": 100}), (2, {"big": 5, "small": 7})):
        run = a_run("agent", day=day)
        run["scores"] = {**run["scores"], "tokens": tokens}
        save(run)
    assert evalruns.tokens_since(datetime(2026, 6, 1, tzinfo=timezone.utc)) == {"big": 105, "small": 7}
    assert evalruns.tokens_since(datetime(2026, 6, 2, tzinfo=timezone.utc)) == {"big": 5, "small": 7}


# ---- the routes -------------------------------------------------------------------------------------------------------------------


ROUTES = [("get", "/evals"), ("get", "/evals/status"), ("get", "/evals/agent-20260601T120000Z"), ("post", "/evals/run"), ("post", "/evals/sync")]


@pytest.mark.parametrize("method, path", ROUTES)
def test_the_routes_need_the_admin_key(method, path, popen):
    send = lambda **kwargs: getattr(client, method)(f"/api/staff{path}", **({"json": {"level": "search"}} if method == "post" else {}), **kwargs)  # noqa: E731
    assert send().status_code == 401
    assert send(headers={"X-Admin-Key": "wrong"}).status_code == 401
    assert send(headers={"Authorization": "Bearer a-real-looking-login-token"}).status_code == 401  # being signed in is not enough
    assert popen == []  # a refused request starts nothing


def test_without_an_emergency_key_set_the_key_header_opens_nothing(monkeypatch, popen):
    monkeypatch.setattr(get_settings(), "admin_api_key", "")
    for method, path in ROUTES:
        for key, status in (("", 401), ("anything", 403)):  # no key = sign in with a staff account
            res = getattr(client, method)(f"/api/staff{path}", **({"json": {"level": "search"}} if method == "post" else {}), headers={"X-Admin-Key": key})
            assert res.status_code == status, path
    assert popen == []


def test_the_list_route_serves_the_report():
    run_id = save(a_run("agent"))
    body = client.get("/api/staff/evals", headers=ADMIN).json()
    assert set(body) == {"source", "notice", "unsynced", "items", "status"} and [item["id"] for item in body["items"]] == [run_id]


def test_the_status_route_is_not_taken_for_a_run_id():
    write_note()
    body = client.get("/api/staff/evals/status", headers=ADMIN).json()
    assert set(body) == STATUS_KEYS and body["state"] == "running"


def test_the_run_route_serves_one_run_and_refuses_what_is_not_a_run_id():
    run_id = save(a_run("agent"))
    assert client.get(f"/api/staff/evals/{run_id}", headers=ADMIN).json()["cases"] == [{"id": "Q1", "question": "q", "answer": "a"}]
    assert client.get("/api/staff/evals/agent-20260602T120000Z", headers=ADMIN).status_code == 404
    for bad in ("nope", "agent-1", "x" * 80, "agent-20260601T120000Z.json"):
        assert client.get(f"/api/staff/evals/{bad}", headers=ADMIN).status_code == 422, bad


def test_the_start_route_starts_one_run_and_refuses_a_second_and_a_bad_level(popen):
    first = client.post("/api/staff/evals/run", json={"level": "judge"}, headers=ADMIN)
    assert first.status_code == 202 and (first.json()["state"], first.json()["kind"], first.json()["judge"]) == ("running", "agent", True)
    second = client.post("/api/staff/evals/run", json={"level": "search"}, headers=ADMIN)
    assert second.status_code == 409 and "already running" in second.json()["detail"] and len(popen) == 1
    for body in ({"level": "everything"}, {}, {"level": 1}, {"level": ["search"]}):
        assert client.post("/api/staff/evals/run", json=body, headers=ADMIN).status_code == 422, body


def test_the_start_route_says_why_it_could_not_start(popen, monkeypatch, tmp_path):
    monkeypatch.setattr(evalruns, "ROOT", tmp_path)
    res = client.post("/api/staff/evals/run", json={"level": "search"}, headers=ADMIN)
    assert res.status_code == 503 and "evals/" in res.json()["detail"]


def test_no_reply_holds_a_key(eval_table, popen, monkeypatch):
    for name in ("groq_api_key", "tavily_api_key", "pinecone_api_key", "admin_api_key", "supabase_secret_key", "supabase_publishable_key"):
        monkeypatch.setattr(get_settings(), name, f"SECRET-{name}")
    monkeypatch.setattr(get_settings(), "admin_api_key", "secret")
    # the fake table insists on the real secret key, so the table is not in use here: the files are read
    monkeypatch.setattr(get_settings(), "audit_sync", False)
    run_id = save(a_run("agent"))
    headers = {"X-Admin-Key": "secret"}
    replies = [client.get("/api/staff/evals", headers=headers), client.get("/api/staff/evals/status", headers=headers), client.get(f"/api/staff/evals/{run_id}", headers=headers)]
    replies.append(client.post("/api/staff/evals/run", json={"level": "search"}, headers=headers))
    assert all("SECRET-" not in reply.text for reply in replies)


# ---- testing an Agent Studio draft ------------------------------------------------------------------------------------------------


def test_a_draft_test_hands_the_tool_the_changes_in_a_file_and_publishes_nothing(popen, results_folder):
    res = client.post("/api/staff/agent/test", json={"base": 0, "changes": {"max_retries": 2}, "level": "followups"}, headers=ADMIN)
    assert res.status_code == 202 and res.json()["note"] == evalruns.DRAFT_NOTE
    ((command, _),) = popen
    draft = results_folder / "draft.json"
    assert command == [sys.executable, "-m", "evals", "--agent", "--followups", "--note", evalruns.DRAFT_NOTE, "--draft", str(draft.resolve())]
    assert json.loads(draft.read_text(encoding="utf-8")) == {"max_retries": 2} and studio.current()["version"] == 0
    assert evalruns.runs()["items"] == []  # the draft file is not a run


@pytest.mark.parametrize(
    "body, status",
    [
        ({"base": 0, "changes": {"max_retries": 2}, "level": "search"}, 422),  # the search check cannot measure it
        ({"base": 0, "changes": {"DIRECT": "Say anything."}, "level": "agent"}, 422),  # refused like a publish
        ({"base": 0, "changes": {"top_k": 4}, "level": "agent"}, 422),  # nothing different
        ({"base": 3, "changes": {"top_k": 6}, "level": "agent"}, 409),  # published since
    ],
)
def test_a_draft_that_cannot_be_tested_fairly_is_refused_and_nothing_starts(popen, body, status):
    assert client.post("/api/staff/agent/test", json=body, headers=ADMIN).status_code == status and popen == []


def test_the_draft_routes_need_the_admin_key(popen):
    assert client.post("/api/staff/agent/test", json={"base": 0, "changes": {"top_k": 6}, "level": "agent"}).status_code == 401
    assert client.get("/api/staff/agent/test").status_code == 401 and popen == []


def test_a_draft_result_sits_beside_the_published_run_of_the_same_questions():
    def cases(**answers):
        return [{"id": qid, "ok": ok} for qid, ok in answers.items()]

    assert client.get("/api/staff/agent/test", headers=ADMIN).json()["result"] is None
    save(a_run("agent", day=1, cases=cases(Q01=True, Q02=False, Q03=True)))
    save(a_run("agent", day=2, cases=cases(F01=True)))  # other questions (a follow-up run): not compared
    drafted = [*cases(Q02=True), {"id": "Q01", "ok": True, "judge": {"hallucinated": True}}]  # a made-up answer does not count as passed
    save(a_run("agent", day=3, cases=drafted, config={"draft": ["Rewrites allowed"]}))
    result = client.get("/api/staff/agent/test", headers=ADMIN).json()["result"]
    assert (result["tested"], result["passed"], result["questions"], result["failed"]) == (["Rewrites allowed"], 1, 2, ["Q01"])
    published = result["published"]
    assert (published["compared"], published["passed"], published["worse"], published["better"]) == (2, 1, ["Q01"], ["Q02"])


# ---- the two sides stay apart -----------------------------------------------------------------------------------------------------


def test_the_app_never_imports_the_evaluation_tool_and_the_tool_never_imports_the_portal():
    """They share the layout of a run and of the status file, and nothing else. A run is started as a process, so the web server never loads the
    evaluation code (or its second copy of the search model), and the tool can be run, changed or moved without the portal."""
    importing = re.compile(r"^\s*(?:from|import)\s+(\S+)", re.M)
    for path in (ROOT / "app").rglob("*.py"):
        assert not [name for name in importing.findall(path.read_text(encoding="utf-8")) if name == "evals" or name.startswith("evals.")], path.name
    for path in (ROOT / "evals").glob("*.py"):
        assert not [name for name in importing.findall(path.read_text(encoding="utf-8")) if name.startswith(("app.api", "app.control", "app.main"))], path.name
