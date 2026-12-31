"""Shared test helpers: an in-memory Pinecone, a fake embedder, a fake LLM and a fake Supabase, so no test needs keys, a network or a model download."""
import json
import math
import re
import zlib
from contextlib import closing
from types import SimpleNamespace

import httpx
import pytest

from app import audit
from app.agent import llm
from app.api import account, limits
from app.config import get_settings
from app.rag import store
from app.supabase import client as supabase_client
from app.supabase import access, staff_reads

DIM = 256


def parse_events(text: str) -> list[tuple[str, dict]]:
    """The events in a Server-Sent Events body, as (name, data) pairs, the way a page reads them. Comment lines (keep-alives) are skipped."""
    events = []
    for block in text.split("\n\n"):
        name, data = "message", []
        for line in block.splitlines():
            if line.startswith(":"):
                continue
            field, _, value = line.partition(":")
            value = value.removeprefix(" ")
            if field == "event":
                name = value
            elif field == "data":
                data.append(value)
        if data:
            events.append((name, json.loads("\n".join(data))))
    return events


class Clock:
    """A clock a test can move: `clock.now += 60`."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


def answered() -> list[dict]:
    """The answered questions in the audit file, newest first."""
    with closing(audit.connect()) as con:
        rows = con.execute("SELECT * FROM query_audit WHERE status IS NULL OR status = 'ok' ORDER BY id DESC").fetchall()
    return [{**dict(row), "trace": json.loads(row["trace_json"])} for row in rows]


@pytest.fixture(autouse=True)
def rate_limits_off(monkeypatch):
    """The question limits are off in every test (they would trip a test that asks many questions as one person), and the counters
    start empty. A test that is about the limits turns them on."""
    settings = get_settings()
    monkeypatch.setattr(settings, "rate_limit_per_minute", 0)
    monkeypatch.setattr(settings, "rate_limit_per_day", 0)
    limits.questions.reset()
    limits.calls.reset()
    account.password_tries.reset()


@pytest.fixture(autouse=True)
def audit_stays_on_this_machine(monkeypatch, tmp_path):
    """Audit records are copied to Supabase in the background when the secret key is set, and a developer's .env has one. No test may ever do
    that for real, so copying is off and the background worker never starts. The tests of the copying (test_audit_sync.py) turn it on
    themselves, against a fake Supabase. Nor may a test write into the real data/audit.db."""
    monkeypatch.setattr(get_settings(), "audit_db", tmp_path / "log" / "audit.db")
    monkeypatch.setattr(get_settings(), "audit_sync", False)
    monkeypatch.setattr(audit, "BACKGROUND", False)
    monkeypatch.setattr(get_settings(), "supabase_secret_key", "")  # nor may one change real accounts or logs with this key
    monkeypatch.setattr(get_settings(), "mcp_tickets_key", "")  # nor talk to a running MCP server. The MCP tests turn these on themselves
    monkeypatch.setattr(get_settings(), "mcp_documents_key", "")
    staff_reads.forget()
    access.forget()  # no sign-in check or deleted account is remembered from another test
    audit._erased.clear()


@pytest.fixture(autouse=True)
def studio_versions_stay_in_the_test(monkeypatch, tmp_path):
    """Every test starts with nothing published on the Agent Studio page, so a developer's own versions never change what a test sees,
    and a test never writes into the real data/studio.db."""
    monkeypatch.setattr(get_settings(), "studio_db", tmp_path / "studio" / "studio.db")


def fake_embed(texts, *, query=False):
    """Word-overlap vectors: texts that share words get similar vectors. Always the same for the same text."""
    out = []
    for text in texts:
        vector = [0.0] * DIM
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            vector[zlib.crc32(word.encode()) % DIM] += 1.0
        norm = math.sqrt(sum(x * x for x in vector)) or 1.0
        out.append([x / norm for x in vector])
    return out


class FakeApiError(Exception):
    """Stands in for the errors Pinecone's client raises: they carry the HTTP status of the reply."""

    def __init__(self, status_code, message="fake"):
        super().__init__(f"[{status_code}] {message}")
        self.status_code = status_code


