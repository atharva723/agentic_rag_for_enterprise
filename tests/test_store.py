import logging
import sys
import threading
import time
import types
from datetime import datetime

import pytest
from langchain_core.documents import Document

from app.config import get_settings
from app.rag import store

from conftest import DIM, FakeApiError, FakeIndex


def pieces(source, *texts, section="Part"):
    return [Document(page_content=t, metadata={"source": source, "section": section}) for t in texts]


def stored_ids(pinecone):
    return sorted(pinecone.live.data.get("test-ns", {}))


def test_first_upload_creates_a_protected_index_and_stores_chunks(pinecone):
    assert store.add_chunks(pieces("a.md", "one", "two")) == 2
    assert len(pinecone.created) == 1
    assert pinecone.created[0]["dimension"] == DIM
    assert pinecone.created[0]["deletion_protection"] == "enabled"
    assert stored_ids(pinecone) == ["a.md::0001", "a.md::0002"]


def test_chunks_keep_their_text_and_clean_metadata(pinecone):
    chunk = Document(page_content="hello", metadata={"source": "a.md", "page": 3, "section": None, "tags": ["x"]})
    store.add_chunks([chunk])
    meta = pinecone.live.data["test-ns"]["a.md::0001"]["metadata"]
    assert {k: v for k, v in meta.items() if k != "ingested_at"} == {"source": "a.md", "page": 3, "text": "hello"}  # no null, no list


def test_the_time_a_file_was_loaded_is_kept_with_every_chunk_and_is_the_same_for_one_upload(pinecone):
    store.add_chunks(pieces("a.md", "one", "two") + pieces("b.md", "other"))
    stamps = {record["metadata"]["ingested_at"] for record in pinecone.live.data["test-ns"].values()}
    assert len(stamps) == 1 and datetime.fromisoformat(stamps.pop()).tzinfo is not None  # one moment, with its time zone


def test_uploading_a_file_again_replaces_its_old_chunks(pinecone):
    store.add_chunks(pieces("a.md", "one", "two", "three") + pieces("b.md", "other"))
    store.add_chunks(pieces("a.md", "new one", "new two"))
    assert stored_ids(pinecone) == ["a.md::0001", "a.md::0002", "b.md::0001"]
    assert pinecone.live.data["test-ns"]["a.md::0001"]["metadata"]["text"] == "new one"


def test_the_new_chunks_are_written_before_the_leftover_old_ones_are_removed(pinecone):
    store.add_chunks(pieces("a.md", "one", "two", "three"))
    pinecone.live.log.clear()
    store.add_chunks(pieces("a.md", "new one"))
    assert pinecone.live.log == [("upsert", 1), ("delete", ["a.md::0002", "a.md::0003"])]
    assert stored_ids(pinecone) == ["a.md::0001"]


def test_a_new_version_that_is_as_long_as_the_old_one_deletes_nothing(pinecone):
    store.add_chunks(pieces("a.md", "one", "two"))
    pinecone.live.log.clear()
    store.add_chunks(pieces("a.md", "new one", "new two", "new three"))
    assert pinecone.live.log == [("upsert", 3)]


def test_a_failed_embedding_changes_nothing(pinecone, monkeypatch):
    store.add_chunks(pieces("a.md", "one", "two", "three"))
    pinecone.live.log.clear()

    def broken(texts, **kwargs):
        raise RuntimeError("the model ran out of memory")

    monkeypatch.setattr(store, "embed", broken)
    with pytest.raises(RuntimeError, match="out of memory"):
        store.add_chunks(pieces("a.md", "new one"))
    assert pinecone.live.log == []  # not a single write
    assert stored_ids(pinecone) == ["a.md::0001", "a.md::0002", "a.md::0003"]
    assert pinecone.live.data["test-ns"]["a.md::0001"]["metadata"]["text"] == "one"


def test_a_failed_write_keeps_the_old_document_searchable(pinecone, monkeypatch):
    store.add_chunks(pieces("a.md", "one", "two", "three"))
    pinecone.live.log.clear()

    def broken(**kwargs):
        raise ConnectionError("Pinecone could not be reached")

    monkeypatch.setattr(pinecone.live, "upsert", broken)
    with pytest.raises(ConnectionError):
        store.add_chunks(pieces("a.md", "new one"))
    assert pinecone.live.log == []  # nothing was deleted either
    assert stored_ids(pinecone) == ["a.md::0001", "a.md::0002", "a.md::0003"]
    assert store.search("two")[0].page_content == "two"


