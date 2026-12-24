"""Score the assistant from the command line. Not part of pytest: it needs your keys.

    python -m evals                         does the search find the right documents? Recall@K, Precision@K, MRR. Free: no Groq tokens
    python -m evals Q01 Q19                 only these questions
    python -m evals --k 8                   score the first 8 chunks of each search instead of top_k from the settings
    python -m evals --agent                 ask the real agent a sample of 10 questions and check the answers (spends Groq tokens)
    python -m evals --agent --judge         the same, and an AI judge scores each answer made from evidence (spends more tokens)
    python -m evals --agent --all           all 33 questions (a big bite out of the free daily Groq budget)
    python -m evals --agent --followups     the 11 follow-up questions, each with the earlier messages of its chat
    python -m evals --agent --budget 20000  stop before a question that could push any one model over this many tokens
    python -m evals --agent --draft d.json  try unpublished Agent Studio changes ({"setting": value}, see app/studio.py) without publishing them
    python -m evals --note "chunk size 800" a label saved with the run, to remember what you changed
    python -m evals --no-save               print the scores and save nothing
    python -m evals --no-sync               save the run here, and do not copy it to Supabase
    python -m evals --sync                  copy the saved runs that the Supabase table does not have yet, and run nothing

Each run is saved as one file in data/evals/ (see results.py) and copied to the Supabase table eval_runs, when copying is on. Only one run goes
at a time (see status.py). The exit code is 0 when nothing needs a look, and 1 when a question is listed under "questions to look at", the run
stopped early, another run was going, or the run could not be saved.
"""
import argparse
import json
import sys

from app import studio
from app.config import get_settings
from evals import metrics, report, results, runner, status


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m evals", description="Score the assistant: does the search find the right documents, and does the agent answer well?")
    parser.add_argument("ids", nargs="*", help="question ids, for example Q01 Q19 (default: every company question, or with --agent a sample of 10)")
    parser.add_argument("--agent", action="store_true", help="ask the real agent and check its answers. Spends Groq tokens and Tavily credits")
    parser.add_argument("--judge", action="store_true", help="with --agent: an AI judge scores each answer that was made from evidence (more Groq tokens)")
    parser.add_argument("--all", action="store_true", help="with --agent: all the questions")
    parser.add_argument("--followups", action="store_true", help="with --agent: the follow-up questions, each with the earlier messages of its chat")
    parser.add_argument("--budget", type=int, help=f"with --agent: the tokens one model may use (default {runner.BUDGET:,})")
    parser.add_argument("--k", type=int, help="without --agent: how many chunks of each search to score (default: top_k from the settings)")
    parser.add_argument("--draft", metavar="FILE", help="a JSON file of unpublished Agent Studio changes to try, without publishing them")
    parser.add_argument("--note", default="", help="a label saved with the run, for example what you changed")
    parser.add_argument("--no-save", action="store_true", help="print the scores and save nothing")
    parser.add_argument("--no-sync", action="store_true", help="do not copy the run to the Supabase table")
    parser.add_argument("--sync", action="store_true", help="copy the saved runs that the Supabase table does not have yet, and run nothing")
    return parser


def _copy_to_supabase(alone: bool = False) -> bool:
    """Copy the saved runs the Supabase table is missing, and say what happened. False when copying is off or went wrong.
    `alone` is the --sync command, which has nothing else to say, so it also says when there was nothing to do."""
    outcome = results.sync()
    if outcome is None:
        if alone:
            print("Copying to Supabase is off: AUDIT_SYNC is False, or there is no secret key in .env.")
        return not alone
    copied, why = outcome
    if copied:
        print(f"copied {report.count(copied, 'run')} to the Supabase table eval_runs")
    elif alone and not why:
        print("Nothing to copy: the Supabase table has every saved run.")
    if why:
        print(f"Not copied to Supabase: {why}. The runs are safe in {get_settings().eval_dir}, and the next run (or python -m evals --sync) tries again.")
    return not why


