"""Shared by the evaluation tests (test_evals.py, test_eval_judge.py, test_eval_history.py): where the question files are, the fakes that stand in
for the agent, and a tiny knowledge base. The fixtures they use (results_folder, no_waiting, perfect_kb) are in conftest.py."""
import json
from pathlib import Path

import httpx
from langchain_core.documents import Document

from app.rag import store
from evals import runner

ROOT = Path(__file__).resolve().parents[1]
PATHS = {"private_kb", "web_search", "direct", "fallback"}
SECRET = "sb_secret_test"


class EvalTable:
    """The eval_runs table in Supabase, in memory. It answers only to the secret key, skips a run whose id it already has, and refuses what
    Postgres would refuse: a kind that is not allowed, and a NUL character."""

    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.calls: list[httpx.Request] = []
        self.missing = False  # the table was never made: PostgREST says 404
        self.down: int | None = None  # answer everything with this HTTP status
        self.refuse: str | None = None  # the id of a run this fake refuses with 400

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["apikey"] == SECRET, "the locked tables must only ever be called with the secret key"
        assert "authorization" not in request.headers  # the sb_ keys are not tokens
        self.calls.append(request)
        if self.down:
            return httpx.Response(self.down, json={"message": "down"})
        if self.missing or request.url.path != "/rest/v1/eval_runs":
            return httpx.Response(404, json={"code": "PGRST205", "message": "Could not find the table 'public.eval_runs' in the schema cache"})
        if request.method == "POST":
            body = json.loads(request.content)
            for row in body:
                if row["id"] == self.refuse or row.get("kind") not in ("retrieval", "agent"):
                    return httpx.Response(400, json={"code": "23514", "message": 'new row for relation "eval_runs" violates check constraint'})
                if "\\u0000" in json.dumps(row):
                    return httpx.Response(400, json={"code": "22P05", "message": "unsupported Unicode escape sequence"})
            for row in body:
                self.rows.setdefault(row["id"], row)  # Prefer: resolution=ignore-duplicates
            return httpx.Response(201)
        if request.method == "GET":
            params = request.url.params
            rows = sorted(self.rows.values(), key=lambda row: row["started_at"], reverse=True) if params.get("order") == "started_at.desc" else list(self.rows.values())
            if params.get("id", "").startswith("eq."):
                rows = [row for row in rows if row["id"] == params["id"].removeprefix("eq.")]
            columns = params.get("select", "*")
            if columns != "*":
                rows = [{name: row[name] for name in columns.split(",")} for row in rows]
            return httpx.Response(200, json=rows[: int(params.get("limit", 1000))])
        return httpx.Response(405)


def raw(name):
    return json.loads((ROOT / "evals" / f"{name}.json").read_text(encoding="utf-8"))


QUESTIONS, FOLLOWUPS = runner.load("questions"), runner.load("followups")


def question(qid="Q1", text="how do I connect to the vpn", files=("vpn.md",), path="private_kb", **more):
    return {"id": qid, "category": "kb", "question": text, "expected_path": path, "expected_files": list(files), "must_mention": [], **more}


def reply(source="private_kb", answer="the answer", cited=("vpn.md",), tokens=None, trace=None, **more):
    """What agent.graph.ask() returns, as far as the evals read it. `more` adds keys such as docs or standalone."""
    return {
        "answer": answer,
        "source_used": source,
        "citations": [{"source": name, "type": "kb", "title": ""} for name in cited],
        "trace": ["Router → KB"] if trace is None else trace,
        "tokens": {"answer-model": 100} if tokens is None else tokens,
        **more,
    }


class FakeAsk:
    """Stands in for the agent: one outcome per call (a reply, or an error to raise), and it remembers what it was asked."""

    def __init__(self, *outcomes):
        self.outcomes, self.asked = list(outcomes), []

    def __call__(self, text, history=None):
        self.asked.append((text, history))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def install_ask(monkeypatch, *outcomes):
    fake = FakeAsk(*outcomes)
    monkeypatch.setattr("app.agent.graph.ask", fake)
    return fake


def seeded(pinecone):
    """A small knowledge base on the fake index: two chunks of the VPN guide, one of the Wi-Fi guide, one of the printer guide."""
    texts = {
        "vpn.md": ["connect to the vpn from home with the novaconnect client", "vpn error codes and the mfa prompt"],
        "wifi.md": ["office wifi names and guest access"],
        "print.md": ["follow me printing with your badge"],
    }
    store.add_chunks([Document(page_content=text, metadata={"source": name}) for name, pieces in texts.items() for text in pieces])
