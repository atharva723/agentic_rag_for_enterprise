"""The System Health page's data (app/control/system.py) and its route: are the services the assistant depends on working?

Everything runs against fakes on one fake network, so no test needs a key or the internet: Groq, Tavily and Supabase answer over a
MockTransport that tells them apart by host, and Pinecone is the in-memory fake from conftest. The checks run through the real code, so
what each service function returns and what the page is told are tested against each other."""
import contextlib
import json
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document

from app import audit
from app.config import get_settings
from app.control import system
from app.main import app
from app.rag import store
from app.supabase import client as supabase_client
from app.tools import web_search

from conftest import DIM, FakeApiError

client = TestClient(app)
ADMIN = {"X-Admin-Key": "admin-secret-value"}

# A different, recognisable value for every key. A test that finds one of them anywhere in an answer fails.
KEYS = {
    "groq_api_key": "gsk_GROQ_VALUE_1111",
    "pinecone_api_key": "pcsk_PINECONE_VALUE_2222",
    "tavily_api_key": "tvly-TAVILY_VALUE_3333",
    "supabase_publishable_key": "sb_publishable_PUBLISHABLE_VALUE_4444",
    "supabase_secret_key": "sb_secret_SECRET_VALUE_5555",
    "admin_api_key": "admin-secret-value",
}
ORDER = ["groq", "pinecone", "tavily", "supabase", "audit"]
HOST = {"groq": "api.groq.com", "tavily": "api.tavily.com", "supabase": "abc.supabase.co"}


def reply(status, body):
    return httpx.Response(status, content=body) if isinstance(body, bytes) else httpx.Response(status, json=body)


class Network:
    """Every service the checks call over HTTP, on one fake network. Set what each answers; `calls` lists every request made."""

    def __init__(self):
        self.calls, self.requests = [], []  # (method, host, path) and the requests themselves
        self.groq = (200, {"data": [{"id": "openai/gpt-oss-120b", "active": True}, {"id": "openai/gpt-oss-20b", "active": True}]})
        self.tavily = (200, {"key": {"usage": 3, "limit": None}, "account": {"current_plan": "Researcher", "plan_usage": 120, "plan_limit": 1000}})
        self.settings = (200, {"external": {"email": True}, "disable_signup": True, "mailer_autoconfirm": False})
        self.tables = (401, {"code": "42501", "message": "permission denied for table conversations"})
        self.errors = {}  # host -> an exception to raise instead of answering
        self.held = {}  # host -> an Event: the request waits for it, like a service that hangs
        self._lock = threading.Lock()

    def handle(self, request):
        host = request.url.host
        with self._lock:
            self.calls.append((request.method, host, request.url.path))
            self.requests.append(request)
        if host in self.held:
            self.held[host].wait(timeout=10)
        if host in self.errors:
            raise self.errors[host]
        if host == HOST["groq"]:
            return reply(*self.groq)
        if host == HOST["tavily"]:
            return reply(*self.tavily)
        if host == HOST["supabase"]:
            return reply(*(self.settings if request.url.path == "/auth/v1/settings" else self.tables))
        return httpx.Response(404)

    def count(self, service):
        return sum(1 for _, host, _ in self.calls if host == HOST[service])


@pytest.fixture(autouse=True)
def nothing_reaches_a_real_service(monkeypatch, tmp_path):
    """Every key is blanked and the audit file is a temp file, so a test that forgets to set up a fake cannot call a real service (a
    developer's .env holds real keys). Each test also starts with no kept answer."""
    settings = get_settings()
    for name in KEYS:
        monkeypatch.setattr(settings, name, "")
    monkeypatch.setattr(settings, "supabase_url", "")
    monkeypatch.setattr(settings, "admin_api_key", KEYS["admin_api_key"])
    monkeypatch.setattr(settings, "audit_db", tmp_path / "audit.db")
    system.forget()
    yield
    system.forget()