class FakeIndex:
    """Remembers records per namespace and answers the few calls store.py makes. `log` lists the writes in the order they happened."""

    def __init__(self):
        self.data = {}  # namespace -> {id: record}
        self.log = []  # ("upsert", count) and ("delete", ids or "all")
        self.closed = 0  # how many times the handle was closed
        self.stats_error = None  # an exception describe_index_stats raises

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self.closed += 1

    def upsert(self, *, vectors, namespace="", **_):
        self.log.append(("upsert", len(vectors)))
        self.data.setdefault(namespace, {}).update({v["id"]: v for v in vectors})

    def query(self, *, top_k, vector, namespace="", include_metadata=False, **_):
        def score(record):
            return sum(a * b for a, b in zip(vector, record["values"]))

        best = sorted(self.data.get(namespace, {}).values(), key=score, reverse=True)[:top_k]
        matches = [SimpleNamespace(id=r["id"], score=score(r), metadata=dict(r["metadata"])) for r in best]
        return SimpleNamespace(matches=matches)

    def list(self, *, prefix="", namespace="", **_):
        """Ids that start with the prefix, two to a page like a real index pages them. A namespace that does not exist is simply empty."""
        ids = sorted(i for i in self.data.get(namespace, {}) if i.startswith(prefix or ""))
        for start in range(0, len(ids), 2):
            yield SimpleNamespace(vectors=[SimpleNamespace(id=i) for i in ids[start : start + 2]])

    def delete(self, *, ids=None, delete_all=False, namespace="", **_):
        records = self.data.get(namespace, {})
        if delete_all:
            self.log.append(("delete", "all"))
            records.clear()
        else:
            self.log.append(("delete", list(ids)))
            for record_id in ids:
                records.pop(record_id, None)  # an id that is not there is ignored, as in Pinecone

    def fetch(self, *, ids, namespace="", **_):
        """The records for these ids (the ones that exist), with their metadata, as {id: vector} like a real index answers."""
        records = self.data.get(namespace, {})
        return SimpleNamespace(vectors={i: SimpleNamespace(id=i, metadata=dict(records[i]["metadata"])) for i in ids if i in records})

    def describe_index_stats(self):
        if self.stats_error:
            raise self.stats_error
        counts = {ns: SimpleNamespace(vector_count=len(records)) for ns, records in self.data.items() if records}
        return SimpleNamespace(namespaces=counts)


class FakePinecone:
    """Stands in for pinecone.Pinecone. The index starts out missing. `deleted` must always stay empty."""

    def __init__(self):
        self.live, self.dimension, self.created, self.deleted = None, None, [], []
        self.ready, self.state, self.describe_error = True, "Ready", None  # what describe() says about the index, or the error it raises
        self.indexes = SimpleNamespace(
            exists=lambda name: self.live is not None,
            create=self._create,
            describe=self._describe,
            delete=lambda name: self.deleted.append(name),
        )

    def __call__(self, *, api_key):
        return self

    def _describe(self, name):
        if self.describe_error:
            raise self.describe_error
        if self.live is None:
            raise FakeApiError(404, "Resource not found")
        return SimpleNamespace(
            name=name, host="fake-host", dimension=self.dimension, status=SimpleNamespace(ready=self.ready, state=self.state), deletion_protection="enabled"
        )

    def index(self, *, host):
        return self.live

    def _create(self, **kwargs):
        self.created.append(kwargs)
        self.live, self.dimension = FakeIndex(), kwargs["dimension"]


@pytest.fixture
def pinecone(monkeypatch):
    """Swap Pinecone and the embedding model for fakes, and point the settings at a test index."""
    fake = FakePinecone()
    monkeypatch.setattr(store, "Pinecone", fake)
    monkeypatch.setattr(store, "embed", fake_embed)
    settings = get_settings()
    monkeypatch.setattr(settings, "pinecone_api_key", "test-key")
    monkeypatch.setattr(settings, "pinecone_index_name", "test-index")
    monkeypatch.setattr(settings, "pinecone_namespace", "test-ns")
    for cached in (store._pc, store._size, store._index):
        cached.cache_clear()
    yield fake
    for cached in (store._pc, store._size, store._index):
        cached.cache_clear()