def _questions(args, parser) -> list[dict]:
    if args.agent:
        pool = runner.load("followups" if args.followups else "questions")
        wanted = args.ids or (list(pool) if args.all or args.followups else runner.SAMPLE)
    else:
        pool = {qid: item for qid, item in runner.load("questions").items() if item["expected_files"]}
        wanted = args.ids or list(pool)
    unknown = [qid for qid in wanted if qid not in pool]
    if unknown:
        hint = "" if args.agent else " (the search check uses only the questions that a company document should answer)"
        parser.error(f"no such question id: {', '.join(unknown)}{hint}")
    return [pool[qid] for qid in wanted]


def _run(args, items: list[dict], lock: status.Note) -> dict:
    if args.agent:
        budget = runner.BUDGET if args.budget is None else args.budget
        judging = " An AI judge scores each answer that was made from evidence." if args.judge else ""
        print(f"Asking the real agent {report.count(len(items), 'question')} (Groq, Pinecone and Tavily).{judging} It stops before a model could pass {budget:,} tokens.\n")
        return runner.agent(items, budget, args.note, args.judge, lock.update)
    k = args.k or studio.value("top_k")
    print(
        f"Searching the knowledge base for {report.count(len(items), 'question')}, scoring the first {report.count(k, 'chunk')} of each. "
        "The first search loads the embedding model, which takes a while.\n"
    )
    return runner.retrieval(items, k, args.note, lock.update)


def _keep(run: dict, args) -> tuple[bool, str | None]:
    """Save the run and copy it to Supabase. Returns whether all is well, and the id the run was saved under (None when it was not saved)."""
    if not run["cases"] or args.no_save:
        return True, None
    try:
        path = results.save(run)
    except OSError as exc:
        print(f"The run could not be saved: {exc}")
        return False, None
    print("saved:", path)
    if not args.no_sync:
        _copy_to_supabase()
    return True, path.stem


def _draft(path: str | None, parser) -> dict:
    """The unpublished settings in the file, checked like a publish."""
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as file:
            return {name: studio.check(name, value) for name, value in json.load(file).items()}
    except (OSError, ValueError, AttributeError) as exc:
        parser.error(f"--draft: {exc}")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.sync:
        if args.ids or args.agent or args.judge or args.all or args.followups or args.budget is not None or args.k is not None or args.draft or args.note or args.no_save or args.no_sync:
            parser.error("--sync copies saved runs to Supabase and runs nothing: use it on its own")
        return 0 if _copy_to_supabase(alone=True) else 1
    if args.agent:
        if args.k is not None:
            parser.error("--k is for the search check: leave out --agent")
        if args.all and args.ids:
            parser.error("give question ids or --all, not both")
    elif args.all or args.followups or args.budget is not None or args.judge:
        parser.error("--all, --followups, --budget and --judge need --agent")
    if args.k is not None and args.k < 1:
        parser.error("--k must be 1 or more")
    items = _questions(args, parser)
    changes = _draft(args.draft, parser)

    lock = status.begin("agent" if args.agent else "retrieval", args.judge, len(items), args.note)
    if lock is None:
        print("Another evaluation is running, so this one was not started (every run spends tokens). Wait for it to finish, or try again in a few minutes.")
        return 1
    try:
        with studio.pinned(**changes):  # one set of settings for the whole run, even if someone publishes meanwhile
            run = _run(args, items, lock)
        if changes:  # marked, so it is never mistaken for how the assistant is doing
            run["config"]["draft"] = [studio.label(name) for name in changes]
        report.summary(run)
        saved, run_id = _keep(run, args)
    except BaseException as exc:  # a crash or Ctrl-C: the portal should say how it ended, and the lock is let go
        lock.finish("failed", f"{type(exc).__name__}: {exc}".rstrip(": "))
        raise
    lock.finish("failed" if run["stopped"] else "done", run["stopped"] or "", run_id)
    return 1 if run["stopped"] or metrics.problems(run) or not saved else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)  # show each question as soon as it is done, even when piped
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("Interrupted. Nothing was saved.")
