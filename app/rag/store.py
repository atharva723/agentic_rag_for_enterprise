"""Pinecone and embeddings. The only file that talks to the vector database."""
import hashlib
import logging
import re
import threading
from datetime import datetime, timezone
from functools import lru_cache

from langchain_core.documents import Document
from pinecone import Pinecone, ServerlessSpec

from app import studio
from app.config import get_settings

log = logging.getLogger(__name__)

CLOUD, REGION = "aws", "us-east-1"  # the only place the free Pinecone plan can run
BATCH = 100  # chunks per upload request
DELETE_BATCH = 1000  # ids per delete request (the most Pinecone takes)
FETCH_BATCH = 100  # ids per fetch request, when the staff page asks what the files are called
LIST_LIMIT = 20_000  # the most chunk ids read to list the files. A bigger namespace is cut there, and the page says so
CHUNKS_SHOWN = 200  # the most chunks of one file the staff page shows


class IndexProblem(RuntimeError):
    """The index cannot be used and the reason is ours to explain: no key, a name that is not allowed, or no such index. Only status(),
    inventory() and document_chunks() raise it. The message is plain text and never holds a key."""


# ---- embeddings -------------------------------------------------------------


_loading = threading.Lock()


def _model():
    # The warm-up at start-up and a first question can arrive together. The second waits here instead of loading a second copy.
    with _loading:
        return _load_model()


@lru_cache
def _load_model():
    from sentence_transformers import SentenceTransformer  # slow to import, so only when first needed

    name = get_settings().embedding_model
    log.info("Loading embedding model %s (the first run downloads it)", name)
    return SentenceTransformer(name)


def embed(texts: list[str], *, query: bool = False) -> list[list[float]]:
    """Turn texts into vectors. Use query=True for a user's question, False for document chunks."""
    model = _model()
    encode = model.encode_query if query else model.encode_document
    return encode(texts, normalize_embeddings=True, batch_size=32, show_progress_bar=False).tolist()


@lru_cache
def _size() -> int:
    """How many numbers the model puts in each vector (384 for bge-small)."""
    return len(embed(["size check"])[0])


# ---- the index --------------------------------------------------------------


@lru_cache
def _pc() -> Pinecone:
    key = get_settings().pinecone_api_key
    if not key:
        raise RuntimeError("PINECONE_API_KEY is missing. Put it in .env (see app/rag/README.md).")
    return Pinecone(api_key=key)


def _index_name() -> str:
    name = get_settings().pinecone_index_name
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,43}[a-z0-9])?", name):
        raise RuntimeError(
            f"PINECONE_INDEX_NAME '{name}' is not allowed. Use lowercase letters, digits and - only "
            "(at most 45 characters, and no - at the start or the end)."
        )
    return name


def ensure_index() -> None:
    """Create the index if it is missing. Only ingest calls this, so a typo in the name can't make chat build one."""
    name = _index_name()
    if _pc().indexes.exists(name):
        return
    log.info("Creating Pinecone index '%s' (%d numbers per vector, cosine, %s %s)", name, _size(), CLOUD, REGION)
    _pc().indexes.create(
        name=name,
        vector_type="dense",
        dimension=_size(),
        metric="cosine",
        spec=ServerlessSpec(cloud=CLOUD, region=REGION),
        deletion_protection="enabled",  # Pinecone refuses to delete it until you switch this off in the console
    )


@lru_cache
def _index():
    """Open the existing index and check that it fits the embedding model. Never deletes or changes anything."""
    name = _index_name()
    if not _pc().indexes.exists(name):
        raise RuntimeError(f"Pinecone index '{name}' does not exist yet. Create it by running: python -m app.rag.ingest")
    info = _pc().indexes.describe(name)
    if info.dimension != _size():
        raise RuntimeError(
            f"Index '{name}' stores {info.dimension}-number vectors, but the embedding model "
            f"'{get_settings().embedding_model}' makes {_size()}-number ones. Nothing was changed. "
            "Set a new PINECONE_INDEX_NAME in .env (the next ingest creates it), or delete the old index "
            "yourself in the Pinecone console (switch off its deletion protection first)."
        )
    return _pc().index(host=info.host)


def _has_chunks(index, namespace: str) -> bool:
    summary = (index.describe_index_stats().namespaces or {}).get(namespace)
    return bool(summary and summary.vector_count)


def model_loaded() -> bool:
    """Is the embedding model already in memory? It loads in the background after start-up. Asking never loads it."""
    return _load_model.cache_info().currsize > 0


def _describe():
    """The index's name, the Pinecone client and what describe() says. Raises IndexProblem (a plain message) when there is no key, the index
    name is not allowed or the index does not exist. Pinecone's own errors (a refused key, no network) are let through for the caller."""
    try:
        name, pc = _index_name(), _pc()
    except RuntimeError as exc:  # the name is not allowed, or there is no key
        raise IndexProblem(str(exc)) from exc
    try:
        info = pc.indexes.describe(name)
    except Exception as exc:
        if getattr(exc, "status_code", None) == 404:
            raise IndexProblem(f"Pinecone index '{name}' does not exist yet. Create it by running: python -m app.rag.ingest") from exc
        raise
    return name, pc, info


