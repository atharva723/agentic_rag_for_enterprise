"""The settings published on the Agent Studio page (app/studio.py): what is refused, what the agent then uses, and going back."""
import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document
from langchain_core.runnables import RunnableLambda

from app import audit, studio
from app.agent import llm, prompts
from app.agent.graph import ask
from app.agent.nodes import answerer
from app.agent.state import EvidenceGrade, RouteDecision
from app.config import get_settings
from app.control import runs
from app.main import app
from app.rag import store

SMALL_TALK = RouteDecision(route="direct", query="hi", also="", public=False, also_public=False)
BRIEF = prompts.DIRECT.replace("friendly", "very brief")


def test_with_nothing_published_the_code_decides_and_no_file_is_made():
    assert studio.current() == {"version": 0, **studio.defaults()} and studio.history() == []
    assert not get_settings().studio_db.exists()


def test_the_next_question_uses_what_was_published_and_its_record_says_which_version(fake_llm):
    assert studio.publish(0, {"DIRECT": BRIEF}) == 1
    fake_llm.decisions[RouteDecision] = [SMALL_TALK]
    run = audit.Run("hi")
    run.finish(ask("hi"), 5)
    assert "very brief" in fake_llm.prompts[-1]
    assert runs.execution(1)["config_version"] == 1


def test_a_question_that_fails_says_which_version_it_ran_too():
    studio.publish(0, {"max_retries": 2})
    audit.Run("q").fail("error", ValueError("boom"))
    assert runs.execution(1)["config_version"] == 2 - 1


def test_a_question_keeps_its_settings_even_if_someone_publishes_while_it_runs(fake_llm, monkeypatch):
    def publish_meanwhile(schema, prompt, default, fast=True):
        studio.publish(0, {"DIRECT": BRIEF})
        return SMALL_TALK

    monkeypatch.setattr(llm, "decide", publish_meanwhile)
    ask("hi")
    assert "very brief" not in fake_llm.prompts[-1] and studio.current()["version"] == 1


def test_the_model_of_a_step_and_the_results_per_search_are_the_published_ones(fake_llm, pinecone):
    store.add_chunks([Document(page_content=f"vpn note {n}", metadata={"source": f"{n}.md"}) for n in range(5)])
    studio.publish(0, {"model:generate_answer": "fast", "top_k": 2})
    answerer.generate_answer({"question": "vpn", "source_used": "private_kb", "docs": []})
    assert fake_llm.models == ["fast"] and len(store.search("vpn")) == 2


@pytest.mark.parametrize(
    "name, value, why",
    [
        ("ANSWER", prompts.ANSWER.replace("Never add facts, names, numbers or links that are not in the evidence.", ""), "lost the safety line"),
        ("ANSWER", prompts.ANSWER.replace("{evidence}", ""), "lost the blank {evidence}"),
        ("ANSWER", prompts.ANSWER + " {secret}", "cannot fill the blank {secret}"),
        ("ANSWER", prompts.ANSWER + " {", "not one of its blanks"),
        ("ANSWER", prompts.ANSWER.replace("{question}", "{question.__class__}"), "not one of its blanks"),
        ("DIRECT", "   ", "cannot be empty"),
        ("DIRECT", prompts.DIRECT + "x" * studio.MAX_PROMPT, "longer than"),
        ("model:generate_answer", "gpt-9", "one of the two models"),
        ("top_k", 0, "from 1 to 10"),
        ("top_k", True, "from 1 to 10"),
        ("fallback_model", "yes", "on or off"),
        ("groq_api_key", "x", "not a setting"),
    ],
)
def test_a_change_that_could_break_or_unguard_the_agent_is_refused_and_nothing_is_saved(name, value, why):
    with pytest.raises(ValueError) as refused:
        studio.publish(0, {"top_k": 3, name: value} if name != "top_k" else {name: value})
    assert why in str(refused.value) and studio.current()["version"] == 0


def test_a_rule_that_is_joined_to_another_prompt_keeps_its_space_and_line_end():
    studio.publish(0, {"WEB_RULE": "- Be careful. Today is {today}.", "KB_GRADER_RULE": "Also weak when unsure."})
    live = studio.current()
    assert live["WEB_RULE"].endswith(".\n") and live["KB_GRADER_RULE"] == " Also weak when unsure."


