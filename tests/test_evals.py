"""The evaluation component (evals/): its scoring rules, its two kinds of run, the saved file and the command line. All offline, on fakes."""
import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app import studio
from app.config import Settings, get_settings
from app.rag import store
from eval_helpers import FOLLOWUPS, PATHS, QUESTIONS, ROOT, install_ask, question, raw, reply, seeded
from evals import metrics, report, results, runner
from evals.__main__ import main

pytestmark = pytest.mark.usefixtures("results_folder", "no_waiting")  # no test writes into the real data/evals/ or sleeps


# ---- the scoring rules --------------------------------------------------------


def test_a_search_that_finds_only_expected_files_first_scores_full_marks():
    assert metrics.rank_scores(["a.md", "a.md", "a.md", "a.md"], ["a.md"], 4) == {"recall": 1.0, "precision": 1.0, "rank": 1}


def test_recall_counts_files_and_precision_counts_chunks():
    found = ["x.md", "a.md", "a.md", "b.md"]  # both expected files appear, three of the four chunks are right, the first right one is second
    assert metrics.rank_scores(found, ["a.md", "b.md"], 4) == {"recall": 1.0, "precision": 0.75, "rank": 2}


def test_a_missing_file_lowers_recall_and_a_total_miss_has_no_rank():
    assert metrics.rank_scores(["a.md", "c.md"], ["a.md", "b.md"], 4) == {"recall": 0.5, "precision": 0.25, "rank": 1}
    assert metrics.rank_scores(["c.md", "d.md"], ["a.md"], 4) == {"recall": 0.0, "precision": 0.0, "rank": None}


def test_only_the_first_k_chunks_count():
    found = ["c.md", "c.md", "a.md"]
    assert metrics.rank_scores(found, ["a.md"], 2) == {"recall": 0.0, "precision": 0.0, "rank": None}
    assert metrics.rank_scores(found, ["a.md"], 3) == {"recall": 1.0, "precision": 0.3333, "rank": 3}


def test_a_search_that_returns_fewer_chunks_than_k_is_not_forgiven():
    assert metrics.rank_scores(["a.md"], ["a.md"], 4)["precision"] == 0.25


def test_mrr_is_the_mean_of_one_over_the_rank_and_a_miss_counts_zero():
    cases = [{"recall": 1, "precision": 1, "rank": 1}, {"recall": 1, "precision": 0.5, "rank": 2}, {"recall": 0, "precision": 0, "rank": None}]
    assert metrics.retrieval_scores(cases, 4) == {"questions": 3, "k": 4, "recall": 0.6667, "precision": 0.5, "mrr": 0.5}


def test_a_run_with_no_questions_scores_zero_instead_of_dividing_by_nothing():
    assert metrics.retrieval_scores([], 4) == {"questions": 0, "k": 4, "recall": 0.0, "precision": 0.0, "mrr": 0.0}


def test_plain_makes_dashes_and_spaces_alike_and_ignores_case():
    assert metrics.plain("14\u202fCharacters,\u00a0no\u2011scheduled\u2013expiry \u2014  ok\n") == "14 characters, no-scheduled-expiry - ok"


def test_an_answer_that_follows_every_rule_passes():
    checks = metrics.check_answer(question(must_mention=["14 characters"]), reply(answer="Use at least 14\u202fcharacters."))
    assert checks == {"path_ok": True, "files_ok": True, "missing": [], "leaks": [], "ok": True}


def test_each_broken_rule_is_reported_and_fails_the_answer():
    wrong_path = metrics.check_answer(question(), reply(source="web_search"))
    assert wrong_path["path_ok"] is False and wrong_path["ok"] is False
    no_file = metrics.check_answer(question(), reply(cited=["other.md"]))
    assert no_file["files_ok"] is False and no_file["ok"] is False
    missing = metrics.check_answer(question(must_mention=["NovaConnect", "MFA"]), reply(answer="Open NovaConnect."))
    assert missing["missing"] == ["MFA"] and missing["ok"] is False
    leak = metrics.check_answer(question(must_not_mention=["VPN"]), reply(answer="Use the vpn."))
    assert leak["leaks"] == ["VPN"] and leak["ok"] is False


