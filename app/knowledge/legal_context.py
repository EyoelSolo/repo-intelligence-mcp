"""Find the acts and court decisions in the local legal index that bear on one felling notice.

The search is a set of fixed queries built from the notice's facts. Each query is
run against the index; passages are grouped into acts and court decisions. Nothing
here decides whether a notice is lawful: the output is passages to read.
"""

from __future__ import annotations

import re

from typing import Any

# Estonian names for the Cumulus felling types (LR, HR, AR, UR).
FELLING_TERMS = {
    "LR": "lageraie",
    "HR": "harvendusraie",
    "AR": "varjestusraie",
    "UR": "uuendusraie",
}
BASE_QUERIES = [
    "metsateatis raieluba metsaseadus raie",
    "keskkonnamõju eelhindamine metsa raiumine",
]
PROTECTED_QUERY = "Natura 2000 piiranguvöönd kaitseala raie eelhindamine"
PASSAGES_PER_QUERY = 5
MAX_REFERENCES = 6
MAX_PER_GROUP = 8
MAX_GENERAL_ACTS = 3
EXCERPT_CHARS = 300
VERSION_WARNING = (
    "No act version in the index was in force on the approval date. "
    "The acts shown are the current versions and are not verified for that date."
)


# Act names as they appear in permit reasons, in Estonian or English, mapped to the index's act codes.
ACT_PATTERNS = (
    (re.compile(r"metsaseadus\w*|forest act", re.IGNORECASE), "Metsaseadus"),
    (re.compile(r"looduskaitseseadus\w*|nature conservation act|\bLKS\b", re.IGNORECASE), "LKS"),
    (re.compile(r"keskkonnamõju\s+hindamise\w*|environmental impact assessment\w*|\bKeHJS\b", re.IGNORECASE), "KeHJS"),
)
# A section sign or the word "Section", followed by the number.
SECTION_MARK = re.compile(r"(?:§|\bsection\b)\s*(\d{1,3})\b", re.IGNORECASE)
ACT_WINDOW = 80
CITED_CHARS = 900


def _act_near(text: str, start: int, end: int) -> str | None:
    """The act named closest before the section mark, or else closest after it."""
    before = text[max(0, start - ACT_WINDOW):start]
    last: tuple[int, str] | None = None
    for pattern, code in ACT_PATTERNS:
        for match in pattern.finditer(before):
            if last is None or match.end() > last[0]:
                last = (match.end(), code)
    if last:
        return last[1]
    after = text[end:end + ACT_WINDOW]
    first: tuple[int, str] | None = None
    for pattern, code in ACT_PATTERNS:
        for match in pattern.finditer(after):
            if first is None or match.start() < first[0]:
                first = (match.start(), code)
    return first[1] if first else None


def cited_sections(text: str) -> list[dict[str, str]]:
    """Acts and sections a decision text cites, e.g. 'Section 41 of the Forest Act' -> Metsaseadus § 41."""
    text = " ".join((text or "").split())
    found: list[dict[str, str]] = []
    for match in SECTION_MARK.finditer(text):
        act = _act_near(text, match.start(), match.end())
        if act is None:
            continue
        label = f"{act} § {match.group(1)}"
        if all(item["label"] != label for item in found):
            found.append({"act": act, "section": match.group(1), "label": label})
        if len(found) >= MAX_REFERENCES:
            break
    return found


def cited_references(text: str) -> list[str]:
    return [item["label"] for item in cited_sections(text)]


def build_queries(facts: dict[str, Any]) -> list[str]:
    """Queries for a notice, most specific first, without repeats."""
    queries: list[str] = []
    decision = " ".join(str(facts.get("decision") or "").split())
    # Then the reason text as a whole.
    if decision:
        queries.append(decision[:300])
    term = FELLING_TERMS.get(str(facts.get("type") or "").strip().upper())
    if term:
        queries.append(f"{term} metsateatis raieluba metsaseadus")
    queries.extend(BASE_QUERIES)
    queries.append(PROTECTED_QUERY)
    seen: set[str] = set()
    unique = []
    for query in queries:
        if query not in seen:
            seen.add(query)
            unique.append(query)
    return unique


def _is_ruling(meta: dict[str, Any]) -> bool:
    return meta.get("kind") == "ruling" or meta.get("act") == "Supreme Court"


def _item(passage: dict[str, Any], query: str) -> dict[str, Any]:
    meta = passage.get("metadata") if isinstance(passage.get("metadata"), dict) else {}
    text = str(passage.get("text") or "")
    return {
        "act": meta.get("act") or "",
        "section": meta.get("section") or "",
        "title": meta.get("title") or "",
        "decision_date": meta.get("decision_date") or "",
        "case_number": meta.get("case_number") or "",
        "in_force": f"{meta.get('effective_from') or '?'} to {meta.get('effective_to') or 'open'}" if not _is_ruling(meta) else "",
        "source": passage.get("source") or "",
        "score": passage.get("score"),
        "matched_query": query,
        "excerpt": text[:EXCERPT_CHARS],
    }