@pytest.fixture
def world(pinecone, monkeypatch):
    """Everything set up and working: every key, Groq, Tavily and Supabase on the fake network, and a Pinecone index with 3 chunks."""
    net, settings = Network(), get_settings()
    for name, value in KEYS.items():
        monkeypatch.setattr(settings, name, value)
    for name, value in {"supabase_url": "https://abc.supabase.co", "groq_model": "openai/gpt-oss-120b", "groq_fast_model": "openai/gpt-oss-20b"}.items():
        monkeypatch.setattr(settings, name, value)
    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: real_client(transport=httpx.MockTransport(net.handle), **kwargs))
    supabase_client._http.cache_clear()
    web_search._client.cache_clear()
    store.add_chunks([Document(page_content=text, metadata={"source": "a.md"}) for text in ("one", "two", "three")])
    pinecone.live.log.clear()
    yield net
    supabase_client._http.cache_clear()
    web_search._client.cache_clear()


def by_id(report):
    return {service["id"]: service for service in report["services"]}


def check(service):
    """One service's answer, from a fresh set of checks."""
    system.forget()
    return by_id(system.health())[service]


# ---- the checks together ---------------------------------------------------------------------------------------------------------


def test_when_everything_works_every_service_is_ok_and_the_checks_only_read(world, pinecone):
    report = system.health()
    assert [(s["id"], s["status"]) for s in report["services"]] == [(service, "ok") for service in ORDER]
    assert [s["short"] for s in report["services"]] == ["Groq", "Pinecone", "Tavily", "Supabase", "Audit log"]
    assert all(isinstance(s["ms"], int) and s["ms"] >= 0 and isinstance(s["notes"], list) and s["detail"] for s in report["services"])
    assert datetime.fromisoformat(report["checked_at"]).tzinfo is not None
    found = by_id(report)
    assert found["groq"]["detail"] == "The key works and both models are available." and found["groq"]["notes"] == ["answers: openai/gpt-oss-120b", "decisions: openai/gpt-oss-20b"]
    assert found["pinecone"]["detail"] == "The index is ready and holds 3 chunks."
    assert found["tavily"]["detail"] == "120 of 1,000 credits used this billing cycle." and found["tavily"]["notes"] == ["plan: Researcher"]
    assert found["supabase"]["detail"] == "The project answers, sign-in is on and the chat tables are in place."
    assert found["supabase"]["notes"] == ["sign-ups: closed", "email confirmation: on"]
    # exactly these calls, and every one only reads: nothing spends an AI token or a search credit, nothing is written or deleted
    assert sorted(world.calls) == sorted(
        [("GET", HOST["groq"], "/openai/v1/models"), ("GET", HOST["tavily"], "/usage"), ("GET", HOST["supabase"], "/auth/v1/settings"), ("GET", HOST["supabase"], "/rest/v1/conversations")]
    )
    assert pinecone.live.log == [] and pinecone.deleted == []


def test_the_checks_run_side_by_side_so_the_slowest_one_sets_the_time(world):
    gate = threading.Event()
    world.held[HOST["groq"]] = gate
    world.held[HOST["tavily"]] = gate
    answers = []
    runner = threading.Thread(target=lambda: answers.append(system.health()))
    runner.start()
    deadline = time.monotonic() + 5
    while world.count("groq") + world.count("tavily") < 2 and time.monotonic() < deadline:
        time.sleep(0.01)  # both calls are waiting at the same moment: they were started together, not one after the other
    assert world.count("groq") == 1 and world.count("tavily") == 1
    gate.set()
    runner.join(5)
    assert len(answers) == 1


@pytest.mark.parametrize(
    "service, break_it",
    [
        ("groq", lambda net, pc: setattr(net, "groq", (401, {"error": {"message": "Invalid API Key"}}))),
        ("pinecone", lambda net, pc: setattr(pc, "describe_error", FakeApiError(401))),
        ("tavily", lambda net, pc: setattr(net, "tavily", (500, {}))),
        ("supabase", lambda net, pc: net.errors.update({HOST["supabase"]: httpx.ConnectError("boom")})),
    ],
)
def test_one_service_failing_never_changes_what_the_others_say(world, pinecone, service, break_it):
    break_it(world, pinecone)
    found = by_id(system.health())
    assert found[service]["status"] == "bad"
    assert {name: s["status"] for name, s in found.items() if name != service} == {name: "ok" for name in ORDER if name != service}