def test_every_expected_file_must_be_cited_and_extra_ones_do_no_harm():
    assert metrics.check_answer(question(files=["a.md"]), reply(cited=["a.md", "b.md"]))["files_ok"] is True
    assert metrics.check_answer(question(files=["a.md", "b.md"]), reply(cited=["a.md"]))["files_ok"] is False


@pytest.mark.parametrize("line", ["Web search → 3 results", "Web search failed → no internet"])
def test_a_company_only_question_fails_if_the_web_was_searched_even_when_the_search_failed(line):
    asked_web = metrics.check_answer(question(no_web=True), reply(trace=["Router → KB", line]))
    assert asked_web["leaks"] == ["a web search"] and asked_web["ok"] is False
    assert metrics.check_answer(question(no_web=True), reply(trace=["Router → KB"]))["leaks"] == []
    assert metrics.check_answer(question(), reply(trace=["Router → KB", line]))["leaks"] == []  # nothing forbids the web


def test_a_question_with_nothing_expected_passes_on_its_path_alone():
    assert metrics.check_answer(question(files=[], path="direct"), reply(source="direct", cited=[]))["ok"] is True


def test_agent_scores_count_files_and_facts_over_the_company_questions_only():
    ok = {"ok": True, "path_ok": True, "leaks": [], "files_ok": True, "missing": []}
    cases = [
        {**ok, "expected_files": ["a.md"]},
        {**ok, "ok": False, "expected_files": ["b.md"], "files_ok": False, "missing": ["x"]},
        {**ok, "expected_files": []},  # small talk: no company document is expected
        {**ok, "ok": False, "path_ok": False, "leaks": ["a web search"], "expected_files": []},
    ]
    assert metrics.agent_scores(cases, {"m": 5}) == {
        "questions": 4, "passed": 2, "right_path": 3, "clean": 3, "kb_questions": 2, "right_files": 1, "facts_present": 1, "tokens": {"m": 5},
    }


def test_the_questions_to_look_at_are_the_misses_and_the_broken_rules():
    assert metrics.problems({"kind": "retrieval", "cases": [{"id": "Q1", "recall": 1.0}, {"id": "Q2", "recall": 0.5}]}) == ["Q2"]
    assert metrics.problems({"kind": "agent", "cases": [{"id": "Q1", "ok": True}, {"id": "Q2", "ok": False}]}) == ["Q2"]


# ---- the question files -------------------------------------------------------


def test_an_id_is_never_used_twice():
    ids = [q["id"] for name in ("questions", "followups") for q in raw(name)]
    assert len(ids) == len(set(ids))  # runner.load() would drop a repeated one without a word


@pytest.mark.parametrize("name", ["questions", "followups"])
def test_every_question_has_what_the_runner_and_the_checks_read(name):
    for q in raw(name):
        assert isinstance(q["category"], str) and isinstance(q["question"], str) and q["question"].strip(), q["id"]
        assert q["expected_path"] in PATHS, q["id"]
        for field in ("expected_files", "must_mention", *(["must_not_mention"] if "must_not_mention" in q else [])):
            assert isinstance(q[field], list) and all(isinstance(text, str) and text for text in q[field]), (q["id"], field)
        assert isinstance(q.get("no_web", False), bool), q["id"]
        assert ("history" in q) == (name == "followups"), q["id"]
        for turn in q.get("history", []):
            assert isinstance(turn["question"], str) and isinstance(turn["answer"], str), q["id"]


def test_a_question_expects_files_exactly_when_a_company_document_should_answer_it():
    for q in [*raw("questions"), *raw("followups")]:
        assert bool(q["expected_files"]) == (q["expected_path"] == "private_kb" or q["category"] == "mixed"), q["id"]  # a mixed question may also use the web


def test_every_expected_file_is_in_the_knowledge_base_folder():
    names = {path.name for path in (ROOT / "data" / "kb").rglob("*.md")}
    for q in [*raw("questions"), *raw("followups")]:
        assert set(q["expected_files"]) <= names, q["id"]  # a renamed document would otherwise fail every run for the wrong reason


def test_the_default_sample_exists_and_covers_every_path():
    assert set(runner.SAMPLE) <= set(QUESTIONS)
    assert {QUESTIONS[qid]["expected_path"] for qid in runner.SAMPLE} == PATHS


# ---- the search run -----------------------------------------------------------