def _facts(name: str, info, counts: dict) -> dict:
    namespace = get_settings().pinecone_namespace
    in_namespace = counts.get(namespace)
    loaded = model_loaded()
    return {
        "index": name,
        "namespace": namespace,
        "ready": bool(getattr(info.status, "ready", False)),
        "state": getattr(info.status, "state", None),
        "dimension": info.dimension,
        "chunks": in_namespace.vector_count if in_namespace else 0,
        "protected": getattr(info, "deletion_protection", None) == "enabled",
        "model_loaded": loaded,
        "model_dimension": _size() if loaded else None,
    }


def status() -> dict:
    """Read-only facts about the index, for the staff health page. Nothing is created, changed or deleted.

    The embedding model is never loaded for this (that takes about 20 seconds and a lot of memory), so `model_dimension` is filled in only
    once the model is loaded anyway, and is None until then. Raises IndexProblem like inventory() does."""
    name, pc, info = _describe()
    with pc.index(host=info.host) as index:  # closed again at the end: this runs every half minute, so it must not leave connections open
        counts = index.describe_index_stats().namespaces or {}
    return _facts(name, info, counts)


def _prefix_of(chunk_id: str) -> str:
    """"<file>::0003" belongs to "<file>". An id without the "::" is its own file."""
    return chunk_id.rpartition("::")[0] or chunk_id


def _documents(index, namespace: str) -> tuple[list[dict], bool]:
    """One entry per file stored, read from the chunks: {"source", "title", "chunks", "updated_at"}. Only reads. The ids of the namespace are
    listed (an id says which file a chunk belongs to), then one chunk per file is fetched for the file's own name, title and the time it was
    loaded (None for a file loaded before the time was kept). The second value is True when the namespace holds more than LIST_LIMIT
    chunks: the list is then cut, and says so."""
    chunks: dict[str, int] = {}  # file id prefix -> how many chunks it has
    first: dict[str, str] = {}  # file id prefix -> the id of its first chunk
    seen, cut = 0, False
    for page in index.list(namespace=namespace):
        for vector in page.vectors:
            seen += 1
            if seen > LIST_LIMIT:
                cut = True
                break
            prefix = _prefix_of(vector.id)
            chunks[prefix] = chunks.get(prefix, 0) + 1
            first[prefix] = min(vector.id, first.get(prefix, vector.id))
        if cut:
            break
    ids = list(first.values())
    described: dict[str, dict] = {}
    for start in range(0, len(ids), FETCH_BATCH):
        for vector in index.fetch(ids=ids[start : start + FETCH_BATCH], namespace=namespace).vectors.values():
            described[_prefix_of(vector.id)] = vector.metadata or {}
    documents = []
    for prefix, count in chunks.items():
        meta = described.get(prefix, {})  # a file deleted between listing and fetching has no metadata: it is shown by its id
        documents.append(
            {
                "source": meta["source"] if isinstance(meta.get("source"), str) and meta["source"] else prefix,
                "title": meta["title"] if isinstance(meta.get("title"), str) and meta["title"] else None,
                "chunks": count,
                "updated_at": meta["ingested_at"] if isinstance(meta.get("ingested_at"), str) else None,
            }
        )
    return sorted(documents, key=lambda d: d["source"].lower()), cut


def inventory() -> dict:
    """What the staff Knowledge Base page shows: status() plus {"documents": [...], "truncated": bool} (see _documents). Only reads.
    Raises IndexProblem (a plain message) when there is no key, the index name is not allowed or the index does not exist."""
    name, pc, info = _describe()
    with pc.index(host=info.host) as index:
        counts = index.describe_index_stats().namespaces or {}
        documents, truncated = _documents(index, get_settings().pinecone_namespace)
    return {**_facts(name, info, counts), "documents": documents, "truncated": truncated}


def document_chunks(source: str) -> tuple[list[dict], bool]:
    """The pieces one file was split into, in order: [{"number", "label", "page", "text"}]. The second value is True when the file has more
    than CHUNKS_SHOWN, and the list is cut. Only reads. A file that is not there has no pieces. Raises IndexProblem like inventory()."""
    _, pc, info = _describe()
    namespace = get_settings().pinecone_namespace
    with pc.index(host=info.host) as index:
        ids = sorted(_stored_ids(index, namespace, [source]))
        found = {}
        for start in range(0, min(len(ids), CHUNKS_SHOWN), FETCH_BATCH):
            found.update(index.fetch(ids=ids[start : min(start + FETCH_BATCH, CHUNKS_SHOWN)], namespace=namespace).vectors)
    pieces = []
    for number, chunk_id in enumerate(ids[:CHUNKS_SHOWN], start=1):
        meta = (found[chunk_id].metadata or {}) if chunk_id in found else {}
        label = " > ".join(str(meta[key]) for key in ("title", "section", "subsection") if meta.get(key))
        pieces.append({"number": number, "label": label, "page": meta.get("page"), "text": str(meta.get("text", ""))})
    return pieces, len(ids) > CHUNKS_SHOWN