def test_a_check_that_raises_is_a_problem_to_show_and_never_an_error_and_its_message_stays_out_of_the_log(world, monkeypatch, caplog):
    def boom():
        raise ZeroDivisionError(f"secret {KEYS['groq_api_key']}")

    monkeypatch.setattr(system, "CHECKS", tuple((a, b, c, boom if a == "tavily" else d) for a, b, c, d in system.CHECKS))
    found = by_id(system.health())
    assert found["tavily"]["status"] == "bad" and "ZeroDivisionError" in found["tavily"]["detail"] and "server log" in found["tavily"]["detail"]
    assert [found[name]["status"] for name in ORDER if name != "tavily"] == ["ok"] * 4
    assert "ZeroDivisionError" in caplog.text and "test_system.py" in caplog.text  # what kind, and where
    assert KEYS["groq_api_key"] not in caplog.text + json.dumps(found)  # but not its message, which could quote a key


@pytest.mark.parametrize("answer", [None, "fine", {"status": "great", "detail": "?"}, {"detail": "no status"}, []])
def test_a_check_that_answers_in_the_wrong_shape_is_reported_as_a_problem(world, monkeypatch, answer):
    monkeypatch.setattr(system, "CHECKS", tuple((a, b, c, (lambda: answer) if a == "groq" else d) for a, b, c, d in system.CHECKS))
    found = by_id(system.health())
    assert found["groq"]["status"] == "bad" and "did not expect" in found["groq"]["detail"] and found["groq"]["notes"] == []


def test_a_service_that_does_not_answer_in_time_is_reported_and_the_rest_still_arrive(world, monkeypatch):
    monkeypatch.setattr(system, "DEADLINE", 0.4)
    gate = threading.Event()
    world.held[HOST["groq"]] = gate
    try:
        began = time.monotonic()
        found = by_id(system.health())
        assert time.monotonic() - began < 3  # it did not wait for the service
        assert found["groq"]["status"] == "bad" and "No answer within 0.4 seconds" in found["groq"]["detail"] and found["groq"]["ms"] == 400
        assert [found[name]["status"] for name in ORDER if name != "groq"] == ["ok"] * 4
    finally:
        gate.set()  # let the stuck call end, so no thread outlives the test


def test_the_checks_run_in_daemon_threads_so_a_stuck_service_cannot_hold_up_stopping_the_server(world, monkeypatch):
    seen = []
    monkeypatch.setattr(system, "CHECKS", (("probe", "Probe", "Probe", lambda: seen.append((threading.current_thread().daemon, threading.current_thread().name)) or system._result("ok", "fine")),))
    system.health()
    assert seen == [(True, "health-probe")]