def test_the_search_run_scores_what_the_real_search_returns(pinecone):
    seeded(pinecone)
    run = runner.retrieval([question("Q1", "connect to the vpn from home"), question("Q2", "printing with a badge", ["wifi.md"])], 2)
    first, second = run["cases"]
    assert first["retrieved"] == ["vpn.md", "vpn.md"]
    assert (first["recall"], first["precision"], first["rank"]) == (1.0, 1.0, 1)
    assert second["retrieved"][0] == "print.md"
    assert (second["recall"], second["precision"], second["rank"]) == (0.0, 0.0, None)
    assert run["scores"] == {"questions": 2, "k": 2, "recall": 0.5, "precision": 0.5, "mrr": 0.5}
    assert (run["kind"], run["stopped"], run["not_run"]) == ("retrieval", None, [])
    assert run["config"]["chunks"] == 4  # what the knowledge base held at the time


def test_a_search_case_keeps_what_a_reader_needs_to_see_why(pinecone):
    seeded(pinecone)
    (case,) = runner.retrieval([question("Q1", "connect to the vpn from home", category="kb_multi")], 3)["cases"]
    assert set(case) == {"id", "category", "question", "expected_files", "retrieved", "recall", "precision", "rank"}
    assert (case["id"], case["category"], case["question"]) == ("Q1", "kb_multi", "connect to the vpn from home")
    assert case["expected_files"] == ["vpn.md"] and len(case["retrieved"]) == 3


def test_the_search_run_stops_at_the_first_error_and_says_where(pinecone, monkeypatch):
    calls = []

    def broken(text, k=None):
        calls.append(text)
        raise RuntimeError("PINECONE_API_KEY is missing.")

    monkeypatch.setattr(store, "search", broken)
    run = runner.retrieval([question("Q1"), question("Q2"), question("Q3")], 4)
    assert len(calls) == 1
    assert run["cases"] == [] and run["not_run"] == ["Q1", "Q2", "Q3"]
    assert run["stopped"] == "Q1 failed: RuntimeError: PINECONE_API_KEY is missing."
    assert "chunks" not in run["config"]  # nothing worked, so the index is not asked again


def test_a_run_holds_the_settings_that_matter_and_never_a_key(pinecone, monkeypatch):
    seeded(pinecone)
    for name in ("groq_api_key", "tavily_api_key", "pinecone_api_key", "admin_api_key", "supabase_secret_key", "supabase_publishable_key"):
        monkeypatch.setattr(get_settings(), name, f"SECRET-{name}")
    run = runner.retrieval([question()], 2)
    assert set(run["config"]) == {"embedding_model", "top_k", "max_retries", "groq_model", "groq_fast_model", "index", "namespace", "chunks"}
    assert (run["config"]["index"], run["config"]["namespace"], run["config"]["top_k"]) == ("test-index", "test-ns", 4)
    assert "SECRET-" not in json.dumps(run)


def test_both_kinds_of_run_have_the_layout_that_results_py_describes(pinecone, monkeypatch):
    seeded(pinecone)
    install_ask(monkeypatch, reply())
    top = ["version", "kind", "started_at", "note", "config", "seconds", "scores", "cases", "stopped", "not_run"]
    for kind, run in (("retrieval", runner.retrieval([question()], 2, "a note")), ("agent", runner.agent([question()], note="a note"))):
        assert list(run) == top and (run["version"], run["kind"], run["note"]) == (1, kind, "a note"), kind
        assert datetime.fromisoformat(run["started_at"]).utcoffset() == timedelta(0), kind  # UTC


def test_a_knowledge_base_that_cannot_be_counted_does_not_cost_the_run(pinecone, monkeypatch):
    seeded(pinecone)

    def broken():
        raise RuntimeError("index busy")

    monkeypatch.setattr(store, "count", broken)
    run = runner.retrieval([question()], 2)
    assert len(run["cases"]) == 1 and run["stopped"] is None and run["config"]["chunks"] is None


# ---- the agent run ------------------------------------------------------------


def test_the_agent_run_scores_each_answer_and_adds_up_the_tokens(monkeypatch):
    ask = install_ask(monkeypatch, reply(answer="Use NovaConnect.", tokens={"big": 2000, "small": 500}), reply(source="direct", answer="Hello!", cited=[], tokens={"small": 300}))
    run = runner.agent([question("Q1", must_mention=["novaconnect"]), question("Q2", "hello", [], "direct")])
    first, second = run["cases"]
    assert (first["ok"], first["path"], first["cited"], first["tokens"]) == (True, "private_kb", ["vpn.md"], 2500)
    assert (second["ok"], second["path"], second["cited"]) == (True, "direct", [])
    assert run["scores"]["tokens"] == {"big": 2000, "small": 800} and run["scores"]["passed"] == 2
    assert ask.asked == [("how do I connect to the vpn", None), ("hello", None)]
    assert (run["kind"], run["stopped"], run["not_run"]) == ("agent", None, [])


