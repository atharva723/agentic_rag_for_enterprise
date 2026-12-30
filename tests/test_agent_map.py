"""The Agent Studio page's data (app/control/agent_map.py): the map must match the agent it describes."""
from fastapi.testclient import TestClient
from langchain_core.documents import Document

from app import studio
from app.agent import prompts
from app.agent.nodes import answerer, grader, rewriter, router
from app.agent.state import new_part
from app.config import get_settings
from app.control import agent_map
from app.main import app


def test_every_step_of_the_live_graph_is_described_and_every_choice_says_when_it_is_taken():
    found = agent_map.agent_map()
    ids = {node["id"] for node in found["nodes"]}
    assert ids - {"__start__", "__end__"} == set(agent_map.STEPS)  # a new step in the graph must be described
    assert all(edge["when"] for edge in found["edges"] if edge["conditional"])
    assert all({edge["from"], edge["to"]} <= ids for edge in found["edges"])


def test_every_locked_safety_line_is_really_in_a_prompt_on_the_map():
    shown = [prompt for node in agent_map.agent_map()["nodes"] for prompt in node["prompts"]]
    assert {line for prompt in shown for line in prompt["locked"]} == set(prompts.LOCKED)


def test_the_models_named_are_the_ones_each_step_really_asks(fake_llm):
    state = {"question": "q", "query": "q", "history": [], "public": True, "retries": 0, "docs": [Document(page_content="x", metadata={"source": "a.md"})]}
    steps = (router.route_question, grader.grade_evidence, rewriter.rewrite_query, answerer.generate_answer, answerer.answer_direct, answerer.fallback_answer)
    for step in steps:
        fake_llm.models.clear()
        fake_llm.decision_models.clear()
        for source in ("private_kb", "web_search"):
            part = {**new_part("q", True), "docs": state["docs"], "web": source == "web_search"}
            step({**state, "source_used": source, "parts": [part]})
        named = {studio.MODELS[call][0] for call, _ in agent_map.STEPS[step.__name__][1]}
        assert set(fake_llm.models + fake_llm.decision_models) == named, step.__name__


def test_the_map_needs_the_admin_key_and_shows_the_live_settings(monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_api_key", "secret")
    client = TestClient(app)
    assert client.get("/api/staff/agent").status_code == 401
    studio.publish(0, {"top_k": 7, "model:generate_answer": "fast"})
    found = client.get("/api/staff/agent", headers={"X-Admin-Key": "secret"}).json()
    nodes = {node["id"]: node for node in found["nodes"]}
    assert found["version"] == 1 and nodes["retrieve_kb"]["settings"][0]["value"] == 7
    assert nodes["generate_answer"]["models"][0]["value"] == "fast" and found["history"][0]["version"] == 1