def test_an_old_version_can_be_made_live_again_and_the_history_says_what_changed():
    studio.publish(0, {"top_k": 6})
    studio.publish(1, {"DIRECT": BRIEF, "fallback_model": True})
    assert studio.restore(2, 0) == 3 and studio.current()["DIRECT"] == prompts.DIRECT and studio.current()["top_k"] == 4
    assert studio.restore(3, 2) == 4 and (studio.current()["top_k"], studio.current()["fallback_model"]) == (6, True)

    newest, *_, second, first = studio.history()
    assert [entry["version"] for entry in (newest, second, first)] == [4, 2, 1]
    assert first["changes"] == [{"label": "Results per search (top-K)", "diff": ["@@ -1 +1 @@", "-4", "+6"]}]
    assert {change["label"] for change in second["changes"]} == {"Prompt: reply in chat", "Use the other model when one is over its limit"}
    with pytest.raises(LookupError):
        studio.restore(4, 99)


def test_a_draft_is_checked_like_a_publish_and_not_saved(fake_llm):
    assert studio.draft(0, {"top_k": 6}) == {"top_k": 6}
    for base, changes, refusal in ((0, {"top_k": 4}, ValueError), (1, {"top_k": 6}, studio.Conflict), (0, {"DIRECT": "hi"}, ValueError)):
        with pytest.raises(refusal):
            studio.draft(base, changes)
    fake_llm.decisions[RouteDecision] = [SMALL_TALK]
    with studio.pinned(DIRECT=BRIEF):  # as an evaluation tries a draft: each question inside keeps it
        ask("hi")
    assert "very brief" in fake_llm.prompts[-1] and studio.current()["version"] == 0 and not get_settings().studio_db.exists()


def test_two_people_cannot_publish_over_each_other():
    studio.publish(0, {"top_k": 5})
    with pytest.raises(studio.Conflict):
        studio.publish(0, {"max_retries": 2})
    with pytest.raises(ValueError, match="Nothing is different"):
        studio.publish(1, {"top_k": 5})


def test_a_published_prompt_is_dropped_once_the_code_asks_more_of_it(monkeypatch):
    studio.publish(0, {"DIRECT": BRIEF, "top_k": 2})
    monkeypatch.setattr(prompts, "DIRECT", prompts.DIRECT + " Today is {today}.")  # a later update of the code added a blank
    assert studio.current()["DIRECT"] == prompts.DIRECT and studio.current()["top_k"] == 2


def test_a_damaged_versions_file_means_the_code_decides():
    studio.publish(0, {"top_k": 2})
    get_settings().studio_db.write_bytes(b"not a database")
    assert studio.current() == {"version": 0, **studio.defaults()}


@pytest.mark.parametrize("switched_on", [False, True])
def test_a_model_over_its_limit_hands_over_to_the_other_one_only_when_switched_on(monkeypatch, switched_on):
    from groq import RateLimitError

    def over_limit(_):
        response = httpx.Response(429, request=httpx.Request("POST", "https://api.groq.com"))
        raise RateLimitError("over the limit", response=response, body=None)

    class Model:
        def __init__(self, fast):
            self.reply = (lambda _: EvidenceGrade(grade="good")) if fast else over_limit

        def with_structured_output(self, *_, **__):
            return RunnableLambda(self.reply)

    monkeypatch.setattr(llm, "get_llm", lambda fast=False: Model(fast))
    if not switched_on:
        with pytest.raises(RateLimitError):
            llm.decide(EvidenceGrade, "p", EvidenceGrade(grade="weak"), fast=False)
        return
    studio.publish(0, {"fallback_model": True})
    assert llm.decide(EvidenceGrade, "p", EvidenceGrade(grade="weak"), fast=False).grade == "good"
    with studio.pinned(fallback_model=False), pytest.raises(RateLimitError):  # as the AI judge asks
        llm.decide(EvidenceGrade, "p", EvidenceGrade(grade="weak"), fast=False)


def test_publishing_and_going_back_need_the_admin_key_and_say_why_in_plain_words(monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_api_key", "secret")
    client, key = TestClient(app), {"X-Admin-Key": "secret"}
    publish, restore = "/api/staff/agent/publish", "/api/staff/agent/restore"
    assert client.post(publish, json={"base": 0, "changes": {"top_k": 3}}).status_code == 401
    assert client.post(restore, json={"base": 0, "version": 0}).status_code == 401
    assert studio.current()["version"] == 0

    assert client.post(publish, json={"base": 0, "changes": {"top_k": 3}}, headers=key).json() == {"version": 1}
    stale = client.post(publish, json={"base": 0, "changes": {"top_k": 2}}, headers=key)
    assert stale.status_code == 409 and "Refresh" in stale.json()["detail"]
    refused = client.post(publish, json={"base": 1, "changes": {"top_k": 99}}, headers=key)
    assert refused.status_code == 422 and refused.json()["detail"] == "Results per search (top-K) must be a whole number from 1 to 10"
    assert client.post(restore, json={"base": 1, "version": 7}, headers=key).status_code == 404
    assert client.post(restore, json={"base": 1, "version": 0}, headers=key).json() == {"version": 2}
