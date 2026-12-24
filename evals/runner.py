"""The two kinds of run. Each one prints a line for every question as it finishes, and returns a run: the shape that results.py saves."""
import json
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from app import studio
from app.config import get_settings
from app.rag import store
from evals import metrics, report

HERE = Path(__file__).parent
SAMPLE = ["Q01", "Q02", "Q03", "Q04", "Q13", "Q22", "Q23", "Q25", "Q27", "Q31"]  # a few of every path: about 30,000 Groq tokens
BUDGET = 40_000  # tokens one model may use in an agent run, unless --budget says otherwise
TOKENS_PER_MINUTE = 6000  # Groq allows 8,000 per model per minute. Stay under it.
MOST_ONE_QUESTION_CAN_COST = 8000  # the slowest path: weak KB, weak web, rewrite, weak again, fallback
JUDGE_COST = 2500  # the most one judged answer can add on top: about 1,500 tokens of evidence, the answer, and the scores
ANSWER_CUT = 1500  # how many characters of an answer are saved


def load(name: str) -> dict[str, dict]:
    """The questions in evals/<name>.json, by id, in file order."""
    return {item["id"]: item for item in json.loads((HERE / f"{name}.json").read_text(encoding="utf-8"))}


def _start(kind: str, note: str) -> dict:
    """The top of a run: what was run, when, and the settings that decide how good the answers are (so two runs can be compared). No keys."""
    s, live = get_settings(), studio.live()
    run = {
        "version": 1,
        "kind": kind,
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "note": note,
        "config": {
            "embedding_model": s.embedding_model,
            "top_k": live["top_k"],
            "max_retries": live["max_retries"],
            "groq_model": s.groq_model,
            "groq_fast_model": s.groq_fast_model,
            "index": s.pinecone_index_name,
            "namespace": s.pinecone_namespace,
        },
    }
    if live["version"]:  # the Agent Studio version that was tested
        run["config"]["settings_version"] = live["version"]
    return run


def _finish(run: dict, began: float, items: list[dict], cases: list[dict], scores: dict, stopped: str | None) -> dict:
    run.update(seconds=round(time.time() - began, 1), scores=scores, cases=cases, stopped=stopped, not_run=[item["id"] for item in items[len(cases) :]])
    return run


def _chunks() -> int | None:
    """How many chunks the knowledge base holds, so two runs can be told apart when documents were added or removed in between."""
    try:
        return store.count()
    except Exception:
        return None


def retrieval(items: list[dict], k: int, note: str = "", on_progress=None) -> dict:
    """Search the knowledge base with each question as it was typed and score what comes back. No AI model is used, so it costs no Groq tokens.

    on_progress(done, total, id), when given, is called before each question (the status file uses it). It stops at the first error,
    because a broken setup fails every question alike."""
    run, began, cases, stopped = _start("retrieval", note), time.time(), [], None
    for item in items:
        if on_progress:
            on_progress(len(cases), len(items), item["id"])
        try:
            found = [doc.metadata.get("source", "") for doc in store.search(item["question"], k)]
        except Exception as exc:
            stopped = f"{item['id']} failed: {type(exc).__name__}: {str(exc)[:300]}"
            break
        case = {
            "id": item["id"],
            "category": item["category"],
            "question": item["question"],
            "expected_files": item["expected_files"],
            "retrieved": found,
            **metrics.rank_scores(found, item["expected_files"], k),
        }
        cases.append(case)
        print(report.line("retrieval", case))
    if cases:
        run["config"]["chunks"] = _chunks()
    return _finish(run, began, items, cases, metrics.retrieval_scores(cases, k), stopped)


def _agent_case(item: dict, result: dict, seconds: float, tokens: int) -> dict:
    case = {
        "id": item["id"],
        "category": item["category"],
        "question": item["question"],
        "expected_path": item["expected_path"],
        "path": result["source_used"],
        "expected_files": item["expected_files"],
        "cited": [c["source"] for c in result["citations"]],
        **metrics.check_answer(item, result),
        "tokens": tokens,
        "seconds": round(seconds, 1),
        "trace": result["trace"],
        "answer": result["answer"][:ANSWER_CUT],
    }
    if "history" in item:  # a follow-up: keep the earlier messages, or the question means nothing on its own
        case["history"] = item["history"]
    return case


def _failed(qid: str, what: str, exc: Exception) -> str:
    """Why a run stopped: '<id> failed: <kind of error>: <what it said>', with a note when it was Groq's rate limit."""
    limit = " (the Groq limit was reached)" if getattr(exc, "status_code", None) == 429 else ""
    return f"{qid} {what}{limit}: {type(exc).__name__}: {str(exc)[:300]}"


def agent(items: list[dict], budget: int = BUDGET, note: str = "", with_judge: bool = False, on_progress=None) -> dict:
    """Ask the real agent each question, with the real Groq, Pinecone and Tavily, and check the answer against plain rules (see metrics.check_answer).

    with_judge also has the AI judge score each answer that was made from evidence (see judge.py): more tokens, and a deeper check.
    on_progress(done, total, id), when given, is called before each question (the status file uses it).

    It spends tokens and search credits. It waits between questions to stay under Groq's per-minute limit, stops at the first error so a broken
    setup never burns the rest, and stops before a question that could take any one model over the budget."""
    from app.agent.graph import ask  # imported here: it loads LangChain, which the free search run never needs

    run, began, cases, spent, stopped = _start("agent", note), time.time(), [], defaultdict(int), None
    if with_judge:
        from evals import judge  # imported here too: the plain agent run does not need the judge

        run["config"]["judge_model"] = get_settings().groq_model
    worst = MOST_ONE_QUESTION_CAN_COST + (JUDGE_COST if with_judge else 0)
    for position, item in enumerate(items):
        if max(spent.values(), default=0) + worst > budget:
            stopped = f"one more question ({item['id']}) could take a model over the {budget:,}-token budget"
            break
        if on_progress:
            on_progress(len(cases), len(items), item["id"])
        started = time.time()
        try:
            result = ask(item["question"], item.get("history"))
        except Exception as exc:
            stopped = _failed(item["id"], "failed", exc)
            break
        seconds = time.time() - started  # the agent's own time, which is what the case records
        used, verdict = dict(result["tokens"]), None
        if with_judge:
            try:
                verdict, judge_used = judge.grade(item, result)
            except Exception as exc:  # the answer is already there: keep it, and stop after it
                stopped = _failed(item["id"], "judge failed", exc)
            else:
                for model, tokens in judge_used.items():
                    used[model] = used.get(model, 0) + tokens
        elapsed = time.time() - started if with_judge else seconds
        for model, tokens in used.items():
            spent[model] += tokens
        case = _agent_case(item, result, seconds, sum(used.values()))
        if verdict:
            case["judge"] = verdict
        cases.append(case)
        print(report.line("agent", case))
        if stopped:
            break
        if position < len(items) - 1:  # no waiting after the last question
            time.sleep(max(0.0, max(used.values(), default=0) * 60 / TOKENS_PER_MINUTE - elapsed))
    return _finish(run, began, items, cases, metrics.agent_scores(cases, spent, with_judge), stopped)
