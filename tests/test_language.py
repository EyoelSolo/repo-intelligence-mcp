from app.knowledge.permit_report import permit_report
from app.qwen_loop import DEFAULT_LANGUAGE, new_conversation, normalize_language, system_prompt


def test_default_language_is_english():
    assert DEFAULT_LANGUAGE == "en"
    assert normalize_language(None) == "en"
    assert normalize_language("fr") == "en"
    assert "Answer in English" in new_conversation()[0]["content"]


def test_estonian_option_changes_the_instruction():
    text = system_prompt("et")
    assert "Answer in Estonian" in text
    assert "Answer in English" not in text


def test_report_labels_follow_language():
    payload = {"permit": {"status": "ok", "data": {"type": "LR"}}, "legal": {}}
    assert "**Permit 5000" in permit_report(payload, "5000", "en")
    assert "**Luba 5000" in permit_report(payload, "5000", "et")
