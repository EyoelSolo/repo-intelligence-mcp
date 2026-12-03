"""A plain report for one permit: its details, the acts its reason cites with their text,
other matches, and court rulings. The report is built from the lookup result, not written by a model."""

from __future__ import annotations

import json
import re
from typing import Any

LABELS = {
    "en": {
        "permit": "Permit",
        "type": "Type",
        "area": "Area",
        "approved": "Approved",
        "not_given": "not given",
        "reason": "Reason given in the permit",
        "not_loaded": "The permit facts were not loaded from the Cumulus server ({detail}).",
        "cited_heading": "1. Acts cited in the reason",
        "no_cited": "The reason does not cite an act with a section number that the index recognises.",
        "text_in_books": "Text in the legal books, Estonian original ({dates}):",
        "dates_missing": "dates not recorded",
        "not_found": "Not found in the local index.",
        "note": "Note",
        "other_heading": "2. Other acts the reason text matched",
        "other_intro": "These matched by wording, not because the reason cites them. Excerpts are Estonian originals.",
        "no_other": "No other act matched.",
        "rulings_heading": "3. Court rulings",
        "no_ruling": (
            "No court ruling was found in the local index for this notice. The index is small, "
            "so this does not mean that no ruling exists."
        ),
        "court_decision": "Court decision",
        "original": "Estonian original",
        "case": "case",
        "notes": "Notes",
        "failed_searches": "Some searches failed",
        "exact_heading": "3. Court rulings that name permit {number}",
        "document": "Found in document",
        "no_exact": "No court ruling in the knowledge base names permit {number}.",
        "not_found_permit": "Permit {number} was not found in the Cumulus permit register. No facts, acts or court rulings are reported for it. Check the number.",
        "permit_error": "Permit {number} could not be checked: {detail}.",
        "footer": "Permit facts come from the public register. This report shows the text to read; it is not a legal finding.",
    },
    "et": {
        "permit": "Luba",
        "type": "Liik",
        "area": "Ala",
        "approved": "Kinnitatud",
        "not_given": "puudub",
        "reason": "Loa põhjendus",
        "not_loaded": "Loa andmeid ei laaditud Cumulus-serverist ({detail}).",
        "cited_heading": "1. Põhjenduses viidatud seadused",
        "no_cited": "Põhjenduses ei ole viidatud sätet, mida register tunneb.",
        "text_in_books": "Tekst seadusest, algkeeles ({dates}):",
        "dates_missing": "kehtivusaegu ei ole märgitud",
        "not_found": "Kohalikus indeksis ei leitud.",
        "note": "Märkus",
        "other_heading": "2. Muud sätted, mis põhjenduse tekstiga sobisid",
        "other_intro": "Need sobisid sõnastuse järgi, mitte seetõttu, et põhjendus neile viitab.",
        "no_other": "Muid sätteid ei sobinud.",
        "rulings_heading": "3. Kohtulahendid",
        "no_ruling": (
            "Selle teate kohta ei leitud kohalikust indeksist kohtulahendit. Indeks on väike, "
            "seega ei tähenda see, et lahendit ei ole."
        ),
        "court_decision": "Kohtulahend",
        "original": "algkeeles",
        "case": "asi",
        "notes": "Märkused",
        "failed_searches": "Osa otsinguid ebaõnnestus",
        "exact_heading": "3. Kohtulahendid, mis nimetavad luba {number}",
        "document": "Leitud dokumendist",
        "no_exact": "Kohtulahendit, mis nimetaks luba {number}, teadmusbaasis ei ole.",
        "not_found_permit": "Luba {number} ei leitud Cumuluse loaregistrist. Loa andmeid, seadusi ega kohtulahendeid sellele ei esitata. Kontrolli numbrit.",
        "permit_error": "Luba {number} ei saanud kontrollida: {detail}.",
        "footer": "Loa andmed tulevad avalikust registrist. See aruanne näitab lugemiseks tekste; see ei ole õiguslik hinnang.",
    },
}
NO_RULING = LABELS["en"]["no_ruling"]


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def _permit_state(permit: dict[str, Any]) -> tuple[str, str]:
    """('found' | 'not_found' | 'error', detail) for a permit lookup envelope."""
    data = permit.get("data")
    if permit.get("status") == "ok" and isinstance(data, dict) and data and "error" not in data:
        return "found", ""
    detail = _clean(permit.get("error") or permit.get("text") or (json.dumps(data, ensure_ascii=False) if data else ""))
    if re.search(r"not found|no permit|ei leitud|404", detail, re.IGNORECASE):
        return "not_found", detail
    if permit.get("status") == "ok" and not data:
        return "not_found", ""
    return "error", detail or str(permit.get("status") or "no answer")