class FakeLLM:
    """Stands in for app.agent.llm, so no test spends tokens.

    decisions: {schema class: [answers in order]}. When the list is empty the node's safe default is used.
    texts: replies for the text calls (the answer model and the fast model).
    prompts: everything that was sent. models / decision_models: "fast" or "answer" for each text call / each decision.
    """

    def __init__(self):
        self.decisions, self.texts, self.prompts, self.models, self.decision_models = {}, [], [], [], []

    def decide(self, schema, prompt, default, fast=True):
        self.prompts.append(prompt)
        self.decision_models.append("fast" if fast else "answer")
        queue = self.decisions.get(schema)
        return queue.pop(0) if queue else default

    def get_llm(self, fast=False):
        outer = self

        class Model:
            def bind(self, **_):
                return self

            def invoke(self, prompt):
                outer.prompts.append(prompt)
                outer.models.append("fast" if fast else "answer")
                return SimpleNamespace(content=outer.texts.pop(0) if outer.texts else "a reply")

        return Model()


@pytest.fixture
def fake_llm(monkeypatch):
    fake = FakeLLM()
    monkeypatch.setattr(llm, "decide", fake.decide)
    monkeypatch.setattr(llm, "get_llm", fake.get_llm)
    return fake


class FakeSupabase:
    """Stands in for the Supabase server. Set what it answers, then read what it was sent."""

    url, publishable = "https://abc.supabase.co", "sb_publishable_test"

    def __init__(self):
        self.status, self.payload, self.error, self.requests = 200, [], None, []
        self.router = None  # a function(request) -> response, for tests that need more than one canned answer

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error:
            raise self.error
        if self.router:
            return self.router(request)
        return httpx.Response(self.status, json=self.payload)


@pytest.fixture
def supabase(monkeypatch):
    """Swap the network for a fake Supabase. The real request() still runs, so URL and header handling are tested."""
    fake = FakeSupabase()
    settings = get_settings()
    monkeypatch.setattr(settings, "supabase_url", fake.url + "/")  # the trailing slash must not double up
    monkeypatch.setattr(settings, "supabase_publishable_key", fake.publishable)
    real_client = httpx.Client
    monkeypatch.setattr(supabase_client.httpx, "Client", lambda **kwargs: real_client(transport=httpx.MockTransport(fake.handle), **kwargs))
    supabase_client._http.cache_clear()
    yield fake
    supabase_client._http.cache_clear()


# ---- the evaluation tests (evals/): each of those modules asks for the first two with pytestmark = pytest.mark.usefixtures(...) ----------


@pytest.fixture
def results_folder(tmp_path, monkeypatch):
    """The folder `python -m evals` saves into is a temporary one, so no test writes into the real data/evals/. TOP_K is 4, whatever .env says."""
    folder = tmp_path / "evals"
    monkeypatch.setattr(get_settings(), "eval_dir", folder)
    monkeypatch.setattr(get_settings(), "top_k", 4)
    return folder


@pytest.fixture
def no_waiting(monkeypatch):
    """Note the pauses of an agent run instead of sleeping, so no test is slow. A test that cares asks for this fixture by name to read them."""
    from evals import runner

    pauses = []
    monkeypatch.setattr(runner.time, "sleep", pauses.append)
    return pauses


@pytest.fixture
def perfect_kb(pinecone):
    """A fake knowledge base in which every company question finds its own files: each expected file holds the question as its text."""
    from langchain_core.documents import Document

    from evals import runner

    store.add_chunks([Document(page_content=q["question"], metadata={"source": name}) for q in runner.load("questions").values() for name in q["expected_files"]])


@pytest.fixture
def eval_table(supabase, monkeypatch):
    """Copying of evaluation runs switched on, against a fake Supabase that holds the eval_runs table."""
    from eval_helpers import SECRET, EvalTable

    table = EvalTable()
    supabase.router = table.handle
    settings = get_settings()
    monkeypatch.setattr(settings, "supabase_secret_key", SECRET)
    monkeypatch.setattr(settings, "audit_sync", True)
    return table
