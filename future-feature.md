# Future features

Planned for later. Nothing on this list is built yet.

## 1. Hybrid search, with adjustable weights

- **What:** search by meaning (as today) and by exact words together, and choose how much each one counts. It helps with error codes and product names.
- **Needs:** the Pinecone index compares by `cosine`. Mixing both kinds of search in one Pinecone index needs `dotproduct`, so a new index and loading the documents again.
- **Where:** `app/rag/store.py`.
- **Check first:** run `python -m evals` before and after, to see that answers really improve.

## 2. Re-ranker, with a cut-off score

- **What:** a second, more careful model puts the found pieces in a better order and drops the ones under a score.
- **Needs:** `CrossEncoder` from `sentence-transformers` (already installed) or Pinecone's rerank service. Either adds time to every question.
- **Where:** after the company document search, before the evidence check (`app/agent/nodes/retriever.py`).

## 3. Close open sign-ups in Supabase

- **What:** today anyone who opens the login page can create an account.
- **How:** Supabase dashboard → Authentication → Sign In / Providers → turn off **Allow new users to sign up**. Then add people under Authentication → Users.
- **Also:** hide **Create Account** on the login page (`ui/login/`). The Health page stops warning about open sign-ups.

## 4. Agent Studio: what is still to add

Editing prompts, models and numbers is built, with testing a draft, publish and roll back.

- **When 1 (hybrid search) is built:** edit on the page how much each kind of search counts (the weights).
- **When 2 (re-ranker) is built:** switch it on or off on the page, and edit its cut-off score.
- **How, for both:** add each setting to `app/studio.py` and to its step in `app/control/agent_map.py`, so it is tested, published, rolled back and recorded like the others. Numbers there are whole numbers today, so decimal weights and scores need a small addition.
