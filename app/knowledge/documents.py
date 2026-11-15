"""Chunk uploaded acts and court rulings and add them to the local Chroma collection.

Uploads are replaced, not duplicated: the same file uploaded again under the same
act name removes its earlier chunks first, so re-running an upload is safe.
"""

from __future__ import annotations

import datetime
import hashlib
import io
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_CHUNK_CHARS = 1_800
OVERLAP_CHARS = 200
MIN_CHUNK_CHARS = 20
MAX_ACT_NAME_CHARS = 120

KIND_ACT = "act"
KIND_RULING = "ruling"
KIND_FOLDERS = {KIND_ACT: "acts", KIND_RULING: "court_rulings"}
SUPPORTED_EXTENSIONS = (".txt", ".md", ".html", ".htm", ".xml", ".akt", ".pdf")

# Estonian acts number their sections with the section sign: "§ 5. Title".
ACT_HEADING = re.compile(r"^[ \t]*§[ \t]*\d+[^\n]*$", re.MULTILINE)


class DocumentError(ValueError):
    """An upload that cannot be indexed. The message is shown to the user."""


@dataclass(frozen=True)
class Chunk:
    text: str
    section: str


def decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1257"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


class _HTMLText(HTMLParser):
    _BLOCK_TAGS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self._skip += 1
        elif tag in self._BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"} and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def _html_text(text: str) -> str:
    parser = _HTMLText()
    parser.feed(text)
    parser.close()
    return "".join(parser.parts)


def _pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise DocumentError("PDF upload needs the pypdf package (install the ui extra).") from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [page.extract_text() or "" for page in reader.pages]
    except Exception as exc:
        raise DocumentError("Could not read the PDF.") from exc
    return "\n\n".join(pages)


def _xml_text(data: bytes) -> str:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise DocumentError("Could not parse the XML file.") from exc
    sections = root.findall(".//{*}paragrahv")
    if not sections:
        return "\n".join(part.strip() for part in root.itertext() if part.strip())
    blocks = []
    for paragraph in sections:
        number = paragraph.find(".//{*}paragrahvNr")
        title = paragraph.find(".//{*}pealkiri")
        label = f"§ {number.text.strip()}" if number is not None and number.text else "§"
        if title is not None and title.text:
            label += f". {title.text.strip()}"
        body = " ".join(part.strip() for part in paragraph.itertext() if part.strip())
        blocks.append(f"{label}\n{body}")
    return "\n\n".join(blocks)


def extract_text(filename: str, data: bytes) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        allowed = ", ".join(SUPPORTED_EXTENSIONS)
        raise DocumentError(f"Unsupported file type '{suffix or 'none'}'. Use one of: {allowed}.")
    if suffix == ".pdf":
        text = _pdf_text(data)
    elif suffix in {".html", ".htm"}:
        text = _html_text(decode_text(data))
    elif suffix in {".xml", ".akt"}:
        text = _xml_text(data)
    else:
        text = decode_text(data)
    text = _normalize_newlines(text).strip()
    if not text:
        raise DocumentError("No text found in the file. A scanned PDF needs OCR first.")
    return text


def _split_long(block: str, size: int = MAX_CHUNK_CHARS, overlap: int = OVERLAP_CHARS) -> list[str]:
    block = block.strip()
    if len(block) <= size:
        return [block]
    parts: list[str] = []
    current = ""
    for paragraph in re.split(r"\n\s*\n", block):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        while len(paragraph) > size:
            if current:
                parts.append(current)
                current = ""
            parts.append(paragraph[:size])
            paragraph = paragraph[size - overlap:]
        if current and len(current) + 2 + len(paragraph) > size:
            parts.append(current)
            current = paragraph
        else:
            current = f"{current}\n\n{paragraph}" if current else paragraph
    if current:
        parts.append(current)
    return parts


def chunk_act(text: str) -> list[Chunk]:
    """Split an act at its section headings; long sections are split further."""
    matches = list(ACT_HEADING.finditer(text))
    pieces: list[tuple[str, str]] = []
    if not matches:
        pieces.append(("full text", text))
    else:
        first = matches[0].start()
        if text[:first].strip():
            pieces.append(("preamble", text[:first]))
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            pieces.append((match.group(0).strip()[:120], text[match.start():end]))
    chunks = []
    for label, body in pieces:
        for part in _split_long(body):
            if len(part) >= MIN_CHUNK_CHARS:
                chunks.append(Chunk(text=part, section=label))
    return chunks


def chunk_ruling(text: str) -> list[Chunk]:
    """Group paragraphs into passages of about MAX_CHUNK_CHARS, carrying one paragraph over."""
    blocks: list[str] = []
    for paragraph in re.split(r"\n\s*\n", text):
        if paragraph.strip():
            blocks.extend(_split_long(paragraph))
    groups: list[list[str]] = []
    current: list[str] = []
    length = 0
    for block in blocks:
        if current and length + len(block) + 2 > MAX_CHUNK_CHARS:
            groups.append(current)
            carry = current[-1] if len(current[-1]) <= MAX_CHUNK_CHARS // 4 else ""
            current = [carry] if carry else []
            length = len(carry)
        current.append(block)
        length += len(block) + 2
    if current:
        groups.append(current)
    chunks = []
    for number, group in enumerate(groups, start=1):
        joined = "\n\n".join(group)
        if len(joined) >= MIN_CHUNK_CHARS:
            chunks.append(Chunk(text=joined, section=f"part {number}"))
    return chunks


