from app.knowledge.legal_context import _exact_matches
from app.knowledge.permit_report import permit_report


def _payload(exact=None):
    return {
        "permit": {"status": "ok", "data": {
            "type": "LR", "area": "Test area", "approvedAt": "2026-10-01T10:00:00Z",
            "decision_text_excerpt": "Section 41 (8¹) of the Forest Act applies.",
        }},
        "legal": {
            "cited_sections": [{
                "label": "Metsaseadus § 41", "note": "", "version_note": "",
                "passages": [{"text": "§ 41. Metsateatis esitamine.", "in_force": "in force 2026-07-01 to open"}],
            }],
            "acts": [{"act": "KeHJS", "section": "12", "excerpt": "Some general match."}],
            "exact_matches": exact or [],
            "version_warning": "", "errors": [],
        },
    }


def test_report_shows_cited_act_text_and_no_exact_ruling():
    text = permit_report(_payload(), "50001258296")
    assert text.startswith("**Permit 50001258296**")
    assert "**Metsaseadus § 41**" in text
    assert "> § 41. Metsateatis esitamine." in text
    assert "No court ruling in the knowledge base names permit 50001258296." in text


def test_report_shows_exact_ruling_with_its_document():
    exact = [{"kind": "ruling", "title": "Lahend 3-20-605", "case_number": "3-20-605",
              "decision_date": "2020-09-07", "source_file": "lahend_3-20-605.pdf",
              "excerpt": "metsateatis nr 50001258296 registreeriti"}]
    text = permit_report(_payload(exact), "50001258296")
    assert "Lahend 3-20-605 (case 3-20-605), 2020-09-07" in text
    assert "lahend_3-20-605.pdf" in text
    assert "metsateatis nr 50001258296 registreeriti" in text


def test_missing_permit_says_so_and_stops():
    payload = {"permit": {"status": "error", "error": "Permit not found"}, "legal": {}}
    text = permit_report(payload, "50001258296")
    assert "was not found in the Cumulus permit register" in text
    assert "Acts cited" not in text


def test_other_failures_say_they_could_not_be_checked():
    payload = {"permit": {"status": "not checked", "error": "timeout"}, "legal": {}}
    assert "could not be checked: timeout" in permit_report(payload, "50001258296")


class _FinderRetriever:
    def __init__(self, passages):
        self._passages = passages

    def find_exact(self, text):
        return self._passages


def test_exact_match_is_a_whole_number():
    passages = [
        {"text": "Otsus metsateatis 50001258296 kohta.", "metadata": {"act": "KeHJS", "kind": "ruling", "source_file": "a.pdf"}},
        {"text": "Number 500012582961 is a different notice.", "metadata": {"act": "KeHJS", "source_file": "b.pdf"}},
    ]
    matches = _exact_matches(_FinderRetriever(passages), "50001258296")
    assert len(matches) == 1
    assert matches[0]["source_file"] == "a.pdf" and matches[0]["kind"] == "ruling"
