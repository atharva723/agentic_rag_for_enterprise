"""What a run says on the screen. It reads only the saved shape of a case and a run (see results.py), so it shows a finished run as well as a running one."""
from collections import defaultdict

from app.config import get_settings
from evals import metrics

SHOW_ANSWER = {"web", "no_answer", "direct", "followup", "mixed"}  # a person should read these answers: no rule can judge them


def _tick(good: bool) -> str:
    return "ok" if good else "NO"


def count(number: int, word: str) -> str:
    """'1 question', '2 questions'."""
    return f"{number} {word}{'' if number == 1 else 's'}"


def line(kind: str, case: dict) -> str:
    """The line for a question that has just finished."""
    head = f"{case['id']} {case['category']:9}"
    if kind == "retrieval":
        first = f"#{case['rank']}" if case["rank"] else "none"
        text = f"{head} recall {case['recall']:.2f}  precision {case['precision']:.2f}  first right chunk {first}"
        lost = [name for name in case["expected_files"] if name not in case["retrieved"]]
        if lost:
            text += f"\n      not found: {', '.join(lost)} | the search returned: {', '.join(dict.fromkeys(case['retrieved'])) or 'nothing'}"
        return text
    text = (
        f"{head} path {_tick(case['path_ok'])} ({case['path']:11}) files {_tick(case['files_ok'])} "
        f"facts {_tick(not case['missing'])} clean {_tick(not case['leaks'])} {case['tokens']:6,} tokens {case['seconds']:5.1f}s"
    )
    if case.get("judge"):  # the AI judge's scores, each 1 to 5
        verdict = case["judge"]
        text += f"  judge F{verdict['faithfulness']} R{verdict['relevance']} C{verdict['correctness']}" + ("  <- may be made up" if verdict["hallucinated"] else "")
    if "history" in case:  # a follow-up: show what the router made of it
        text += f"\n      \"{case['question']}\"  ->  {(case['trace'] or [''])[0]}"
    return text


def _details(case: dict) -> str:
    lines = [f"\n--- {case['id']} ({case['category']}, expected {case['expected_path']}) {case['question'][:110]}"]
    lines += [f"   trace: {step}" for step in case["trace"]]
    lines.append(f"   cited: {case['cited'] or 'nothing'}")
    if case["expected_files"]:
        lines.append(f"   expected files: {case['expected_files']} -> {'all cited' if case['files_ok'] else 'NOT all cited'}")
    if case["missing"]:
        lines.append(f"   facts missing from the answer: {case['missing']}")
    if case["leaks"]:
        lines.append(f"   should NOT have appeared: {case['leaks']}")
    if case.get("judge"):
        verdict = case["judge"]
        lines.append(f"   AI judge: faithfulness {verdict['faithfulness']}, relevance {verdict['relevance']}, correctness {verdict['correctness']} - {verdict['reason']}")
    lines.append("   answer: " + case["answer"][:900].replace("\n", "\n           "))
    return "\n".join(lines)


def summary(run: dict) -> None:
    """Print the end of a run: the answers worth reading (agent), the scores, and the questions to look at."""
    scores, cases = run["scores"], run["cases"]
    if run["kind"] == "retrieval":
        print("\n=== summary ===")
        if cases:
            k = scores["k"]
            print(f"{count(scores['questions'], 'question')}, the first {count(k, 'chunk')} of each search")
            for label, key, meaning in (
                (f"Recall@{k}", "recall", "how many of the right files were found"),
                (f"Precision@{k}", "precision", f"how many of the {k} chunks came from a right file"),
                ("MRR", "mrr", "how early the first right chunk came (1.00 = always first)"),
            ):
                print(f"{label:14} {scores[key]:.2f}  {meaning}")
    else:
        for case in cases:
            if metrics.needs_a_look(case) or case["category"] in SHOW_ANSWER:
                print(_details(case))
        print("\n=== summary ===")
        by_category: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for case in cases:
            by_category[case["category"]][1] += 1
            by_category[case["category"]][0] += case["path_ok"]
        print("right path:", " | ".join(f"{name} {right}/{total}" for name, (right, total) in by_category.items()) or "nothing ran")
        if scores["kb_questions"]:
            print(
                f"KB answers: right files cited {scores['right_files']}/{scores['kb_questions']} | "
                f"expected facts present {scores['facts_present']}/{scores['kb_questions']}"
            )
        judge = scores.get("judge")
        if judge and judge["judged"]:
            print(
                f"AI judge: faithfulness {judge['faithfulness']:.1f}/5 | relevance {judge['relevance']:.1f}/5 | correctness {judge['correctness']:.1f}/5 | "
                f"may be made up: {judge['hallucinated']} of {count(judge['judged'], 'answer')} judged"
            )
        elif judge:
            print("AI judge: no answer was made from evidence, so nothing was judged")
        limit = get_settings().groq_daily_tokens  # 0 = show no limit
        for model, tokens in sorted(scores["tokens"].items()):
            share = f"  ({tokens / limit:.0%} of one day's {limit:,})" if limit else ""
            print(f"tokens used: {model:22} {tokens:7,}{share}")
        if cases:
            print(f"passed every check: {scores['passed']}/{scores['questions']} | average per question: {sum(scores['tokens'].values()) / len(cases):,.0f} tokens")
    print("questions to look at:", " ".join(metrics.problems(run)) or "none")
    if run["stopped"]:
        print(f"\nStopped: {run['stopped']}")
        print("Not run:", " ".join(run["not_run"]))