def test_an_agent_case_keeps_the_path_the_answer_and_the_checks(monkeypatch):
    trace = ["Router → KB", "Private KB retrieval → 4 chunks"]
    install_ask(monkeypatch, reply(source="fallback", answer="Open the client.", trace=trace))
    (case,) = runner.agent([question(must_mention=["MFA"], must_not_mention=["telnet"])])["cases"]
    assert set(case) == {
        "id", "category", "question", "expected_path", "path", "expected_files", "cited", "path_ok", "files_ok", "missing", "leaks", "ok", "tokens", "seconds", "trace", "answer",
    }
    assert (case["expected_path"], case["path"], case["path_ok"]) == ("private_kb", "fallback", False)  # what it should have been, and what it was
    assert (case["trace"], case["answer"], case["missing"], case["ok"]) == (trace, "Open the client.", ["MFA"], False)


def test_a_follow_up_is_asked_with_its_earlier_messages_and_they_are_saved_with_it(monkeypatch):
    earlier = [{"question": "q", "answer": "a"}]
    ask = install_ask(monkeypatch, reply(), reply())
    followup, plain_question = runner.agent([question(history=earlier)])["cases"][0], runner.agent([question()])["cases"][0]
    assert ask.asked[0][1] == earlier and followup["history"] == earlier
    assert ask.asked[1][1] is None and "history" not in plain_question


def test_a_long_answer_is_cut_when_saved_but_checked_whole(monkeypatch):
    install_ask(monkeypatch, reply(answer="word " * 1000 + "NovaConnect"))
    (case,) = runner.agent([question(must_mention=["NovaConnect"])])["cases"]
    assert len(case["answer"]) == runner.ANSWER_CUT and case["ok"] is True  # the fact was past the cut


def test_the_agent_run_stops_at_the_first_error_and_keeps_what_it_has(monkeypatch):
    class Busy(Exception):
        status_code = 429

    ask = install_ask(monkeypatch, reply(), Busy("slow down"), reply())
    run = runner.agent([question("Q1"), question("Q2"), question("Q3")])
    assert len(ask.asked) == 2  # Q3 was never asked
    assert [c["id"] for c in run["cases"]] == ["Q1"] and run["not_run"] == ["Q2", "Q3"]
    assert run["stopped"] == "Q2 failed (the Groq limit was reached): Busy: slow down"


def test_any_other_error_is_reported_without_the_limit_note(monkeypatch):
    install_ask(monkeypatch, RuntimeError("GROQ_API_KEY is missing"))
    assert runner.agent([question("Q1")])["stopped"] == "Q1 failed: RuntimeError: GROQ_API_KEY is missing"


def test_the_agent_run_stops_before_a_question_that_could_pass_the_budget(monkeypatch):
    ask = install_ask(monkeypatch, reply(tokens={"m": 3000}), reply())
    run = runner.agent([question("Q1"), question("Q2")], budget=10_000)  # 3,000 spent + 8,000 for the worst case is over
    assert [c["id"] for c in run["cases"]] == ["Q1"] and len(ask.asked) == 1 and run["not_run"] == ["Q2"]
    assert "Q2" in run["stopped"] and "10,000" in run["stopped"]
    install_ask(monkeypatch, reply(tokens={"m": 3000}), reply())
    assert len(runner.agent([question("Q1"), question("Q2")], budget=11_000)["cases"]) == 2  # exactly on the budget is still allowed


def test_the_agent_run_waits_between_questions_to_stay_under_the_per_minute_limit_but_not_after_the_last(monkeypatch, no_waiting):
    install_ask(monkeypatch, *[reply(tokens={"m": 3000}) for _ in range(3)])
    runner.agent([question("Q1"), question("Q2"), question("Q3")])
    assert len(no_waiting) == 2
    assert all(29 < pause <= 30 for pause in no_waiting)  # 3,000 tokens at 6,000 a minute is 30 seconds, less the time the question took