def test_if_removing_the_leftovers_fails_the_upload_fails_and_uploading_again_finishes_the_job(pinecone, monkeypatch):
    store.add_chunks(pieces("a.md", "one", "two", "three"))
    working = pinecone.live.delete

    def broken(**kwargs):
        raise ConnectionError("Pinecone could not be reached")

    monkeypatch.setattr(pinecone.live, "delete", broken)
    with pytest.raises(ConnectionError):
        store.add_chunks(pieces("a.md", "new one"))
    assert pinecone.live.data["test-ns"]["a.md::0001"]["metadata"]["text"] == "new one"  # the new text is in
    assert stored_ids(pinecone) == ["a.md::0001", "a.md::0002", "a.md::0003"]  # the leftovers are not gone yet
    monkeypatch.setattr(pinecone.live, "delete", working)
    store.add_chunks(pieces("a.md", "new one"))
    assert stored_ids(pinecone) == ["a.md::0001"]


def test_leftovers_are_deleted_in_batches_the_api_accepts(pinecone, monkeypatch):
    monkeypatch.setattr(store, "DELETE_BATCH", 2)
    store.add_chunks(pieces("a.md", "1", "2", "3", "4", "5"))
    pinecone.live.log.clear()
    store.add_chunks(pieces("a.md", "new"))
    assert [ids for op, ids in pinecone.live.log if op == "delete"] == [["a.md::0002", "a.md::0003"], ["a.md::0004", "a.md::0005"]]
    assert stored_ids(pinecone) == ["a.md::0001"]


def test_a_file_never_loses_chunks_to_one_whose_name_starts_the_same(pinecone):
    store.add_chunks(pieces("report.md", "one", "two") + pieces("report.md.bak", "old one", "old two"))
    store.add_chunks(pieces("report.md", "new"))
    assert stored_ids(pinecone) == ["report.md.bak::0001", "report.md.bak::0002", "report.md::0001"]


def test_several_files_in_one_upload_each_lose_only_their_own_leftovers(pinecone):
    store.add_chunks(pieces("a.md", "1", "2", "3") + pieces("b.md", "1", "2", "3") + pieces("c.md", "keep"))
    store.add_chunks(pieces("a.md", "new") + pieces("b.md", "new", "new two"))
    assert stored_ids(pinecone) == ["a.md::0001", "b.md::0001", "b.md::0002", "c.md::0001"]


def test_odd_file_names_get_safe_unique_ids(pinecone):
    store.add_chunks(pieces("résumé final.pdf", "x") + pieces("表格.pdf", "y") + pieces("文档.pdf", "z"))
    ids = stored_ids(pinecone)
    assert all(i.isascii() for i in ids)
    assert len(set(ids)) == 3


def test_search_returns_the_best_match_first_with_its_score(pinecone):
    store.add_chunks(
        pieces("vpn.md", "connect to the vpn from home", section="VPN")
        + pieces("wifi.md", "guest wifi password for visitors", section="Wi-Fi")
    )
    best = store.search("how do I connect to the vpn")[0]
    assert best.page_content == "connect to the vpn from home"
    assert best.metadata["source"] == "vpn.md"
    assert best.metadata["section"] == "VPN"
    assert 0 < best.metadata["score"] <= 1
    assert "text" not in best.metadata


def test_search_on_an_empty_namespace_returns_nothing_and_warns(pinecone, caplog):
    store.ensure_index()
    with caplog.at_level(logging.WARNING):
        assert store.search("anything") == []
    assert "looks empty" in caplog.text


def test_chat_search_never_creates_an_index(pinecone):
    with pytest.raises(RuntimeError, match="does not exist"):
        store.search("anything")
    assert pinecone.created == []


def test_a_size_mismatch_stops_with_advice_and_deletes_nothing(pinecone):
    pinecone.live, pinecone.dimension = FakeIndex(), 999
    pinecone.live.data["test-ns"] = {"keep": {"id": "keep", "values": [], "metadata": {}}}
    with pytest.raises(RuntimeError, match="999.*new PINECONE_INDEX_NAME"):
        store.search("anything")
    with pytest.raises(RuntimeError, match="999"):
        store.add_chunks(pieces("a.md", "x"))
    assert pinecone.deleted == []
    assert "keep" in pinecone.live.data["test-ns"]


