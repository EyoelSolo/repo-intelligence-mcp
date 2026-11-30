from app.knowledge.permit_report import NO_RULING, permit_report


def _payload():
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
            "court_decisions": [],
            "version_warning": "", "errors": [],
        },
    }


def test_report_starts_with_permit_and_shows_cited_act_text():
    text = permit_report(_payload(), "50001258296")
    assert text.startswith("**Permit 50001258296**")
    assert "**Metsaseadus § 41**" in text
    assert "> § 41. Metsateatis esitamine." in text
    assert text.index("Acts cited in the reason") < text.index("Other acts")
    assert NO_RULING in text


def test_report_says_when_permit_facts_failed():
    payload = {"permit": {"status": "error", "error": "timeout"}, "legal": {}}
    text = permit_report(payload, "50001258296")
    assert "not loaded from the Cumulus server (timeout)" in text