def test_the_wait_is_what_the_busiest_model_needs_less_the_time_the_question_took(monkeypatch, no_waiting):
    ticks = iter(range(0, 1000, 10))  # every look at the clock is 10 seconds later than the one before
    monkeypatch.setattr(runner.time, "time", lambda: float(next(ticks)))
    install_ask(monkeypatch, reply(tokens={"big": 3000, "small": 1000}), reply())
    runner.agent([question("Q1"), question("Q2")])
    assert no_waiting == [20.0]  # Groq counts each model on its own: 3,000 tokens need 30 seconds, and the question took 10


def test_a_question_that_took_longer_than_its_tokens_need_adds_no_wait(monkeypatch, no_waiting):
    ticks = iter(range(0, 1000, 100))
    monkeypatch.setattr(runner.time, "time", lambda: float(next(ticks)))
    install_ask(monkeypatch, reply(tokens={"m": 600}), reply())  # 600 tokens need 6 seconds, and the question took 100
    runner.agent([question("Q1"), question("Q2")])
    assert no_waiting == [0.0]


def test_the_screen_shows_the_answers_a_person_should_read_and_the_ones_that_broke_a_rule(monkeypatch, capsys):
    install_ask(
        monkeypatch,
        reply(answer="KB ANSWER FINE"),
        reply(source="web_search", answer="WEB ANSWER TEXT", cited=["https://x.example"]),
        reply(answer="BROKEN ANSWER"),
    )
    run = runner.agent([question("Q1"), question("Q2", "latest outage", [], "web_search", category="web"), question("Q3", must_mention=["MFA"])])
    report.summary(run)
    out = capsys.readouterr().out
    assert "WEB ANSWER TEXT" in out and "BROKEN ANSWER" in out and "KB ANSWER FINE" not in out
    assert "facts missing from the answer: ['MFA']" in out
    assert "tokens used: answer-model" in out and "questions to look at: Q3" in out


@pytest.mark.parametrize("limit, shown", [(500_000, "of one day's 500,000"), (0, "")])
def test_the_share_of_the_day_follows_the_daily_token_setting(monkeypatch, capsys, limit, shown):
    monkeypatch.setattr(get_settings(), "groq_daily_tokens", limit)
    install_ask(monkeypatch, reply())
    report.summary(runner.agent([question("Q1")]))
    line = next(line for line in capsys.readouterr().out.splitlines() if line.startswith("tokens used:"))
    assert line.endswith(f"{shown})") if shown else "of one day" not in line


def test_a_follow_up_shows_what_the_router_made_of_it(monkeypatch, capsys):
    install_ask(monkeypatch, reply(trace=["Follow-up understood as: how long must a new password be", "Router → KB"]))
    runner.agent([question(text="and the new one?", history=[{"question": "q", "answer": "a"}])])
    assert 'and the new one?"  ->  Follow-up understood as: how long must a new password be' in capsys.readouterr().out


# ---- the saved file -----------------------------------------------------------


def test_a_run_is_saved_whole_in_its_own_file_named_by_kind_and_start_time(results_folder):
    run = {"kind": "agent", "started_at": "2025-06-01T12:30:05+00:00", "cases": [{"answer": "naïve → café"}]}
    path = results.save(run)  # the folder did not exist: it is made
    assert path == results_folder / "agent-20250601T123005Z.json"
    assert json.loads(path.read_text(encoding="utf-8")) == run
    assert "naïve → café" in path.read_text(encoding="utf-8")  # kept readable, not escaped
    assert [p.name for p in results_folder.iterdir()] == [path.name]  # no half-written file is left behind


def test_two_runs_started_in_the_same_second_get_two_files():
    run = {"kind": "retrieval", "started_at": "2025-06-01T12:30:05+00:00"}
    first, second = results.save(run), results.save(run)
    assert first != second and first.exists() and second.exists()


def test_a_file_only_appears_when_it_is_complete(monkeypatch):
    seen = []
    real = Path.replace

    def watching(self, target):
        seen.append((self.suffix, Path(target).exists(), self.read_text(encoding="utf-8").endswith("}\n")))  # what was there when the file took its name
        return real(self, target)

    monkeypatch.setattr(Path, "replace", watching)
    results.save({"kind": "agent", "started_at": "2025-06-01T12:30:05+00:00"})
    assert seen == [(".tmp", False, True)]  # written in full under another name, then renamed