def test_checking_never_makes_the_audit_file_or_loads_the_embedding_model(world, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(store, "embed", lambda texts, **kw: asked.append(texts) or [[0.0] * DIM])  # loading the model would go through this
    system.health()
    assert asked == [] and not (tmp_path / "audit.db").exists()


def test_a_service_with_no_key_is_off_says_what_to_set_and_nothing_is_called(world, pinecone, monkeypatch):
    for name in ("groq_api_key", "pinecone_api_key", "tavily_api_key", "supabase_url"):
        monkeypatch.setattr(get_settings(), name, "")
    found = by_id(system.health())
    assert [found[name]["status"] for name in ORDER] == ["off", "off", "off", "off", "ok"]
    for name, setting in (("groq", "GROQ_API_KEY"), ("pinecone", "PINECONE_API_KEY"), ("tavily", "TAVILY_API_KEY"), ("supabase", "SUPABASE_URL")):
        assert setting in found[name]["detail"]
    assert world.calls == [] and pinecone.live.log == []


@pytest.mark.parametrize("healthy", [True, False])
def test_no_key_and_nothing_a_service_says_ever_reaches_the_answer(world, pinecone, healthy):
    """A service can echo the key it was sent, or send text meant for a web page. Only our own sentences may be shown."""
    if not healthy:
        echo = {"error": {"message": f"Invalid key {' '.join(KEYS.values())} <script>alert(1)</script> SERVICE_WORDS"}}
        world.groq, world.tavily, world.settings = (401, echo), (500, echo), (400, echo)
        pinecone.describe_error = FakeApiError(401, f"Invalid key {KEYS['pinecone_api_key']} SERVICE_WORDS")
    text = json.dumps(system.health())
    assert not [name for name, value in KEYS.items() if value in text]
    assert "SERVICE_WORDS" not in text and "<script>" not in text


# ---- Groq ------------------------------------------------------------------------------------------------------------------------


def test_the_groq_key_goes_in_a_header_and_the_call_is_only_the_list_of_models(world):
    check("groq")
    (request,) = [r for r in world.requests if r.url.host == HOST["groq"]]
    assert request.method == "GET" and str(request.url) == system.GROQ_MODELS and request.content == b""  # no prompt: no tokens
    assert request.headers["Authorization"] == f"Bearer {KEYS['groq_api_key']}" and KEYS["groq_api_key"] not in str(request.url)


@pytest.mark.parametrize(
    "status, expected, words",
    [
        (401, "bad", "refused the API key. Check GROQ_API_KEY"),
        (403, "bad", "refused the API key"),
        (429, "warn", "limiting requests"),
        (500, "bad", "problem on its side \\(HTTP 500\\)"),
        (404, "bad", "rejected the check \\(HTTP 404\\)"),
    ],
)
def test_groq_errors_are_said_in_plain_words(world, status, expected, words):
    world.groq = (status, {"error": {"message": "anything"}})
    service = check("groq")
    assert service["status"] == expected and re.search(words, service["detail"])


def test_a_model_the_key_cannot_use_is_a_problem_that_names_the_setting(world, monkeypatch):
    monkeypatch.setattr(get_settings(), "groq_model", "openai/gpt-oss-999b")
    service = check("groq")
    assert service["status"] == "bad" and "openai/gpt-oss-999b (set by GROQ_MODEL)" in service["detail"] and "GROQ_FAST_MODEL" not in service["detail"]


def test_a_listed_model_that_is_not_active_counts_as_missing(world):
    world.groq = (200, {"data": [{"id": "openai/gpt-oss-120b", "active": True}, {"id": "openai/gpt-oss-20b", "active": False}]})
    service = check("groq")
    assert service["status"] == "bad" and "(set by GROQ_FAST_MODEL)" in service["detail"]


def test_one_model_for_both_jobs_is_said_once_and_a_missing_one_is_named_once(world, monkeypatch):
    monkeypatch.setattr(get_settings(), "groq_fast_model", "openai/gpt-oss-120b")
    assert check("groq")["detail"] == "The key works and the model is available."
    world.groq = (200, {"data": []})
    detail = check("groq")["detail"]
    assert detail.count("openai/gpt-oss-120b") == 2 and "or" in detail  # named for each setting that uses it


@pytest.mark.parametrize("body", [b"<html>maintenance</html>", {"data": "x"}, {}, [1, 2], {"data": [{"no_id": True}]}])
def test_a_groq_reply_that_cannot_be_read_is_a_problem(world, body):
    world.groq = (200, body)
    service = check("groq")
    assert service["status"] == "bad" and "could not be read" in service["detail"]


@pytest.mark.parametrize("problem", [httpx.ConnectError("no internet"), httpx.ReadTimeout("too slow")])
def test_no_internet_for_groq_is_a_plain_problem(world, problem):
    world.errors[HOST["groq"]] = problem
    service = check("groq")
    assert service["status"] == "bad" and f"could not be reached ({type(problem).__name__})" in service["detail"]


# ---- Pinecone --------------------------------------------------------------------------------------------------------------------


def test_the_embedding_model_not_being_loaded_yet_is_a_note_and_not_a_problem(world):
    service = check("pinecone")
    assert service["status"] == "ok" and service["notes"] == ["index test-index", "namespace test-ns", f"{DIM} numbers per vector", "embedding model not loaded yet (it loads in the background after a start)"]


def test_a_loaded_model_that_matches_the_index_is_ok_and_one_that_does_not_is_a_problem(world, pinecone, monkeypatch):
    monkeypatch.setattr(store, "model_loaded", lambda: True)
    service = check("pinecone")
    assert service["status"] == "ok" and service["notes"][-1] == "embedding model loaded"
    pinecone.dimension = 999  # an index made for another model
    service = check("pinecone")
    assert service["status"] == "bad" and f"999-number vectors but the embedding model makes {DIM}-number ones" in service["detail"] and "PINECONE_INDEX_NAME" in service["detail"]


def test_an_index_that_is_not_ready_is_a_warning_and_its_state_is_shown_only_if_it_is_a_plain_word(world, pinecone):
    pinecone.ready, pinecone.state = False, "Initializing"
    service = check("pinecone")
    assert service["status"] == "warn" and "not ready yet (state: Initializing)" in service["detail"]
    pinecone.state = "<script>alert(1)</script>"
    service = check("pinecone")
    assert "state: unknown" in service["detail"] and "<script>" not in json.dumps(service)


def test_an_empty_namespace_is_a_warning_that_says_how_to_fill_it(world, pinecone):
    pinecone.live.data.clear()
    service = check("pinecone")
    assert service["status"] == "warn" and "'test-ns' is empty" in service["detail"] and "python -m app.rag.ingest" in service["detail"]


def test_a_missing_index_is_a_problem_in_plain_words_and_nothing_is_created(world, pinecone):
    pinecone.live = None
    created = list(pinecone.created)
    service = check("pinecone")
    assert service["status"] == "bad" and "'test-index' does not exist yet" in service["detail"] and "python -m app.rag.ingest" in service["detail"]
    assert pinecone.created == created


@pytest.mark.parametrize("code, expected, words", [(401, "bad", "refused the API key. Check PINECONE_API_KEY"), (403, "bad", "refused the API key"), (429, "warn", "limiting requests"), (503, "bad", "HTTP 503")])
def test_pinecone_errors_are_said_in_plain_words_from_their_status(world, pinecone, code, expected, words):
    pinecone.describe_error = FakeApiError(code, f"secret {KEYS['pinecone_api_key']}")
    service = check("pinecone")
    assert service["status"] == expected and words in service["detail"] and KEYS["pinecone_api_key"] not in service["detail"]


def test_pinecones_network_errors_are_recognised_even_when_wrapped_in_its_own_types(world, pinecone):
    class SdkConnectionError(Exception):
        """Like Pinecone's own: it is not an httpx error, but its cause is."""

    error = SdkConnectionError("wrapped")
    error.__cause__ = httpx.ConnectError("down")
    pinecone.describe_error = error
    service = check("pinecone")
    assert service["status"] == "bad" and "could not be reached (SdkConnectionError)" in service["detail"]


def test_an_error_nobody_expected_is_a_plain_problem_that_names_only_its_type(world, pinecone, caplog):
    pinecone.describe_error = TypeError(f"secret {KEYS['pinecone_api_key']}")
    service = check("pinecone")
    assert service["status"] == "bad" and "did not expect (TypeError). See the server log." in service["detail"]
    assert "TypeError" in caplog.text and KEYS["pinecone_api_key"] not in caplog.text + json.dumps(service)


# ---- Tavily ----------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "plan, expected, words",
    [
        ({"plan_usage": 0, "plan_limit": 1000}, "ok", "0 of 1,000 credits used this billing cycle."),
        ({"plan_usage": 799, "plan_limit": 1000}, "ok", "799 of 1,000"),
        ({"plan_usage": 800, "plan_limit": 1000}, "warn", "800 of 1,000 credits used this billing cycle. Running low."),
        ({"plan_usage": 999, "plan_limit": 1000}, "warn", "Running low"),
        ({"plan_usage": 1000, "plan_limit": 1000}, "bad", "All 1,000 credits of the plan are used"),
        ({"plan_usage": 1500, "plan_limit": 1000}, "bad", "All 1,000 credits"),
        ({"plan_usage": 0, "plan_limit": 0}, "bad", "All 0 credits"),
        ({"plan_usage": 12, "plan_limit": None}, "ok", "12 credits used this billing cycle (no limit is set)."),
        ({"plan_usage": 1, "plan_limit": None}, "ok", "1 credit used"),
    ],
)
def test_tavily_credits_are_ok_running_low_or_used_up(world, plan, expected, words):
    world.tavily = (200, {"account": {"current_plan": "Researcher", **plan}})
    service = check("tavily")
    assert service["status"] == expected and words in service["detail"]


