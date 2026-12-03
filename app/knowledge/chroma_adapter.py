"""ChromaDB adapter for a locally indexed corpus.

Configure the database path, collection, and embedding model with environment
variables, then expose ``create_retriever`` through
``REPO_INTELLIGENCE_RETRIEVER=app.knowledge.chroma_adapter:create_retriever``.
"""

import datetime
import os
import math
from pathlib import Path
from typing import Any

DEFAULT_CHROMA_PATH = (
    Path.home() / "OneDrive" / "Desktop" / "Projects" / "RAG" / "Data" / "chroma_db"
)
# Dated index built by RAG/ingest.py (in-force dates) and extended by the upload page.
DEFAULT_COLLECTION = "estonian_forestry_laws_v2"
DEFAULT_EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


class ChromaRetriever:
    """Search an existing Chroma collection using its ingestion embedding model."""

    def __init__(
        self,
        *,
        path: str,
        collection_name: str,
        embedding_model_name: str,
    ) -> None:
        try:
            import chromadb
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            raise RuntimeError(
                "Chroma retrieval requires the optional 'rag' dependencies: "
                "chromadb and sentence-transformers."
            ) from exc

        database_path = Path(path).expanduser()
        if not database_path.is_dir():
            raise ValueError(f"Chroma database directory does not exist: {database_path}")

        self._client = chromadb.PersistentClient(path=str(database_path))
        self._collection = self._client.get_collection(name=collection_name)
        self._embedding_model = SentenceTransformer(embedding_model_name)

    def search(
        self,
        query: str,
        *,
        limit: int = 5,
        act: str | None = None,
        in_force_on: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return ranked passages, optionally limited to one act and/or one in-force date.

        ``act`` is applied inside Chroma as an exact match. ``in_force_on`` (YYYY-MM-DD)
        is applied after the vector search, because Chroma cannot compare date strings.
        Acts with a validity window are kept only if it covers that date. Records with
        no validity dates are dropped, except court rulings (kind "ruling" or the
        Supreme Court records from the first index), which have no in-force dates
        and are never date-filtered.
        """
        if not query.strip():
            return []
        count = self._collection.count()
        if count < 1:
            return []

        wanted = min(max(1, int(limit)), count)
        day = _parse_day(in_force_on)
        fetch = min(count, max(wanted * 10, 50)) if day else wanted
        where = {"act": {"$eq": act.strip()}} if act and act.strip() else None

        encoded = self._embedding_model.encode([query.strip()])
        query_embedding = encoded.tolist() if hasattr(encoded, "tolist") else [list(v) for v in encoded]
        query_kwargs: dict[str, Any] = {
            "query_embeddings": query_embedding,
            "n_results": fetch,
            "include": ["documents", "metadatas", "distances"],
        }
        if where is not None:
            query_kwargs["where"] = where
        result = self._collection.query(**query_kwargs)
        documents = (result.get("documents") or [[]])[0] or []
        metadatas = (result.get("metadatas") or [[]])[0] or []
        distances = (result.get("distances") or [[]])[0] or []

        passages = []
        for index, document in enumerate(documents):
            if not isinstance(document, str) or not document.strip():
                continue
            metadata = metadatas[index] if index < len(metadatas) else {}
            metadata = metadata if isinstance(metadata, dict) else {}
            if day and not _in_force(metadata, day):
                continue
            source_parts = [
                str(metadata[key]).strip()
                for key in ("act", "section", "title")
                if metadata.get(key) is not None and str(metadata[key]).strip()
            ]
            source = " — ".join(source_parts) or "ChromaDB record"
            distance = distances[index] if index < len(distances) else None
            try:
                numeric_distance = float(distance) if distance is not None else None
            except (TypeError, ValueError, OverflowError):
                numeric_distance = None
            score = (
                1.0 / (1.0 + max(0.0, numeric_distance))
                if numeric_distance is not None and math.isfinite(numeric_distance)
                else None
            )
            passages.append({
                "text": document,
                "source": source,
                "score": score,
                "metadata": metadata,
            })
        return passages[:wanted]


    def section(self, act: str, section: str, *, in_force_on: str | None = None) -> list[dict[str, Any]]:
        """Chunks of one section of one act, read by its metadata. This is not a similarity search."""
        if not act or not section:
            return []
        where = {"$and": [{"act": {"$eq": act}}, {"section": {"$eq": str(section)}}]}
        result = self._collection.get(where=where, include=["documents", "metadatas"])
        documents = result.get("documents") or []
        metadatas = result.get("metadatas") or []
        day = _parse_day(in_force_on)
        passages: list[dict[str, Any]] = []
        for index, document in enumerate(documents):
            if not isinstance(document, str) or not document.strip():
                continue
            metadata = metadatas[index] if index < len(metadatas) and isinstance(metadatas[index], dict) else {}
            if day and not _in_force(metadata, day):
                continue
            source_parts = [
                str(metadata[key]).strip()
                for key in ("act", "section", "title")
                if metadata.get(key) is not None and str(metadata[key]).strip()
            ]
            passages.append({
                "text": document,
                "metadata": metadata,
                "source": " — ".join(source_parts) or "ChromaDB record",
                "score": None,
            })
        return passages

    def find_exact(self, text: str) -> list[dict[str, Any]]:
        """Chunks whose stored text contains this string. Exact text search, not similarity."""
        if not text or not text.strip():
            return []
        result = self._collection.get(where_document={"$contains": text.strip()}, include=["documents", "metadatas"])
        documents = result.get("documents") or []
        metadatas = result.get("metadatas") or []
        passages: list[dict[str, Any]] = []
        for index, document in enumerate(documents):
            if not isinstance(document, str) or not document.strip():
                continue
            metadata = metadatas[index] if index < len(metadatas) and isinstance(metadatas[index], dict) else {}
            passages.append({"text": document, "metadata": metadata, "source": metadata.get("source_file") or "", "score": None})
        return passages

def _parse_day(value: str | None) -> str | None:
    """Validate a YYYY-MM-DD date string; empty input means no date filter."""
    if value is None or not str(value).strip():
        return None
    text = str(value).strip()
    try:
        return datetime.date.fromisoformat(text).isoformat()
    except ValueError as exc:
        raise ValueError("in_force_on must be a date in YYYY-MM-DD format.") from exc


def _in_force(metadata: dict[str, Any], day: str) -> bool:
    """True if a record's validity window covers ``day``; court rulings always pass."""
    if metadata.get("kind") == "ruling" or metadata.get("act") == "Supreme Court":
        return True
    start = str(metadata.get("effective_from") or "").strip()
    end = str(metadata.get("effective_to") or "").strip()
    if not start:
        return False
    if start > day:
        return False
    if end and end < day:
        return False
    return True

def create_retriever() -> ChromaRetriever:
    """Create a retriever for the configured local Chroma collection."""
    path = os.environ.get("REPO_INTELLIGENCE_CHROMA_PATH", str(DEFAULT_CHROMA_PATH)).strip()
    collection_name = os.environ.get(
        "REPO_INTELLIGENCE_CHROMA_COLLECTION", DEFAULT_COLLECTION
    ).strip()
    embedding_model_name = os.environ.get(
        "REPO_INTELLIGENCE_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL
    ).strip()
    if not path:
        raise ValueError("Set REPO_INTELLIGENCE_CHROMA_PATH to the Chroma database directory.")
    if not collection_name or not embedding_model_name:
        raise ValueError("Chroma collection and embedding model settings must not be empty.")
    return ChromaRetriever(
        path=path,
        collection_name=collection_name,
        embedding_model_name=embedding_model_name,
    )