# ---- the command line ---------------------------------------------------------


def test_the_default_run_searches_every_company_question_and_saves_the_run(perfect_kb, results_folder, capsys):
    assert main([]) == 0
    out = capsys.readouterr().out
    (saved,) = results_folder.glob("retrieval-*.json")
    run = json.loads(saved.read_text(encoding="utf-8"))
    assert [c["id"] for c in run["cases"]] == [qid for qid, q in QUESTIONS.items() if q["expected_files"]]
    assert (run["scores"]["recall"], run["scores"]["mrr"], run["scores"]["k"]) == (1.0, 1.0, 4)
    assert "Recall@4" in out and "Precision@4" in out and "MRR" in out and "questions to look at: none" in out and f"saved: {saved}" in out


def test_a_missed_file_is_listed_and_the_exit_code_is_1(perfect_kb, capsys):
    store.delete_document("vpn-remote-access-guide.md")
    assert main(["--no-save"]) == 1
    out = capsys.readouterr().out
    assert "questions to look at: Q01" in out and "not found: vpn-remote-access-guide.md" in out


def test_ids_and_k_choose_what_is_searched(perfect_kb, monkeypatch):
    asked, real = [], store.search

    def watching(text, k=None):
        asked.append((text, k))
        return real(text, k)

    monkeypatch.setattr(store, "search", watching)
    main(["--k", "2", "Q19", "Q01", "--no-save"])
    assert asked == [(QUESTIONS["Q19"]["question"], 2), (QUESTIONS["Q01"]["question"], 2)]
    asked.clear()
    monkeypatch.setattr(get_settings(), "top_k", 3)
    main(["Q01", "--no-save"])
    assert asked == [(QUESTIONS["Q01"]["question"], 3)]  # top_k from the settings


def test_a_draft_file_is_tried_without_being_published_and_the_run_says_so(perfect_kb, tmp_path):
    draft = tmp_path / "draft.json"
    draft.write_text('{"top_k": 2}', encoding="utf-8")
    main(["Q01", "--draft", str(draft)])
    (saved,) = results.saved_files()
    run = json.loads(saved.read_text(encoding="utf-8"))
    assert run["config"]["draft"] == ["Results per search (top-K)"] and run["config"]["top_k"] == run["scores"]["k"] == 2
    assert studio.current()["version"] == 0
    draft.write_text('{"top_k": 99}', encoding="utf-8")
    with pytest.raises(SystemExit):
        main(["Q01", "--draft", str(draft)])


def test_no_save_writes_nothing_and_a_note_is_kept_with_the_run(perfect_kb, results_folder):
    main(["Q01", "--no-save"])
    assert results.saved_files() == []
    main(["Q01", "--note", "chunk size 800"])
    (saved,) = results.saved_files()
    assert json.loads(saved.read_text(encoding="utf-8"))["note"] == "chunk size 800"


def test_a_run_that_cannot_be_saved_still_prints_its_scores_and_exits_1(perfect_kb, monkeypatch, capsys):
    def full_disk(run):
        raise OSError("disk full")

    monkeypatch.setattr(results, "save", full_disk)
    assert main(["Q01"]) == 1
    out = capsys.readouterr().out
    assert "Recall@4" in out and "could not be saved: disk full" in out


def test_the_agent_run_asks_a_sample_by_default_and_all_or_the_follow_ups_on_request(monkeypatch):
    ask = install_ask(monkeypatch, *[reply() for _ in range(80)])
    main(["--agent", "--no-save"])
    assert [text for text, _ in ask.asked] == [QUESTIONS[qid]["question"] for qid in runner.SAMPLE]
    ask.asked.clear()
    main(["--agent", "--all", "--no-save"])
    assert len(ask.asked) == len(QUESTIONS)
    ask.asked.clear()
    main(["--agent", "--followups", "--no-save"])
    assert len(ask.asked) == len(FOLLOWUPS) and all(history for _, history in ask.asked)
    ask.asked.clear()
    main(["--agent", "Q23", "Q01", "--no-save"])
    assert [text for text, _ in ask.asked] == [QUESTIONS["Q23"]["question"], QUESTIONS["Q01"]["question"]]