@pytest.mark.parametrize("status, words", [(401, "Check TAVILY_API_KEY"), (500, "problem on its side")])
def test_tavily_errors_use_the_message_the_search_code_already_has(world, status, words):
    world.tavily = (status, {"detail": KEYS["tavily_api_key"]})
    service = check("tavily")
    assert service["status"] == "bad" and words in service["detail"] and KEYS["tavily_api_key"] not in service["detail"]


def test_a_429_from_the_usage_page_is_a_warning_that_says_web_searches_are_not_affected(world):
    world.tavily = (429, {"detail": KEYS["tavily_api_key"]})
    service = check("tavily")
    assert service["status"] == "warn" and "10 times in 10 minutes" in service["detail"] and "Web searches are not affected" in service["detail"]
    assert "too many searches" not in service["detail"]  # that is the wording for a search, and this was not one
    assert KEYS["tavily_api_key"] not in json.dumps(service)


def test_a_tavily_reply_that_cannot_be_read_or_no_internet_is_a_plain_problem(world):
    world.tavily = (200, b"<html>")
    assert "could not be read" in check("tavily")["detail"]
    world.errors[HOST["tavily"]] = httpx.ConnectError("no internet")
    assert "could not be reached" in check("tavily")["detail"]


def test_tavily_uses_one_get_and_never_a_search(world):
    check("tavily")
    assert [(r.method, r.url.path) for r in world.requests if r.url.host == HOST["tavily"]] == [("GET", "/usage")]


