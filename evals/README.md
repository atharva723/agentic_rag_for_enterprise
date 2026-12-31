# evals/

Scores the assistant: did a change help or hurt? It uses your real keys, so it isn't part of `pytest`.

```
python -m evals                          search check on every company question (free, ~1 minute)
python -m evals Q01 Q19                  only these
python -m evals --agent                  10 sample questions through the whole agent (~30,000 tokens)
python -m evals --agent --judge          plus an AI judge (~40,000)
python -m evals --agent --all            all 38 questions
python -m evals --agent --followups      11 follow-up questions
python -m evals --sync                   copy saved runs to Supabase
```

Also: `--note "..."` labels a run, `--budget N` stops early, `--draft d.json` tries unpublished Agent Studio settings, `--no-save`.

## What is scored

- **Search:** Recall@K (were the right files found?), Precision@K (how many chunks were from them?), MRR (how early was the first right one?).
- **Agent:** did it take the right path, cite the right files, include the key facts, and avoid what it must not say?
- **AI judge (1 to 5):** faithfulness (supported by evidence), relevance, correctness. Faithfulness of 2 or less is a possible hallucination.

Each run is saved in `data/evals/` and copied to Supabase. The portal's Evaluation page shows the history, and its **Run evaluation** button starts a run.

## Files

`__main__.py` (command line), `runner.py`, `judge.py`, `metrics.py` (scoring rules), `report.py`, `results.py` (saving), `status.py` (one run at a time), `questions.json`, `followups.json`.

The questions were written with the documents, so they catch breakage more than real-world quality.
