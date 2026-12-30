# evals/

Scores the assistant. It is kept apart from `app/`: it calls the agent and the knowledge base to measure them, and nothing in `app/` calls it. You run it from the command line, or with the **Run evaluation** button on the Staff Portal's Evaluation page (the portal starts it as a process of its own, and only reads what it saves). It is not part of `pytest`, because it uses your real keys.

It answers two questions, and an optional AI judge goes deeper on the second:

1. **Does the search find the right documents?** Free: no Groq tokens, no Tavily credits.
2. **Does the whole agent answer well?** It spends Groq tokens (and a few Tavily credits).

## Run it

```
python -m evals                          the search check on every company question (about a minute, free)
python -m evals Q01 Q19                  only these questions
python -m evals --k 8                    score the first 8 chunks of each search, not top_k from the settings
python -m evals --agent                  the agent check on a sample of 10 questions (about 30,000 Groq tokens)
python -m evals --agent --judge          the same, and an AI judge scores each answer (about 40,000 tokens)
python -m evals --agent --all            all 37 questions (a big bite out of the free daily budget)
python -m evals --agent --followups      the 11 follow-up questions (about 35,000 tokens)
python -m evals --agent --budget 20000   stop before any one model could go over 20,000 tokens
python -m evals --agent --draft d.json   try unpublished Agent Studio changes, such as {"top_k": 6}, without publishing them
python -m evals --note "chunk size 800"  a label saved with the run, to remember what you changed
python -m evals --no-save                print the scores and save nothing
python -m evals --no-sync                save the run here, and do not copy it to Supabase
python -m evals --sync                   copy the saved runs that Supabase is missing, and run nothing
```

The exit code is `0` when nothing needs a look, and `1` when a question is listed under "questions to look at", the run stopped early, another run was going, or it could not be saved.

## Files

- `__main__.py` - the command line.
- `runner.py` - the two runs, question by question. The agent run waits between questions to stay under Groq's per-minute limit, and stops at the first error or before a question that could pass the token budget.
- `judge.py` - the AI judge: one model call that scores one answer.
- `metrics.py` - the scoring rules. No network and no files.
- `report.py` - what is printed on the screen.
- `results.py` - saves a run as a file, and copies saved runs to the Supabase table.
- `status.py` - `status.json`: the lock that allows one run at a time, and the progress the portal shows.
- `questions.json` - the 37 questions (four of them mix two topics). Each has the path it should take (`expected_path`), the files it should cite (`expected_files`), the facts the answer must hold (`must_mention`), and sometimes what must not appear (`must_not_mention`, `no_web`).
- `followups.json` - 11 follow-up questions. Each comes with the earlier question and answer of its chat (`history`). They check pronouns ("what if it keeps dropping?"), a topic switch (the old topic must not leak in), a closing "thanks", a public follow-up that goes to the web, and a company-only follow-up after a public topic (it must never search the web).

## The search check

Each company question is searched in Pinecone exactly as typed, and the first K chunks are scored (K is `top_k`, the number of chunks the agent reads). No AI model is used.

- **Recall@K** - how many of the right files were found. 1.00 means all of them.
- **Precision@K** - how many of the K chunks came from a right file.
- **MRR** - how early the first right chunk came. 1.00 means always first, 0.50 means second on average, 0 means never found.

Example: a question should find `vpn.md`. The search returns chunks from `vpn.md`, `wifi.md`, `vpn.md` and `print.md`. Recall@4 is 1.00 (the file was found), Precision@4 is 0.50 (2 of 4 chunks) and the first right chunk is #1.

## The agent check

The real agent answers each question, and plain rules check the answer:

- **path** - it took the expected path (`private_kb`, `web_search`, `direct` or `fallback`).
- **files** - it cited every expected file.
- **facts** - every `must_mention` text is in the answer (case, fancy dashes and odd spaces are ignored).
- **clean** - no `must_not_mention` text appeared, and a company-only question never searched the web.

A question passes when all four are right. Answers to web, no-answer, direct and follow-up questions are also printed, because no rule can judge them.

## The AI judge (`--judge`)

The rules above match text, so a right answer in other words can fail a fact, and an invented detail can slip through. With `--judge`, a model reads each answer next to the evidence the agent had, and gives three scores from 1 (worst) to 5 (best):

- **Faithfulness** - is every claim in the answer supported by the evidence? A score of 2 or less is called a **possible hallucination**.
- **Relevance** - does the answer address the question?
- **Correctness** - does it state the expected facts, in any wording, and nothing that contradicts them?

It judges only answers made from evidence (`private_kb` or `web_search`): a greeting, or an answer that says "not confirmed", has nothing to be faithful to. It costs about 1,400 tokens for each judged answer. A possible hallucination is listed under "questions to look at". If the judge itself fails (a rate limit, no network), the run keeps that answer and stops.

## Saved runs

Each run is saved as one file, `data/evals/<kind>-<start time>.json` (`retrieval` or `agent`). It holds the settings that decide quality (models, `top_k`, index), the scores, and one entry for every question, so two runs can be compared. A judged run also holds each answer's scores and reason. It never holds a key. Answers are saved cut to 1,500 characters. The files are not in git. The layout is written at the top of `results.py`.

When copying is on (`AUDIT_SYNC` is `True` and there is a secret key), every run is also copied to the Supabase table `eval_runs`, so the history survives a lost folder. Create the table once with [`supabase/eval_schema.sql`](../supabase/eval_schema.sql). Without the table, nothing breaks: the files stay, and the next run (or `python -m evals --sync`) copies what is missing.

The Staff Portal's **Evaluation** page reads that table (or the files, when the table cannot be used) and shows the latest scores, how each one moved since the run before, a small chart per score over time, and every run with its questions. It never writes a run.

A run made with `--draft` (the **Test draft** button on the Agent Studio page) records what it tried in `config.draft`. The Evaluation page lists it as "not published" and leaves it out of the scores and charts, and the Agent Studio page compares it with the newest run of the published settings on the same questions.

## One run at a time

Every run spends free Groq tokens, so only one goes at a time. While a run works it keeps `data/evals/status.json`: the lock, and the progress ("question 4 of 10") that the portal shows. A second run is refused while the first has had news in the last 10 minutes. A run that was killed does not block anyone for ever, because after 10 minutes without news the lock is let go.

## Limits

- The search check uses the question as typed. The agent first tidies the question and may search twice, so it can find what the search check misses (a question full of typos, or one about two topics). Run both to see the gap.
- The rules are plain text matches. A right answer in other words can fail a fact, and a wrong answer can pass. The judge helps, but it is a model's opinion: it is the same bigger model that writes the answers, it only sees the evidence the agent had (so it cannot tell if the evidence itself is wrong), and it can be wrong. Read its reasons, and the printed answers.
- Web questions depend on what the search finds that day, so those results change.
- The 37 questions were written together with the knowledge base. They show if something broke, not how the assistant does on real questions.
- Ctrl-C stops a run and saves nothing. A run started from the portal keeps going if the server stops.