# ---- read and write ---------------------------------------------------------


def warm_up() -> None:
    """Load the embedding model and open the index now, so the first question does not wait for them (about 20 seconds)."""
    embed(["warm up"])  # the slow part: it imports PyTorch and loads the model
    _index()


def search(query: str, k: int | None = None) -> list[Document]:
    """Return the k most similar chunks (default: top_k, as published on the Agent Studio page or set in .env). Each has a "score" in its metadata."""
    s = get_settings()
    result = _index().query(
        vector=embed([query], query=True)[0], top_k=k or studio.value("top_k"), namespace=s.pinecone_namespace, include_metadata=True
    )
    docs = []
    for match in result.matches:
        meta = dict(match.metadata or {})
        docs.append(Document(page_content=meta.pop("text", ""), metadata={**meta, "score": round(match.score, 4)}))
    if not docs:
        log.warning(
            "Search found nothing: namespace '%s' in index '%s' looks empty. Run: python -m app.rag.ingest",
            s.pinecone_namespace,
            s.pinecone_index_name,
        )
    return docs


def _id_prefix(source: str) -> str:
    """A file name made safe for a Pinecone id (ASCII only). Odd names get a short hash so two never collide."""
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", source)
    return safe if safe == source else f"{safe}-{hashlib.sha1(source.encode()).hexdigest()[:6]}"


def _stored_ids(index, namespace: str, sources) -> list[str]:
    """The ids already stored for these files. An id is "<file>::<number>", so "<file>::" finds the chunks of that file and of no other."""
    return [v.id for source in sources for page in index.list(prefix=f"{_id_prefix(source)}::", namespace=namespace) for v in page.vectors]


def add_chunks(chunks: list[Document]) -> int:
    """Embed and store chunks. A file uploaded again replaces its old chunks, so nothing goes stale or doubles up.

    The order protects the document that is already there: embed first (the step most likely to fail), write the new chunks over the old
    ones, and only then delete the old chunks nothing replaced (the new version is shorter). A failure on the way leaves the old chunks
    in place and searchable, and the upload is reported as failed. Keep this order."""
    if not chunks:
        return 0
    ensure_index()
    index, namespace = _index(), get_settings().pinecone_namespace
    vectors = embed([c.page_content for c in chunks])
    before = _stored_ids(index, namespace, {c.metadata["source"] for c in chunks})
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")  # when these files were loaded: the staff page shows it
    numbers: dict[str, int] = {}
    records = []
    for chunk, vector in zip(chunks, vectors):
        source = chunk.metadata["source"]
        numbers[source] = n = numbers.get(source, 0) + 1
        meta = {k: v for k, v in chunk.metadata.items() if isinstance(v, (str, int, float, bool))}  # no nulls or lists
        records.append({"id": f"{_id_prefix(source)}::{n:04d}", "values": vector, "metadata": {**meta, "ingested_at": stamp, "text": chunk.page_content}})
    index.upsert(vectors=records, namespace=namespace, batch_size=BATCH, show_progress=False)
    written = {r["id"] for r in records}
    leftover = [i for i in before if i not in written]
    for start in range(0, len(leftover), DELETE_BATCH):
        index.delete(ids=leftover[start : start + DELETE_BATCH], namespace=namespace)
    return len(records)


def delete_document(source: str) -> int:
    """Remove one file from the knowledge base: all its chunks, and no other file's (an id is "<file>::<number>"). Returns how many chunks
    were removed, 0 when there is no such file. The original file is not touched, so loading it again brings it back. Never creates the index."""
    index, namespace = _index(), get_settings().pinecone_namespace
    ids = _stored_ids(index, namespace, [source])
    for start in range(0, len(ids), DELETE_BATCH):
        index.delete(ids=ids[start : start + DELETE_BATCH], namespace=namespace)
    return len(ids)


def reset() -> None:
    """Delete every chunk in our namespace. The index itself stays."""
    ensure_index()
    index, namespace = _index(), get_settings().pinecone_namespace
    if _has_chunks(index, namespace):
        index.delete(delete_all=True, namespace=namespace)


def count() -> int:
    """How many chunks are stored in our namespace (the number can lag a few seconds after an upload)."""
    summary = (_index().describe_index_stats().namespaces or {}).get(get_settings().pinecone_namespace)
    return summary.vector_count if summary else 0


if __name__ == "__main__":
    # python -m app.rag.store                  shows what is stored
    # python -m app.rag.store "your question"  also shows the best matches
    import sys

    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    logging.getLogger("app").setLevel(logging.INFO)  # show our own progress; keep the Pinecone and HTTP chatter quiet
    s = get_settings()
    print(f"index: {s.pinecone_index_name} | namespace: {s.pinecone_namespace} | model: {s.embedding_model}")
    print(f"chunks stored: {count()}")
    if len(sys.argv) > 1:
        for doc in search(" ".join(sys.argv[1:])):
            m = doc.metadata
            print(f"  {m['score']:.3f}  {m['source']}  >  {m.get('section') or m.get('title', '')}")