def permit_report(payload: dict[str, Any], notice: str, language: str = "en") -> str:
    L = LABELS["et" if language == "et" else "en"]
    permit = payload.get("permit") if isinstance(payload.get("permit"), dict) else {}
    legal = payload.get("legal") if isinstance(payload.get("legal"), dict) else {}
    data = permit.get("data") if isinstance(permit.get("data"), dict) else {}
    state, detail = _permit_state(permit)
    if state == "not_found":
        return L["not_found_permit"].format(number=notice)
    if state == "error":
        return L["permit_error"].format(number=notice, detail=detail)

    lines = [f"**{L['permit']} {notice}**"]

    if permit.get("status") == "ok" and data:
        lines += [
            f"- {L['type']}: {data.get('type') or data.get('workCode') or L['not_given']}",
            f"- {L['area']}: {_clean(data.get('area')) or L['not_given']}",
            f"- {L['approved']}: {_clean(data.get('approvedAt'))[:10] or L['not_given']}",
        ]
        reason = _clean(data.get("decision_text_excerpt"))
        if reason:
            lines += ["", f"**{L['reason']}**", reason]
    else:
        detail = permit.get("error") or permit.get("status") or "no answer"
        lines.append(L["not_loaded"].format(detail=detail))

    cited = legal.get("cited_sections") or []
    lines += ["", f"**{L['cited_heading']}**"]
    if not cited:
        lines.append(L["no_cited"])
    for entry in cited:
        lines += ["", f"**{entry.get('label')}**"]
        passages = entry.get("passages") or []
        if passages:
            first = passages[0]
            lines.append(L["text_in_books"].format(dates=first.get("in_force") or L["dates_missing"]))
            lines.append(f"> {first.get('text')}")
        else:
            lines.append(entry.get("note") or L["not_found"])
        if entry.get("version_note"):
            lines.append(f"{L['note']}: {entry['version_note']}")

    others = legal.get("acts") or []
    lines += ["", f"**{L['other_heading']}**"]
    if others:
        lines.append(L["other_intro"])
        for act in others:
            lines.append(f"- {act.get('act') or 'Act'} § {act.get('section') or '?'}: {_clean(act.get('excerpt'))[:200]}")
    else:
        lines.append(L["no_other"])

    exact = [item for item in (legal.get("exact_matches") or []) if item.get("kind") == "ruling"]
    lines += ["", f"**{L['exact_heading'].format(number=notice)}**"]
    if exact:
        for item in exact:
            heading = item.get("title") or L["court_decision"]
            case = f" ({L['case']} {item['case_number']})" if item.get("case_number") else ""
            date = f", {item['decision_date']}" if item.get("decision_date") else ""
            lines.append(f"- {heading}{case}{date}")
            lines.append(f"  {L['document']}: {item.get('source_file') or 'not recorded'}")
            lines.append(f"  > {_clean(item.get('excerpt'))} ({L['original']})")
    else:
        lines.append(L["no_exact"].format(number=notice))

    notes = []
    if legal.get("version_warning"):
        notes.append(legal["version_warning"])
    if legal.get("errors"):
        notes.append(f"{L['failed_searches']}: " + "; ".join(legal["errors"]))
    if legal.get("status") == "not checked" and legal.get("reason"):
        notes.append(legal["reason"])
    if notes:
        lines += ["", f"**{L['notes']}**"] + [f"- {note}" for note in notes]

    lines += ["", L["footer"]]
    return "\n".join(lines)
