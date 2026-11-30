"""A plain report for one permit: its details, the acts its reason cites with their text,
other matches, and court rulings. The report is built from the lookup result, not written by a model."""

from __future__ import annotations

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
        "footer": "Loa andmed tulevad avalikust registrist. See aruanne näitab lugemiseks tekste; see ei ole õiguslik hinnang.",
    },
}
NO_RULING = LABELS["en"]["no_ruling"]


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def permit_report(payload: dict[str, Any], notice: str, language: str = "en") -> str:
    L = LABELS["et" if language == "et" else "en"]
    permit = payload.get("permit") if isinstance(payload.get("permit"), dict) else {}
    legal = payload.get("legal") if isinstance(payload.get("legal"), dict) else {}
    data = permit.get("data") if isinstance(permit.get("data"), dict) else {}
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

    rulings = legal.get("court_decisions") or []
    lines += ["", f"**{L['rulings_heading']}**"]
    if rulings:
        for ruling in rulings:
            heading = ruling.get("title") or L["court_decision"]
            case = f" ({L['case']} {ruling['case_number']})" if ruling.get("case_number") else ""
            lines.append(f"- {heading}{case}: {_clean(ruling.get('excerpt'))[:300]} ({L['original']})")
    else:
        lines.append(L["no_ruling"])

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