def test_tavilys_usage_page_is_read_once_in_five_minutes_however_often_the_pages_ask(world, clock, monkeypatch):
    """Tavily lets it be read 10 times in 10 minutes, and every page of the portal asks for the health. Found with the real service:
    a few page loads in a few minutes made it answer 429."""
    monkeypatch.setattr(system, "_clock", clock)
    for _ in range(10):  # the 30 second answer has run out each time
        system.health()
        clock.now += 31
    assert (world.count("tavily"), world.count("groq")) == (1, 10)
    system.health()  # 310 seconds after the first
    assert (world.count("tavily"), world.count("groq")) == (2, 11)


def test_an_error_tavily_answered_is_kept_like_any_answer(world, clock, monkeypatch):
    """Asked again every half minute, a refused key would use up the 10 reads and then show the limit instead of the real problem."""
    monkeypatch.setattr(system, "_clock", clock)
    world.tavily = (401, {})
    assert by_id(system.health())["tavily"]["status"] == "bad"
    world.tavily = (200, {"account": {"plan_usage": 1, "plan_limit": 10}})  # put right on Tavily's side
    clock.now += 31
    assert by_id(system.health())["tavily"]["status"] == "bad" and world.count("tavily") == 1
    clock.now += 300
    assert by_id(system.health())["tavily"]["status"] == "ok" and world.count("tavily") == 2


def test_no_answer_from_tavily_at_all_is_asked_again_next_time(world, clock, monkeypatch):
    monkeypatch.setattr(system, "_clock", clock)
    world.errors[HOST["tavily"]] = httpx.ConnectError("no internet")
    assert "could not be reached" in by_id(system.health())["tavily"]["detail"]
    del world.errors[HOST["tavily"]]
    clock.now += 31
    assert by_id(system.health())["tavily"]["status"] == "ok" and world.count("tavily") == 2


def test_an_answer_of_tavily_over_a_minute_old_says_how_old_it_is_and_the_kept_answer_is_not_changed(world, clock, monkeypatch):
    monkeypatch.setattr(system, "_clock", clock)
    start, seen = clock.now, {}
    for seconds in (0, 31, 61, 121, 241, 299):
        clock.now = start + seconds
        seen[seconds] = by_id(system.health())["tavily"]["notes"]
    plan = "plan: Researcher"
    assert seen == {
        0: [plan], 31: [plan],  # under a minute: nothing to say
        61: [plan, "answer from 1 minute ago"], 121: [plan, "answer from 2 minutes ago"], 241: [plan, "answer from 4 minutes ago"], 299: [plan, "answer from 4 minutes ago"],
    }
    assert world.count("tavily") == 1


# ---- Supabase --------------------------------------------------------------------------------------------------------------------


def test_what_the_project_says_about_sign_ups_and_email_confirmation_is_shown(world):
    world.settings = (200, {"external": {"email": True}, "disable_signup": True, "mailer_autoconfirm": True})
    service = check("supabase")
    assert service["status"] == "ok" and service["notes"] == ["sign-ups: closed", "email confirmation: off"]


def test_open_sign_ups_are_a_warning_because_anyone_could_make_an_account(world):
    world.settings = (200, {"external": {"email": True}, "disable_signup": False, "mailer_autoconfirm": False})
    service = check("supabase")
    assert service["status"] == "warn" and "anyone can create an account" in service["detail"] and service["notes"][0] == "sign-ups: open"


