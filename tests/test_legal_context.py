from app.knowledge.legal_context import PROTECTED_QUERY, VERSION_WARNING, build_queries, gather_legal_context


class FakeRetriever:
    """Returns canned passages; act passages are only returned when no date filter is given."""

    def __init__(self, passages, fail=False):
        self.passages = passages
        self.fail = fail
        self.calls = []

    def search(self, query, *, limit=5, act=None, in_force_on=None):
        self.calls.append((query, in_force_on))
        if self.fail:
            raise RuntimeError("index unavailable")
        out = []
        for passage in self.passages:
            meta = passage["metadata"]
            if in_force_on and meta.get("kind") != "ruling" and meta.get("act") != "Supreme Court":
                if not (meta.get("effective_from") and meta["effective_from"] <= in_force_on):
                    continue
            out.append(passage)
        return out[:limit]


ACT = {
    "text": "§ 5. Raieluba. Metsa raiumiseks on vaja raieluba.",
    "source": "Metsaseadus — § 5",
    "score": 0.4,
    "metadata": {"act": "Metsaseadus", "section": "5", "title": "Raieluba",
                 "effective_from": "2026-07-01", "effective_to": "2032-12-31"},
}
RULING = {
    "text": "Court Case / Precedent: Lahend 3-20-1721\nNatura 2000 eelhindamine.",
    "source": "Supreme Court — Lahend 3-20-1721",
    "score": 0.3,
    "metadata": {"act": "Supreme Court", "section": "Lahend 3-20-1721", "title": "Lahend 3-20-1721"},
}


def test_build_queries_uses_felling_type_and_is_unique():
    queries = build_queries({"type": "LR"})
    assert queries[0].startswith("lageraie")
    assert PROTECTED_QUERY in queries
    assert len(queries) == len(set(queries))
    assert not build_queries({"type": "XX"})[0].startswith("lageraie")


def test_groups_acts_and_rulings_separately():
    retriever = FakeRetriever([ACT, RULING])
    result = gather_legal_context(retriever, {"type": "AR"}, in_force_on="2026-11-01")
    assert [a["act"] for a in result["acts"]] == ["Metsaseadus"]
    assert [c["act"] for c in result["court_decisions"]] == ["Supreme Court"]
    assert result["version_warning"] == ""
    assert result["acts"][0]["in_force"] == "2026-07-01 to 2032-12-31"


def test_falls_back_to_current_versions_with_warning():
    retriever = FakeRetriever([ACT, RULING])
    result = gather_legal_context(retriever, {"type": "AR"}, in_force_on="2020-11-03")
    assert result["acts"], "current versions should still be shown"
    assert result["version_warning"] == VERSION_WARNING
    assert result["in_force_on"] == "2020-11-03"


def test_retrieval_errors_are_reported_not_hidden():
    result = gather_legal_context(FakeRetriever([], fail=True), {"type": "LR"}, in_force_on="2020-01-01")
    assert result["status"] == "partial"
    assert result["acts"] == [] and result["court_decisions"] == []
    assert result["errors"]
