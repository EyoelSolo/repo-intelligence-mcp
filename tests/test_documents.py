import chromadb
import numpy as np
import pytest

from app.knowledge.chroma_adapter import ChromaRetriever
from app.knowledge.documents import (
    MAX_CHUNK_CHARS,
    DocumentError,
    chunk_act,
    chunk_ruling,
    extract_text,
    index_document,
    list_documents,
)


class StubEmbedder:
    """Deterministic 8-dimensional vectors. Enough to test storage and filters, not relevance."""

    def encode(self, sentences):
        vectors = []
        for sentence in sentences:
            vector = [0.0] * 8
            for index, char in enumerate(sentence.lower()):
                vector[(ord(char) + index) % 8] += 1.0
            vectors.append(vector)
        return np.array(vectors)


def _collection(tmp_path):
    client = chromadb.PersistentClient(path=str(tmp_path / "db"))
    return client.get_or_create_collection(name="test_collection")


ACT_TEXT = (
    "§ 1. Üldsätted\n"
    "Seadus reguleerib metsa majandamist ja metsaressursi kasutamist Eesti Vabariigis.\n\n"
    "§ 2. Mõisted\n"
    "Raiemetsateatis on metsaseaduses sätestatud teade metsa raiumise kohta.\n"
)


def test_chunk_act_splits_on_section_headings():
    chunks = chunk_act(ACT_TEXT)
    assert [c.section for c in chunks] == ["§ 1. Üldsätted", "§ 2. Mõisted"]
    assert chunks[1].text.startswith("§ 2.")


def test_chunk_ruling_stays_under_limit_and_splits():
    paragraph = "Kohus leidis, et menetlus oli õiguspärane ja kaebus jäeti rahuldamata. " * 3
    text = "\n\n".join([paragraph] * 40)
    chunks = chunk_ruling(text)
    assert len(chunks) > 1
    assert all(len(c.text) <= MAX_CHUNK_CHARS for c in chunks)


def test_html_extraction_drops_scripts():
    html = b"<html><script>var x = 1;</script><p>Kohtuotsus on siin.</p></html>"
    text = extract_text("ruling.html", html)
    assert "Kohtuotsus on siin." in text
    assert "var x" not in text


def test_unsupported_and_empty_files_are_rejected():
    with pytest.raises(DocumentError):
        extract_text("image.png", b"not text")
    with pytest.raises(DocumentError):
        extract_text("empty.txt", b"   \n  ")


def test_reupload_replaces_instead_of_duplicating(tmp_path):
    collection = _collection(tmp_path)
    embedder = StubEmbedder()
    first = index_document(collection, embedder, filename="act.txt", data=ACT_TEXT.encode(), kind="act", act="Metsaseadus")
    count_after_first = collection.count()
    second = index_document(collection, embedder, filename="act.txt", data=ACT_TEXT.encode(), kind="act", act="Metsaseadus")
    assert first["replaced_previous_chunks"] == 0
    assert second["replaced_previous_chunks"] == first["chunks"]
    assert collection.count() == count_after_first


def test_ruling_metadata_has_no_in_force_dates(tmp_path):
    collection = _collection(tmp_path)
    index_document(
        collection, StubEmbedder(),
        filename="ruling.txt", data="Kohtuotsus.\n\nKaebus jäeti rahuldamata.".encode(),
        kind="ruling", act="Riigikohus", case_number="3-20-1721", decision_date="2024-05-02",
    )
    docs = list_documents(collection)
    assert len(docs) == 1
    assert docs[0]["kind"] == "ruling"
    assert docs[0]["case_number"] == "3-20-1721"
    assert docs[0]["effective_from"] == ""


def test_invalid_validity_dates_are_rejected(tmp_path):
    collection = _collection(tmp_path)
    with pytest.raises(DocumentError):
        index_document(
            collection, StubEmbedder(), filename="act.txt", data=ACT_TEXT.encode(), kind="act",
            act="Metsaseadus", effective_from="2026-07-01", effective_to="2025-01-01",
        )
    with pytest.raises(DocumentError):
        index_document(
            collection, StubEmbedder(), filename="act.txt", data=ACT_TEXT.encode(), kind="act",
            act="Metsaseadus", effective_from="01.07.2026",
        )


def _retriever(collection):
    retriever = ChromaRetriever.__new__(ChromaRetriever)
    retriever._collection = collection
    retriever._embedding_model = StubEmbedder()
    return retriever


def test_in_force_and_act_filters(tmp_path):
    collection = _collection(tmp_path)
    embedder = StubEmbedder()
    index_document(collection, embedder, filename="forest.txt", data=ACT_TEXT.encode(), kind="act",
                   act="Metsaseadus", effective_from="2026-07-01", effective_to="2032-12-31")
    index_document(collection, embedder, filename="old.txt", data="§ 1. Vana\nVana seadus kehtis varem.".encode(),
                   kind="act", act="OldAct", effective_from="2010-01-01", effective_to="2020-12-31")
    index_document(collection, embedder, filename="ruling.txt", data="Kohtuotsus metsa raiumise kohta.".encode(),
                   kind="ruling", act="Riigikohus")
    retriever = _retriever(collection)

    today = retriever.search("metsa raiumine", limit=10, in_force_on="2026-11-15")
    acts = {p["metadata"]["act"] for p in today}
    assert "Metsaseadus" in acts
    assert "OldAct" not in acts
    assert "Riigikohus" in acts  # rulings are never date-filtered

    only_forest = retriever.search("metsa raiumine", limit=10, act="Metsaseadus")
    assert {p["metadata"]["act"] for p in only_forest} == {"Metsaseadus"}


def test_legacy_records_without_dates_are_dropped_by_date_filter(tmp_path):
    collection = _collection(tmp_path)
    collection.add(ids=["legacy-1"], documents=["Vana akt ilma kehtivuseta."],
                   metadatas=[{"act": "LKS", "section": "1", "title": "Vana"}],
                   embeddings=[[1.0] * 8])
    retriever = _retriever(collection)
    assert retriever.search("akt", limit=5, in_force_on="2026-11-15") == []
    assert len(retriever.search("akt", limit=5)) == 1