def _collect(retriever: Any, queries: list[str], in_force_on: str | None, groups: dict[str, dict[str, Any]], errors: list[str], acts_only: bool = False) -> None:
    for query in queries:
        try:
            if in_force_on:
                passages = retriever.search(query, limit=PASSAGES_PER_QUERY, in_force_on=in_force_on)
            else:
                passages = retriever.search(query, limit=PASSAGES_PER_QUERY)
        except Exception as exc:
            errors.append(f"{query}: {type(exc).__name__}")
            continue
        for passage in passages:
            meta = passage.get("metadata") if isinstance(passage.get("metadata"), dict) else {}
            if acts_only and _is_ruling(meta):
                continue
            key = str(passage.get("text") or "")[:120]
            group = groups["court_decisions" if _is_ruling(meta) else "acts"]
            if key not in group["seen"]:
                group["seen"].add(key)
                group["items"].append(_item(passage, query))


def _in_force_label(passage: dict[str, Any]) -> str:
    meta = passage.get("metadata") if isinstance(passage.get("metadata"), dict) else {}
    if not meta.get("effective_from") and not meta.get("effective_to"):
        return ""
    return f"in force {meta.get('effective_from') or '?'} to {meta.get('effective_to') or 'open'}"


def _lookup_cited(retriever: Any, decision: str, in_force_on: str | None, errors: list[str]) -> list[dict[str, Any]]:
    """Read the text of each section the reason cites, straight from the index by act and section."""
    lookup = getattr(retriever, "section", None)
    entries: list[dict[str, Any]] = []
    for ref in cited_sections(decision):
        entry: dict[str, Any] = {**ref, "passages": [], "version_note": "", "note": ""}
        if lookup is None:
            entry["note"] = "The local index does not support section lookup."
            entries.append(entry)
            continue
        try:
            passages = lookup(ref["act"], ref["section"], in_force_on=in_force_on)
            if not passages and in_force_on:
                passages = lookup(ref["act"], ref["section"])
                if passages:
                    entry["version_note"] = "Only versions not in force on the approval date are indexed; not verified for that date."
        except Exception as exc:
            errors.append(f"{ref['label']}: {type(exc).__name__}")
            passages = []
        if not passages:
            entry["note"] = "Not found in the local index."
        entry["passages"] = [
            {
                "text": " ".join(str(p.get("text") or "").split())[:CITED_CHARS],
                "in_force": _in_force_label(p),
                "source": p.get("source") or "",
            }
            for p in passages[:3]
        ]
        entries.append(entry)
    return entries


def _exact_matches(retriever: Any, number: str) -> list[dict[str, Any]]:
    """Passages that contain the permit number as a whole number, with the file they came from."""
    finder = getattr(retriever, "find_exact", None)
    if finder is None or not number:
        return []
    pattern = re.compile(rf"(?<!\d){re.escape(number)}(?!\d)")
    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for passage in finder(number):
        text = str(passage.get("text") or "")
        match = pattern.search(text)
        if not match:
            continue
        meta = passage.get("metadata") if isinstance(passage.get("metadata"), dict) else {}
        excerpt = " ".join(text[max(0, match.start() - 250):match.end() + 250].split())
        key = (str(meta.get("source_file") or ""), excerpt[:120])
        if key in seen:
            continue
        seen.add(key)
        items.append({
            "kind": "ruling" if _is_ruling(meta) else "act",
            "title": meta.get("title") or "",
            "act": meta.get("act") or "",
            "section": meta.get("section") or "",
            "case_number": meta.get("case_number") or "",
            "decision_date": meta.get("decision_date") or "",
            "source_file": meta.get("source_file") or "",
            "excerpt": excerpt,
        })
    return items


def gather_legal_context(retriever: Any, facts: dict[str, Any], in_force_on: str | None = None) -> dict[str, Any]:
    """Read the sections the reason cites, then run the notice's queries. ``in_force_on`` is the approval date."""
    decision = " ".join(str(facts.get("decision") or "").split())
    queries = build_queries(facts)
    groups = {"acts": {"seen": set(), "items": []}, "court_decisions": {"seen": set(), "items": []}}
    errors: list[str] = []
    cited = _lookup_cited(retriever, decision, in_force_on, errors)
    _collect(retriever, queries, in_force_on, groups, errors)
    try:
        exact = _exact_matches(retriever, str(facts.get("number") or "").strip())
    except Exception as exc:
        exact = []
        errors.append(f"exact number search: {type(exc).__name__}")

    version_warning = ""
    if in_force_on and not groups["acts"]["items"]:
        # The index may hold only current act versions. Show them, clearly marked.
        _collect(retriever, queries, None, groups, errors, acts_only=True)
        if groups["acts"]["items"]:
            version_warning = VERSION_WARNING
    if any(entry["version_note"] for entry in cited):
        version_warning = version_warning or VERSION_WARNING

    for group in groups.values():
        group["items"].sort(key=lambda item: -(item["score"] or 0))
        del group["seen"]
    # With citations found, the general matches are a short extra list, not the main answer.
    general_limit = MAX_GENERAL_ACTS if cited else MAX_PER_GROUP
    groups["acts"]["items"] = groups["acts"]["items"][:general_limit]
    groups["court_decisions"]["items"] = groups["court_decisions"]["items"][:MAX_PER_GROUP]

    return {
        "status": "partial" if errors else "ok",
        "reason_references": [entry["label"] for entry in cited],
        "cited_sections": cited,
        "exact_matches": exact,
        "in_force_on": in_force_on or "",
        "version_warning": version_warning,
        "searched_queries": queries,
        "acts": groups["acts"]["items"],
        "court_decisions": groups["court_decisions"]["items"],
        "errors": errors,
    }
