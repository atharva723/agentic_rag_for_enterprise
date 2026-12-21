"""How results are scored. Plain functions with no network and no files, so each rule can be read and tested on its own."""

CRITERIA = ("faithfulness", "relevance", "correctness")  # what the AI judge scores, each from 1 to 5 (see judge.py)


def plain(text: str) -> str:
    """Lower-case, with fancy dashes and every kind of space made plain, so '14\u202fcharacters' still matches '14 characters'."""
    for fancy in ("\u2011", "\u2010", "\u2013", "\u2014"):
        text = text.replace(fancy, "-")
    return " ".join(text.split()).lower()


def mean(numbers) -> float:
    numbers = list(numbers)
    return sum(numbers) / len(numbers) if numbers else 0.0


# ---- the search alone: Recall@K, Precision@K, MRR ----------------------------


def rank_scores(found: list[str], expected: list[str], k: int) -> dict:
    """Score one search. `found` is the file of each chunk the search returned, best first. `expected` is the files that should be among them.

    recall    - the share of the expected files that appear in the first k chunks (1.0 = all of them)
    precision - the share of the first k chunks that come from an expected file. A search that returns fewer than k chunks is not forgiven
    rank      - the place of the first chunk from an expected file (1 = the very first), or None when there is none
    """
    top, wanted = found[:k], set(expected)
    right = [source in wanted for source in top]
    return {
        "recall": round(len(wanted & set(top)) / len(wanted), 4),
        "precision": round(sum(right) / k, 4),
        "rank": right.index(True) + 1 if True in right else None,
    }


def retrieval_scores(cases: list[dict], k: int) -> dict:
    """The headline numbers of a search run. MRR is the mean of 1/rank, counting 0 when no right chunk was found."""
    return {
        "questions": len(cases),
        "k": k,
        "recall": round(mean(c["recall"] for c in cases), 4),
        "precision": round(mean(c["precision"] for c in cases), 4),
        "mrr": round(mean(1 / c["rank"] if c["rank"] else 0.0 for c in cases), 4),
    }


# ---- the whole agent: plain rules --------------------------------------------


def check_answer(item: dict, result: dict) -> dict:
    """The rules for one answer: it took the expected path, cited the expected files, holds the expected facts and nothing that must not appear."""
    cited = {c["source"] for c in result["citations"]}
    answer = plain(result["answer"])
    leaks = [m for m in item.get("must_not_mention", []) if plain(m) in answer]  # things that must NOT show up
    if item.get("no_web") and any(line.startswith("Web search") for line in result["trace"]):
        leaks.append("a web search")
    checks = {
        "path_ok": result["source_used"] == item["expected_path"],
        "files_ok": set(item["expected_files"]) <= cited,
        "missing": [m for m in item["must_mention"] if plain(m) not in answer],
        "leaks": leaks,
    }
    return {**checks, "ok": checks["path_ok"] and checks["files_ok"] and not checks["missing"] and not checks["leaks"]}


def judge_scores(cases: list[dict]) -> dict:
    """The AI judge's numbers for a run: how many answers it judged, the mean of each score (1 to 5), and how many look like hallucinations."""
    verdicts = [c["judge"] for c in cases if c.get("judge")]
    means = {name: round(mean(v[name] for v in verdicts), 2) if verdicts else None for name in CRITERIA}
    return {"judged": len(verdicts), **means, "hallucinated": sum(v["hallucinated"] for v in verdicts)}


def agent_scores(cases: list[dict], spent: dict[str, int], judged: bool = False) -> dict:
    """The headline numbers of an agent run. Files and facts are counted over the questions that a company document should answer.
    `judged` says the AI judge was switched on, so its numbers are part of the scores (even when no answer could be judged)."""
    kb = [c for c in cases if c["expected_files"]]
    scores = {
        "questions": len(cases),
        "passed": sum(c["ok"] for c in cases),
        "right_path": sum(c["path_ok"] for c in cases),
        "clean": sum(not c["leaks"] for c in cases),
        "kb_questions": len(kb),
        "right_files": sum(c["files_ok"] for c in kb),
        "facts_present": sum(not c["missing"] for c in kb),
        "tokens": dict(spent),
    }
    if judged:
        scores["judge"] = judge_scores(cases)
    return scores


def needs_a_look(case: dict) -> bool:
    """An agent answer worth a look: it broke a rule, or the AI judge thinks it may be made up."""
    return not case["ok"] or bool((case.get("judge") or {}).get("hallucinated"))


def problems(run: dict) -> list[str]:
    """The ids worth a look: a search that missed an expected file, or an answer that broke a rule or may be made up."""
    if run["kind"] == "retrieval":
        return [c["id"] for c in run["cases"] if c["recall"] < 1]
    return [c["id"] for c in run["cases"] if needs_a_look(c)]