def _valid_day(value: str | None, field: str) -> str:
    text = (value or "").strip()
    if not text:
        return ""
    try:
        return datetime.date.fromisoformat(text).isoformat()
    except ValueError as exc:
        raise DocumentError(f"{field} must be a date as YYYY-MM-DD.") from exc


def open_collection(path: str | Path, name: str):
    """Open (or create) the Chroma collection the MCP server reads."""
    import chromadb

    client = chromadb.PersistentClient(path=str(Path(path).expanduser()))
    return client.get_or_create_collection(name=name)


def index_document(
    collection: Any,
    embedder: Any,
    *,
    filename: str,
    data: bytes,
    kind: str,
    act: str,
    title: str = "",
    effective_from: str = "",
    effective_to: str = "",
    decision_date: str = "",
    case_number: str = "",
    archive_root: Path | None = None,
) -> dict[str, Any]:
    """Chunk one uploaded file, embed it and store it. Returns a summary for the caller."""
    if kind not in KIND_FOLDERS:
        raise DocumentError("kind must be 'act' or 'ruling'.")
    act = (act or "").strip()
    if not act:
        raise DocumentError("Name the act (or the court) before uploading.")
    if len(act) > MAX_ACT_NAME_CHARS:
        raise DocumentError(f"The name must be {MAX_ACT_NAME_CHARS} characters or fewer.")
    if not data:
        raise DocumentError("The file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise DocumentError(f"The file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")

    # Acts carry in-force dates; court rulings carry a decision date and case number.
    if kind == KIND_ACT:
        effective_from = _valid_day(effective_from, "effective_from")
        effective_to = _valid_day(effective_to, "effective_to")
        if effective_from and effective_to and effective_to < effective_from:
            raise DocumentError("effective_to is before effective_from.")
        decision_date = ""
        case_number = ""
    else:
        effective_from = ""
        effective_to = ""
        decision_date = _valid_day(decision_date, "decision_date")

    text = extract_text(filename, data)
    chunks = chunk_act(text) if kind == KIND_ACT else chunk_ruling(text)
    if not chunks:
        raise DocumentError("No passages were found in the file.")

    sha = hashlib.sha256(data).hexdigest()
    act_tag = hashlib.sha1(act.encode("utf-8")).hexdigest()[:8]
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).name)[:120] or "upload"
    title = (title or "").strip()[:200] or Path(filename).stem
    uploaded_at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")

    where = {"$and": [{"source_sha256": {"$eq": sha}}, {"act": {"$eq": act}}]}
    replaced = len(collection.get(where=where, include=[])["ids"])
    if replaced:
        collection.delete(where=where)

    ids, documents, metadatas = [], [], []
    for index, chunk in enumerate(chunks):
        ids.append(f"{sha[:16]}-{act_tag}-{index:04d}")
        documents.append(chunk.text)
        metadatas.append({
            "act": act,
            "section": chunk.section,
            "title": title,
            "kind": kind,
            "effective_from": effective_from,
            "effective_to": effective_to,
            "decision_date": decision_date,
            "case_number": (case_number or "").strip()[:120],
            "source_file": safe_name,
            "source_sha256": sha,
            "uploaded_at": uploaded_at,
            "chunk_index": index,
        })
    vectors = embedder.encode(documents)
    vectors = vectors.tolist() if hasattr(vectors, "tolist") else [list(v) for v in vectors]
    collection.add(ids=ids, documents=documents, metadatas=metadatas, embeddings=vectors)

    saved_as = ""
    if archive_root is not None:
        folder = Path(archive_root) / KIND_FOLDERS[kind]
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{sha[:12]}_{safe_name}"
        if not target.exists():
            target.write_bytes(data)
        saved_as = str(target)

    return {
        "kind": kind,
        "act": act,
        "title": title,
        "chunks": len(chunks),
        "replaced_previous_chunks": replaced,
        "source_sha256": sha,
        "saved_original": saved_as,
    }


def list_documents(collection: Any) -> list[dict[str, Any]]:
    """Group indexed chunks back into documents for the UI."""
    got = collection.get(include=["metadatas"])
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for meta in got.get("metadatas") or []:
        if not isinstance(meta, dict):
            continue
        act = str(meta.get("act") or "")
        sha = str(meta.get("source_sha256") or "")
        key = (sha or "index", act)
        kind = str(meta.get("kind") or ("ruling" if act == "Supreme Court" else "act"))
        group = groups.setdefault(key, {
            "kind": kind,
            "act": act,
            "title": str(meta.get("title") or ""),
            "source_file": str(meta.get("source_file") or ""),
            "uploaded_at": str(meta.get("uploaded_at") or ""),
            "effective_from": str(meta.get("effective_from") or ""),
            "effective_to": str(meta.get("effective_to") or ""),
            "decision_date": str(meta.get("decision_date") or ""),
            "case_number": str(meta.get("case_number") or ""),
            "chunks": 0,
        })
        group["chunks"] += 1
    return sorted(groups.values(), key=lambda g: (g["kind"], g["act"], g["title"]))