@pytest.mark.parametrize(
    "settings, tables, expected, words",
    [
        ((200, {"external": {"email": False}}), (401, {}), "bad", "Email sign-in is switched off"),
        ((200, {"external": {"email": True}}), (404, {}), "bad", "chat tables are missing. Run supabase/schema.sql"),
        ((200, {"external": {"email": True}}), (200, [{"id": "a-chat"}]), "bad", "can be read by someone who is not signed in"),  # a real security problem
        ((200, {"external": {"email": True}}), (500, {}), "warn", "chat tables could not be checked"),
        ((401, {}), (401, {}), "bad", "refused the publishable key. Check SUPABASE_PUBLISHABLE_KEY"),
        ((503, {}), (401, {}), "bad", "problem on its side (HTTP 503)"),
        ((200, b"<html>"), (401, {}), "bad", "could not be read"),
    ],
)
def test_supabase_problems_are_said_in_plain_words(world, settings, tables, expected, words):
    world.settings, world.tables = settings, tables
    service = check("supabase")
    assert service["status"] == expected and words in service["detail"]


def test_an_unreachable_project_says_so_and_mentions_that_a_free_project_can_be_paused(world):
    world.errors[HOST["supabase"]] = httpx.ConnectError("no internet")
    service = check("supabase")
    assert service["status"] == "bad" and "could not be reached (ConnectError)" in service["detail"] and "pauses after a week" in service["detail"]
    world.errors.clear()
    world.settings = (503, {})
    assert "pauses" not in check("supabase")["detail"]  # a server error is not a paused project


def test_a_secret_key_in_the_publishable_slot_is_a_problem_and_no_call_is_made(world, monkeypatch):
    monkeypatch.setattr(get_settings(), "supabase_publishable_key", "sb_secret_pasted_in_the_wrong_place")
    service = check("supabase")
    assert service["status"] == "bad" and "holds a secret key" in service["detail"]
    assert world.count("supabase") == 0 and "sb_secret_pasted" not in json.dumps(service)


# ---- the audit log ---------------------------------------------------------------------------------------------------------------


def test_with_no_audit_file_yet_it_is_ok_and_no_file_is_made(world, tmp_path):
    service = check("audit")
    assert service["status"] == "ok" and service["notes"] == ["0 questions and 0 uploads saved here"]
    assert "switched off (AUDIT_SYNC)" in service["detail"] and not (tmp_path / "audit.db").exists()


def test_a_copy_that_is_on_in_the_settings_but_cannot_run_is_a_warning(world, monkeypatch):
    monkeypatch.setattr(get_settings(), "audit_sync", True)
    monkeypatch.setattr(get_settings(), "supabase_secret_key", "")
    service = check("audit")
    assert service["status"] == "warn" and "needs accounts and SUPABASE_SECRET_KEY" in service["detail"]


def test_a_copy_that_works_says_how_many_records_are_waiting(world, monkeypatch):
    monkeypatch.setattr(get_settings(), "audit_sync", True)
    assert "Nothing is waiting" in check("audit")["detail"]
    audit.write_audit("one", "direct", [])
    audit.write_audit("two", "direct", [])
    audit.write_ingest("a.md", "ok")
    service = check("audit")
    assert service["status"] == "ok" and "3 records waiting to be copied" in service["detail"] and service["notes"] == ["2 questions and 1 upload saved here"]


def test_a_paused_copy_or_a_refused_record_is_a_warning_and_the_records_are_still_safe(world, monkeypatch):
    monkeypatch.setattr(get_settings(), "audit_sync", True)
    monkeypatch.setitem(audit._state, "problem", "the audit tables are missing in Supabase. Run supabase/audit_schema.sql in the SQL editor")
    service = check("audit")
    assert service["status"] == "warn" and "safe in this server's file" in service["detail"] and "audit_schema.sql" in service["detail"]
    monkeypatch.setitem(audit._state, "problem", None)
    audit.write_audit("refused one", "direct", [])
    with contextlib.closing(audit.connect()) as con, con:
        con.execute("UPDATE query_audit SET ship_error = 'refused'")
    service = check("audit")
    assert service["status"] == "warn" and "1 record refused by Supabase" in service["detail"]


