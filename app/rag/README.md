# rag/

Puts documents in and finds them again.

| File | What it does |
|---|---|
| `ingest.py` | Reads pdf, txt, md and docx, cuts them into ~900-character chunks by heading, and stores them |
| `store.py` | The only file that talks to Pinecone. Makes the embeddings, searches, adds, deletes |

`file → load → chunk → store.add_chunks → Pinecone`

## Set up Pinecone (free)

1. Sign up at https://app.pinecone.io and create an API key.
2. Put it in `.env` as `PINECONE_API_KEY=...`
3. `python -m app.rag.ingest` (creates the index, downloads the ~130 MB model)
4. Check: `python -m app.rag.store "How do I connect to the VPN from home?"`

`python -m app.rag.ingest some/folder` loads another folder. `--reset` empties the namespace first.

## Good to know

- A re-uploaded file is stored fully before old leftover chunks are removed, so a failed upload never loses the old version.
- The **index** is the database; the **namespace** is a folder in it. Ingest and chat must use the same pair.
- The embedding model is `BAAI/bge-small-en-v1.5` (384 numbers). Changing it needs a new index name and re-loading.
- Free plan: 5 indexes, 2 GB, AWS `us-east-1`.