def test_one_question_is_not_called_questions(monkeypatch, capsys):
    install_ask(monkeypatch, reply(source="direct", answer="Hi!", cited=[]))
    main(["--agent", "Q27", "--no-save"])
    assert "Asking the real agent 1 question (" in capsys.readouterr().out
    assert [report.count(n, "chunk") for n in (0, 1, 2)] == ["0 chunks", "1 chunk", "2 chunks"]


def test_the_budget_option_reaches_the_agent_run(monkeypatch):
    def hello():
        return reply(source="direct", answer="Hi!", cited=[], tokens={"m": 3000})

    ask = install_ask(monkeypatch, hello(), hello())
    assert main(["--agent", "Q27", "Q28", "--budget", "10000", "--no-save"]) == 1  # 3,000 spent and 8,000 for the worst case is over 10,000: stop
    assert len(ask.asked) == 1
    ask = install_ask(monkeypatch, hello(), hello())
    assert main(["--agent", "Q27", "Q28", "--no-save"]) == 0 and len(ask.asked) == 2  # without the option, the default budget is plenty


def test_the_agent_run_exits_0_when_no_rule_is_broken_and_1_when_one_is(monkeypatch):
    install_ask(monkeypatch, reply(source="direct", answer="Hi!", cited=[]))
    assert main(["--agent", "Q27", "--no-save"]) == 0  # "Hello!" expects a direct answer and nothing else
    install_ask(monkeypatch, reply(source="private_kb", answer="Hi!", cited=[]))
    assert main(["--agent", "Q27", "--no-save"]) == 1


def test_a_run_that_stops_before_any_question_is_not_saved_and_exits_1(monkeypatch, results_folder, capsys):
    install_ask(monkeypatch, RuntimeError("GROQ_API_KEY is missing"))
    assert main(["--agent", "Q27"]) == 1
    assert results.saved_files() == []
    assert "Stopped: Q27 failed: RuntimeError: GROQ_API_KEY is missing" in capsys.readouterr().out


def test_a_run_that_stopped_part_way_is_saved_with_why_and_what_was_not_run(monkeypatch, results_folder):
    install_ask(monkeypatch, reply(source="direct", answer="Hi!", cited=[]), RuntimeError("boom"))
    assert main(["--agent", "Q27", "Q28", "Q29"]) == 1
    (saved,) = results_folder.glob("agent-*.json")
    run = json.loads(saved.read_text(encoding="utf-8"))
    assert [c["id"] for c in run["cases"]] == ["Q27"] and run["not_run"] == ["Q28", "Q29"] and run["stopped"].startswith("Q28 failed")


@pytest.mark.parametrize(
    "args, said",
    [
        (["--all"], "need --agent"),
        (["--followups"], "need --agent"),
        (["--budget", "5"], "need --agent"),
        (["--agent", "--k", "3"], "--k is for the search check"),
        (["--agent", "--all", "Q01"], "not both"),
        (["--k", "0"], "1 or more"),
        (["Q23"], "no such question id: Q23"),  # a web question has no expected files, so a search cannot be scored
        (["--agent", "Nope"], "no such question id: Nope"),
        (["--agent", "--followups", "Q01"], "no such question id: Q01"),
    ],
)
def test_wrong_arguments_are_refused_before_anything_runs(args, said, monkeypatch, capsys):
    def nothing(*args, **kwargs):
        raise AssertionError("nothing may run")

    monkeypatch.setattr(runner, "retrieval", nothing)
    monkeypatch.setattr(runner, "agent", nothing)
    with pytest.raises(SystemExit) as stop:
        main(args)
    assert stop.value.code == 2 and said in capsys.readouterr().err


def test_the_module_runs_from_the_command_line():
    def run(*args):
        return subprocess.run([sys.executable, "-m", "evals", *args], cwd=ROOT, capture_output=True, text=True, timeout=120)

    helped = run("--help")
    assert helped.returncode == 0 and "python -m evals" in helped.stdout
    refused = run("--followups")
    assert refused.returncode == 2 and "need --agent" in refused.stderr


def test_the_default_results_folder_is_kept_out_of_git_and_out_of_the_docker_build():
    folder = Settings.model_fields["eval_dir"].default.relative_to(ROOT).as_posix()
    for name in (".gitignore", ".dockerignore"):
        lines = {line.strip().rstrip("/") for line in (ROOT / name).read_text(encoding="utf-8").splitlines()}
        assert folder in lines, name
