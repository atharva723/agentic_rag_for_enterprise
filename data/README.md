# data/

Files the app reads or creates.

- `kb/` - the company IT knowledge base: documents written for the fictional NovaRetail (made with the prompt in `../docs/kb-generation-prompt.md`). This is the folder `python -m app.rag.ingest` loads (`kb_dir` in `app/config.py`). Subfolders such as `batch-1/` are read too.
- `uploads/` - made when the app runs. Documents uploaded by staff. Not in git. Deleting a document on the Knowledge Base page does not remove its file from here.
- `audit.db` - made when the first question is asked (not at start-up). SQLite log of every question (how it went, how long it took, tokens, decision path, evidence) and every upload attempt and deletion. It is also copied to Supabase in the background (see `../supabase/README.md`), and a record stays here until it has been copied, so nothing is lost if Supabase is down. It is not a text file, so read it in the Staff Portal (Overview, Sessions and Knowledge Base) or with a SQLite viewer. Not in git.
- `studio.db` - made when something is first published on the Agent Studio page: the numbered versions of the prompts, models and numbers. Delete it to go back to the code and `.env`. Not in git.
- `evals/` - made when you run `python -m evals`, or press **Run evaluation** on the Staff Portal's Evaluation page. One JSON file for each scored run: the scores and how every question went (`eval_dir` in `app/config.py`). While a run works it also keeps `status.json` (the lock that allows one run at a time, and the progress the portal shows), and a run started from the portal writes what it printed to `last-run.log`. The runs are also copied to the Supabase table `eval_runs` when it exists. Not in git. See [`../evals/README.md`](../evals/README.md).

`kb/` is only the source material. Once ingest has stored it in Pinecone, the app answers from Pinecone and never reads `kb/` again.

`kb/` has no README on purpose. The loader indexes every `.md` file in it, so a README there would end up in the knowledge base.