def test_a_missing_api_key_says_where_to_put_it(pinecone, monkeypatch):
    monkeypatch.setattr(get_settings(), "pinecone_api_key", "")
    with pytest.raises(RuntimeError, match="PINECONE_API_KEY.*\\.env"):
        store.search("anything")


@pytest.mark.parametrize("name", ["My_Index", "UPPER", "-start", "end-", "a" * 46])
def test_a_bad_index_name_is_explained_before_pinecone_sees_it(pinecone, monkeypatch, name):
    monkeypatch.setattr(get_settings(), "pinecone_index_name", name)
    with pytest.raises(RuntimeError, match="not allowed"):
        store.ensure_index()
    assert pinecone.created == []


def test_reset_empties_only_our_namespace(pinecone):
    store.add_chunks(pieces("a.md", "one", "two"))
    pinecone.live.upsert(vectors=[{"id": "x", "values": [], "metadata": {}}], namespace="other-ns")
    store.reset()
    assert store.count() == 0
    assert "x" in pinecone.live.data["other-ns"]


def test_count_reports_the_chunks_in_our_namespace(pinecone):
    store.add_chunks(pieces("a.md", "one", "two", "three"))
    assert store.count() == 3


def test_warm_up_prepares_the_model_and_the_index(pinecone, monkeypatch):
    store.ensure_index()
    asked = []
    monkeypatch.setattr(store, "embed", lambda texts, **kw: asked.append(texts) or [[0.0] * DIM])
    store._index.cache_clear()
    store.warm_up()
    assert asked == [["warm up"]]  # the model was used once
    assert store._index.cache_info().currsize == 1  # and the index is open, so the first question does not open it


def test_warm_up_before_the_first_ingest_says_the_index_is_missing(pinecone):
    with pytest.raises(RuntimeError, match="does not exist"):
        store.warm_up()
    assert pinecone.created == []  # warming up never creates an index


# ---- status(): what the staff System Health page reads ----------------------------------------------------------------------


def test_status_describes_the_index_and_counts_only_our_namespaces_chunks(pinecone):
    store.add_chunks(pieces("a.md", "one", "two", "three"))
    pinecone.live.upsert(vectors=[{"id": "x", "values": [], "metadata": {}}], namespace="other-ns")  # another namespace is not ours to count
    assert store.status() == {
        "index": "test-index", "namespace": "test-ns", "ready": True, "state": "Ready", "dimension": DIM, "chunks": 3, "protected": True,
        "model_loaded": False, "model_dimension": None,
    }  # fmt: skip


def test_status_is_read_only_and_closes_what_it_opened(pinecone):
    store.add_chunks(pieces("a.md", "one"))
    pinecone.live.log.clear()
    created_before = list(pinecone.created)  # the index was made by the setup above, not by status()
    store.status()
    store.status()
    assert pinecone.live.log == [] and pinecone.created == created_before and pinecone.deleted == []  # not a single write
    assert pinecone.live.closed == 2  # it runs every half minute, so a connection left open each time would pile up


def test_status_closes_what_it_opened_even_when_pinecone_fails_midway(pinecone):
    store.ensure_index()
    pinecone.live.stats_error = FakeApiError(503)
    with pytest.raises(FakeApiError):
        store.status()
    assert pinecone.live.closed == 1


def test_status_never_loads_the_embedding_model(pinecone, monkeypatch):
    store.ensure_index()
    asked = []
    monkeypatch.setattr(store, "embed", lambda texts, **kw: asked.append(texts) or [[0.0] * DIM])  # loading the model would go through this
    assert store.status()["model_dimension"] is None
    assert asked == []


def test_status_reads_the_models_vector_size_once_the_model_is_loaded_anyway(pinecone, monkeypatch):
    pinecone.live, pinecone.dimension = FakeIndex(), 999  # an index made for another model
    monkeypatch.setattr(store, "model_loaded", lambda: True)
    found = store.status()
    assert (found["dimension"], found["model_loaded"], found["model_dimension"]) == (999, True, DIM)