def test_an_audit_file_that_cannot_be_read_is_a_problem_to_show(world, monkeypatch):
    def locked():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(system.runs, "log_facts", locked)
    service = check("audit")
    assert service["status"] == "bad" and "OperationalError" in service["detail"]


# ---- keeping the answer ---------------------------------------------------------------------------------------------------------


def test_an_answer_is_kept_for_thirty_seconds_and_then_checked_again(world, clock, monkeypatch):
    monkeypatch.setattr(system, "_clock", clock)
    first = system.health()
    made = len(world.calls)
    clock.now += 29
    assert system.health() is first and len(world.calls) == made  # no call to any service
    clock.now += 2  # 31 seconds after the first
    second = system.health()
    assert second is not first and len(world.calls) == 2 * made - 1  # every service is asked again, except Tavily (kept for 5 minutes: see below)


def test_refresh_checks_again_but_never_more_often_than_every_five_seconds(world, clock, monkeypatch):
    monkeypatch.setattr(system, "_clock", clock)
    first = system.health()
    clock.now += 4
    assert system.health(fresh=True) is first  # too soon: a page that asks in a loop cannot make us call the services all the time
    clock.now += 2  # 6 seconds
    again = system.health(fresh=True)
    assert again is not first
    clock.now += 10  # only 10 seconds after that: an ordinary call still gets the kept answer
    assert system.health() is again


def test_several_visitors_at_once_cause_only_one_set_of_checks(world):
    gate = threading.Event()
    world.held[HOST["groq"]] = gate
    answers = []
    visitors = [threading.Thread(target=lambda: answers.append(system.health())) for _ in range(4)]
    for visitor in visitors:
        visitor.start()
    time.sleep(0.3)  # one visitor is checking and the other three are waiting for it
    gate.set()
    for visitor in visitors:
        visitor.join(5)
    assert len(answers) == 4 and all(answer is answers[0] for answer in answers)
    assert world.count("groq") == 1


# ---- what the report holds --------------------------------------------------------------------------------------------------------


def test_the_report_holds_exactly_what_the_page_shows_and_says_when_the_server_began(world):
    """The System Health page covers whether the services work. It does not list settings, models, limits or keys."""
    report = system.health()
    assert set(report) == {"checked_at", "started_at", "services"}
    started = datetime.fromisoformat(report["started_at"])
    assert started == system.STARTED_AT and started.tzinfo is not None and started <= datetime.now(timezone.utc)
    assert not hasattr(system, "config")


# ---- the routes -------------------------------------------------------------------------------------------------------------------

ROUTES = ["/api/staff/health"]


@pytest.mark.parametrize("path", ROUTES)
def test_the_system_routes_need_the_admin_key_and_a_refused_call_makes_no_service_call(world, path):
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"X-Admin-Key": "wrong"}).status_code == 401
    assert client.get(path, headers={"Authorization": "Bearer a-real-looking-login-token"}).status_code == 401  # being signed in is not enough
    assert world.calls == []


@pytest.mark.parametrize("path", ROUTES)
def test_the_system_routes_are_off_when_no_admin_key_is_set_and_say_so(world, path, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_api_key", "")
    for headers in ({}, {"X-Admin-Key": ""}, {"X-Admin-Key": "anything"}):  # an empty key must never match an empty header
        res = client.get(path, headers=headers)
        assert res.status_code == 403 and "ADMIN_API_KEY" in res.json()["detail"]
    assert world.calls == []


def test_the_route_serves_the_health_and_no_settings_are_served(world):
    health = client.get("/api/staff/health", headers=ADMIN)
    assert health.status_code == 200 and [s["id"] for s in health.json()["services"]] == ORDER
    assert not [value for value in KEYS.values() if value in health.text]
    assert client.get("/api/staff/config", headers=ADMIN).status_code == 404  # how the app is set up is not part of the portal


def test_fresh_is_true_or_false_and_anything_else_is_refused_before_any_check(world):
    assert client.get("/api/staff/health?fresh=true", headers=ADMIN).status_code == 200
    assert client.get("/api/staff/health?fresh=0", headers=ADMIN).status_code == 200
    system.forget()
    world.calls.clear()
    assert client.get("/api/staff/health?fresh=maybe", headers=ADMIN).status_code == 422
    assert world.calls == []
