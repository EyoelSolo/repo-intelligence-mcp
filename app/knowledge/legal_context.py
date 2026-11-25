"""Find the acts and court decisions in the local legal index that bear on one felling notice.

The search is a set of fixed queries built from the notice's facts. Each query is
run against the index; passages are grouped into acts and court decisions. Nothing
here decides whether a notice is lawful: the output is passages to read.
"""

from __future__ import annotations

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
MAX_PER_GROUP = 8
EXCERPT_CHARS = 300
VERSION_WARNING = (
    "No act version in the index was in force on the approval date. "
    "The acts shown are the current versions and are not verified for that date."
)


def build_queries(facts: dict[str, Any]) -> list[str]:
    """Queries for a notice, most specific first, without repeats."""
    queries: list[str] = []
    # The permit's own decision text is the best match for the acts and rulings it relies on.
    decision = " ".join(str(facts.get("decision") or "").split())[:300]
    if decision:
        queries.append(decision)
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


def gather_legal_context(retriever: Any, facts: dict[str, Any], in_force_on: str | None = None) -> dict[str, Any]:
    """Run the notice's queries and group the passages. ``in_force_on`` is the approval date."""
    queries = build_queries(facts)
    groups = {"acts": {"seen": set(), "items": []}, "court_decisions": {"seen": set(), "items": []}}
    errors: list[str] = []
    _collect(retriever, queries, in_force_on, groups, errors)

    version_warning = ""
    if in_force_on and not groups["acts"]["items"]:
        # The index may hold only current act versions. Show them, clearly marked.
        _collect(retriever, queries, None, groups, errors, acts_only=True)
        if groups["acts"]["items"]:
            version_warning = VERSION_WARNING

    for group in groups.values():
        group["items"].sort(key=lambda item: -(item["score"] or 0))
        del group["seen"]
        group["items"] = group["items"][:MAX_PER_GROUP]

    return {
        "status": "partial" if errors else "ok",
        "in_force_on": in_force_on or "",
        "version_warning": version_warning,
        "searched_queries": queries,
        "acts": groups["acts"]["items"],
        "court_decisions": groups["court_decisions"]["items"],
        "errors": errors,
    }