def test_an_empty_namespace_has_no_chunks_and_an_index_that_is_not_ready_says_so(pinecone):
    store.ensure_index()
    pinecone.ready, pinecone.state = False, "Initializing"
    found = store.status()
    assert (found["chunks"], found["ready"], found["state"]) == (0, False, "Initializing")


def test_a_missing_index_is_a_plain_problem_and_nothing_is_created(pinecone):
    with pytest.raises(store.IndexProblem, match="does not exist yet.*python -m app.rag.ingest"):
        store.status()
    assert pinecone.created == []


def test_a_missing_key_or_a_bad_index_name_is_a_plain_problem(pinecone, monkeypatch):
    monkeypatch.setattr(get_settings(), "pinecone_api_key", "")
    with pytest.raises(store.IndexProblem, match="PINECONE_API_KEY.*\\.env"):
        store.status()
    monkeypatch.setattr(get_settings(), "pinecone_api_key", "test-key")
    monkeypatch.setattr(get_settings(), "pinecone_index_name", "Bad_Name")
    with pytest.raises(store.IndexProblem, match="not allowed"):
        store.status()


def test_pineones_own_errors_are_let_through_so_the_caller_can_explain_them(pinecone):
    pinecone.describe_error = FakeApiError(401, "bad key")
    with pytest.raises(FakeApiError) as caught:
        store.status()
    assert not isinstance(caught.value, store.IndexProblem)  # only our own plain messages are IndexProblems


# ---- inventory() and delete_document(): what the staff Knowledge Base page reads and does ----------------------------------------


def test_the_inventory_lists_each_file_once_with_its_chunks_title_and_load_time_by_name_in_any_case(pinecone):
    store.add_chunks(
        [Document(page_content="x", metadata={"source": "B.md", "title": "Beta guide"}), Document(page_content="y", metadata={"source": "B.md"}), Document(page_content="z", metadata={"source": "a.md"})]
    )
    found = store.inventory()
    assert [(d["source"], d["chunks"], d["title"]) for d in found["documents"]] == [("a.md", 1, None), ("B.md", 2, "Beta guide")]
    assert all(datetime.fromisoformat(d["updated_at"]) for d in found["documents"]) and found["truncated"] is False
    assert (found["index"], found["chunks"], found["dimension"]) == ("test-index", 3, DIM)  # the facts of status() come with it


def test_a_file_loaded_before_the_time_was_kept_has_none_and_an_id_without_a_file_part_is_its_own_file(pinecone):
    store.ensure_index()
    pinecone.live.upsert(vectors=[{"id": "old.md::0001", "values": [0.0] * DIM, "metadata": {"source": "old.md", "text": "t"}}, {"id": "loose", "values": [0.0] * DIM, "metadata": {"text": "t"}}], namespace="test-ns")
    found = {d["source"]: d for d in store.inventory()["documents"]}
    assert found["old.md"]["updated_at"] is None and found["loose"]["chunks"] == 1  # shown by its id: no name was stored


def test_a_file_with_an_odd_name_is_listed_by_its_real_name_not_its_safe_id(pinecone):
    store.add_chunks(pieces("résumé guide.md", "one", "two"))
    assert [d["source"] for d in store.inventory()["documents"]] == ["résumé guide.md"]
    assert not any("résumé" in i for i in stored_ids(pinecone))  # the ids are plain ASCII, so the name had to come from the metadata


def test_an_empty_namespace_has_no_documents(pinecone):
    store.ensure_index()
    found = store.inventory()
    assert (found["documents"], found["chunks"], found["truncated"]) == ([], 0, False)


def test_a_namespace_bigger_than_the_limit_is_cut_and_says_so(pinecone, monkeypatch):
    store.add_chunks(pieces("a.md", "1", "2", "3") + pieces("b.md", "4", "5"))
    monkeypatch.setattr(store, "LIST_LIMIT", 3)
    found = store.inventory()
    assert found["truncated"] is True and sum(d["chunks"] for d in found["documents"]) == 3
    monkeypatch.setattr(store, "LIST_LIMIT", 5)
    assert store.inventory()["truncated"] is False  # exactly as many chunks as the limit is not "more"


def test_the_names_are_fetched_in_batches_of_one_chunk_per_file(pinecone, monkeypatch):
    store.add_chunks(pieces("a.md", "1", "2") + pieces("b.md", "3") + pieces("c.md", "4") + pieces("d.md", "5") + pieces("e.md", "6"))
    asked = []
    real = pinecone.live.fetch
    pinecone.live.fetch = lambda **kw: asked.append(list(kw["ids"])) or real(**kw)
    monkeypatch.setattr(store, "FETCH_BATCH", 2)
    assert [d["source"] for d in store.inventory()["documents"]] == ["a.md", "b.md", "c.md", "d.md", "e.md"]
    assert asked == [["a.md::0001", "b.md::0001"], ["c.md::0001", "d.md::0001"], ["e.md::0001"]]  # 5 files, not 6 chunks: one is enough to name a file


def test_the_inventory_is_read_only_closes_what_it_opened_and_never_loads_the_model(pinecone, monkeypatch):
    store.add_chunks(pieces("a.md", "one"))
    pinecone.live.log.clear()
    asked = []
    monkeypatch.setattr(store, "embed", lambda texts, **kw: asked.append(texts) or [[0.0] * DIM])
    created_before = list(pinecone.created)
    store.inventory()
    assert pinecone.live.log == [] and pinecone.created == created_before and pinecone.deleted == [] and asked == []
    assert pinecone.live.closed == 1


def test_a_missing_index_is_a_plain_problem_for_the_inventory_too(pinecone):
    with pytest.raises(store.IndexProblem, match="does not exist yet"):
        store.inventory()
    assert pinecone.created == []


def test_deleting_a_file_removes_all_its_chunks_and_no_other_files(pinecone):
    store.add_chunks(pieces("a.md", "1", "2", "3") + pieces("a.md-old.md", "4") + pieces("b.md", "5"))  # a name that starts like another's
    pinecone.live.log.clear()
    assert store.delete_document("a.md") == 3
    assert stored_ids(pinecone) == ["a.md-old.md::0001", "b.md::0001"]
    assert pinecone.live.log == [("delete", ["a.md::0001", "a.md::0002", "a.md::0003"])]


def test_deleting_a_file_that_is_not_there_removes_nothing_and_makes_no_delete_call(pinecone):
    store.add_chunks(pieces("a.md", "1"))
    pinecone.live.log.clear()
    assert store.delete_document("nothing.md") == 0
    assert pinecone.live.log == [] and stored_ids(pinecone) == ["a.md::0001"]


def test_deleting_a_file_with_an_odd_name_works_and_a_big_file_goes_in_batches(pinecone, monkeypatch):
    store.add_chunks(pieces("résumé guide.md", "1", "2", "3", "4", "5") + pieces("b.md", "6"))
    monkeypatch.setattr(store, "DELETE_BATCH", 2)
    pinecone.live.log.clear()
    assert store.delete_document("résumé guide.md") == 5
    assert [len(call[1]) for call in pinecone.live.log] == [2, 2, 1] and stored_ids(pinecone) == ["b.md::0001"]


def test_deleting_never_creates_an_index(pinecone):
    with pytest.raises(RuntimeError, match="does not exist yet"):
        store.delete_document("a.md")
    assert pinecone.created == []


def test_model_loaded_is_false_until_the_model_has_been_loaded_and_asking_never_loads_it(monkeypatch):
    loaded = []
    monkeypatch.setitem(sys.modules, "sentence_transformers", types.SimpleNamespace(SentenceTransformer=lambda name: loaded.append(name) or object()))
    store._load_model.cache_clear()
    try:
        assert store.model_loaded() is False and loaded == []
        store._model()
        assert store.model_loaded() is True and len(loaded) == 1
    finally:
        store._load_model.cache_clear()


def test_two_callers_at_once_load_the_embedding_model_only_once(monkeypatch):
    loaded = []

    class SlowModel:
        def __init__(self, name):
            time.sleep(0.2)  # long enough for the second caller to arrive while the first is loading
            loaded.append(name)

    monkeypatch.setitem(sys.modules, "sentence_transformers", types.SimpleNamespace(SentenceTransformer=SlowModel))
    store._load_model.cache_clear()
    try:
        results = []
        threads = [threading.Thread(target=lambda: results.append(store._model())) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(loaded) == 1 and results[0] is results[1]
    finally:
        store._load_model.cache_clear()
