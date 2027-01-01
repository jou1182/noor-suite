"""The final review report in the JoUReady constitution v3.1 JSON schema (section 8), built from the
earlier stages: the booklet registers (stage 2), the people's marks, the consistency check, the review
findings, the company vault and the closing pack. No model call.

Rules taken from the constitution:
* every item left unjudged (PD) becomes MS at issue time, and the verification line says so;
* gates go in `criteria` (kind "gate") and again in `mandatory`;
* `mandatory` holds M items only, `compliance` holds S, D and E; no item in both;
* the weighted score and points at risk are not written: the template computes them.
"""

from __future__ import annotations

import re
from datetime import date

VERDICTS = ("جاهز للتقديم", "يحتاج تعديلات طفيفة", "يحتاج تعديلات جوهرية", "غير جاهز")
BAD = ("MS", "NC", "CT")


def build(tender: dict, regs: dict, marks: dict, sheet: dict, consistency: dict | None, pack: dict,
          findings: list[dict], coverage: dict | None = None) -> dict:
    def status_of(item_id: str) -> str:
        return (marks.get(item_id) or {}).get("status") or "MS"

    unjudged = [i for i in ([c["id"] for c in regs.get("criteria", [])] + [g["id"] for g in regs.get("gates", [])]
                            + [q["id"] for q in regs.get("requirements", [])]) if not (marks.get(i) or {}).get("status")]
    criteria = [{"id": g["id"], "name": g["name"], "kind": "gate", "status": status_of(g["id"]), "ref": g.get("loc", "")}
                for g in regs.get("gates", [])]
    for c in regs.get("criteria", []):
        m = marks.get(c["id"]) or {}
        item = {"id": c["id"], "name": c["name"], "kind": "weighted", "weight": c["weight"], "basis": "رسمي",
                "ref": c.get("loc", ""), "status": status_of(c["id"])}
        if m.get("score") is not None:
            item["score"] = m["score"]
        else:
            item["score"] = 0
            item["justification"] = "[افتراض] مفيش درجة متسجلة، فاتحسبت صفر لحد ما حد يقيّمه."
        criteria.append(item)
    mandatory, compliance = [], []
    for g in regs.get("gates", []):
        mandatory.append({"id": g["id"], "criterion": g["id"], "requirement": g["name"], "rfp_ref": g.get("loc", ""),
                          "status": status_of(g["id"]), "action": "يتقفل قبل التقديم." if status_of(g["id"]) in BAD else ""})
    for q in regs.get("requirements", []):
        row = {"id": q["id"], "requirement": q["text"], "rfp_ref": q.get("loc", ""), "status": status_of(q["id"])}
        if q.get("criterion") and q["criterion"] != "—":
            row["criterion"] = q["criterion"]
        if q["type"] == "M":
            mandatory.append(row)
        else:
            compliance.append({**row, "type": q["type"]})
    alerts = [{"text": f"شرط عبور {g['id']} حكمه {status_of(g['id'])}: {g['name'][:160]}", "ref": g.get("loc", ""),
               "related": g["id"]} for g in regs.get("gates", []) if status_of(g["id"]) in BAD]
    alerts += [{"text": f"متطلب إلزامي {q['id']} حكمه {status_of(q['id'])}", "ref": q.get("loc", ""), "related": q["id"]}
               for q in regs.get("requirements", []) if q["type"] == "M" and status_of(q["id"]) in BAD]
    for f in (consistency or {}).get("findings", []):
        if f["severity"] == "high":
            alerts.append({"text": f["text"], "ref": "فحص التناسق", "related": ""})
    weighted = sum(c["weight"] * c["score"] / 100 for c in criteria if c["kind"] == "weighted")
    pass_mark = regs.get("passing_mark")
    any_partial = any(r["status"] in ("PC", "MS") for r in compliance)
    if alerts and any(a["related"] for a in alerts):
        verdict = VERDICTS[3]
    elif pass_mark is not None and weighted < pass_mark:
        verdict = VERDICTS[2]
    elif alerts or any_partial:
        verdict = VERDICTS[1]
    else:
        verdict = VERDICTS[0]
    reqs, gates = regs.get("requirements", []), regs.get("gates", [])
    verification = (f"تم الحكم على {len(reqs)} من {len(reqs)} متطلب و{len(regs.get('boq', []))} من "
                    f"{len(regs.get('boq', []))} بند BOQ و{len(gates)} من {len(gates)} شرط عبور — لا يوجد بند بلا حكم"
                    + (f" ({len(unjudged)} بند اتحوّل من «لسه» إلى MS)." if unjudged else "."))
    top = sorted((r for r in sheet.get("rows", []) if r["at_risk"] > 0), key=lambda r: -r["at_risk"])[:3]
    actions = [{"priority": "P1" if b["prio"] == 1 else "P2", "action": f"{b['what'].rstrip('.')}. {b['next']}"}
               for b in pack["board"]]
    return {
        "meta": {"project": tender["title"], "owner": tender["issuing_entity"], "tender_no": tender["etimad_ref"] or tender["tender_id"],
                 "sector": tender["project_type"] or "", "review_date": date.today().isoformat(), "mode": "full",
                 "criteria_source": "سجلات الكراسة المستخرجة في منصة النور", "technical_pass_mark": pass_mark,
                 "tech_fin_split": regs.get("split") or ""},
        "verdict": {"status": verdict, "estimated_score": round(weighted, 1), "score_basis": "تقديري",
                    "summary": verification,
                    "top_fixes": [a["action"] for a in actions[:5]],
                    "top_strengths": [c["name"] for c in criteria if c["kind"] == "weighted" and c["status"] == "FC"][:3],
                    "at_risk_top": [f"{r['id']} {r['name'][:80]} ({r['at_risk']:g})" for r in top]},
        "alerts": alerts, "criteria": criteria, "mandatory": mandatory, "compliance": compliance,
        "boq": [{"id": b["id"], "description": b.get("name", "")[:200], "status": status_of(b["id"])}
                for b in regs.get("boq", [])],
        "documents": [{"name": m["name"][:160], "required": True, "status": "NA",
                       "note": "تذكير خارج التقييم الفني (D-04 وD-46)."} for m in regs.get("reminders", [])],
        "actions": actions,
        "notes": {"criteria_table": regs.get("notes", []),
                  "personnel": [f"{a['role']}: {a['status']}" for a in pack.get("alternatives", [])],
                  "review_findings": [f"{f['criterion_id']}: {f['message'][:160]}" for f in findings if f.get("result") != "match"],
                  "coverage": {k: v["covered"] for k, v in (coverage or {}).items()}},
        "unjudged": unjudged,
    }


FERN, CREAM, FONT = "4A7C59", "FDFBF3", "Tajawal"


_ISO_DATE = re.compile(r"(?<![\d\u2066])(\d{4}-\d{2}-\d{2})(?![\d\u2069])")


def _ltr_dates(text: str) -> str:
    """Wrap ISO dates in a left-to-right isolate: inside a right-to-left run Word and LibreOffice
    otherwise show 2027-01-20 as 20-01-2027."""
    return _ISO_DATE.sub("\u2066\\1\u2069", text or "")


def house_doc():
    """A blank Word document in the owner's house style (Tajawal, fern-green headings and table headers
    with white text, cream page, right-to-left) and its helpers: (doc, heading, para, table, save)."""
    import io

    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    doc = Document()
    bg = OxmlElement("w:background")
    bg.set(qn("w:color"), CREAM)
    doc.element.insert(0, bg)
    doc.settings.element.append(OxmlElement("w:displayBackgroundShape"))
    style = doc.styles["Normal"]
    style.font.name = FONT
    style.font.size = Pt(11)
    style.element.rPr.rFonts.set(qn("w:cs"), FONT)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)

    def rtl(par):
        # No explicit jc="right": LibreOffice and some Word builds read it as "end" in a right-to-left
        # paragraph and push Arabic to the left; the bidi paragraph starts on the right by itself.
        par.alignment = None
        ppr = par._p.get_or_add_pPr()
        if ppr.find(qn("w:bidi")) is None:
            ppr.insert_element_before(OxmlElement("w:bidi"), "w:adjustRightInd", "w:snapToGrid", "w:spacing",
                                      "w:ind", "w:jc", "w:outlineLvl", "w:rPr", "w:sectPr", "w:pPrChange")
        for run in par.runs:
            run.font.name = FONT
            run.text = _ltr_dates(run.text)
            run._r.get_or_add_rPr().append(OxmlElement("w:rtl"))
        return par

    def heading(text, level=1):
        par = doc.add_heading(text, level)
        for run in par.runs:
            run.font.color.rgb = RGBColor.from_string(FERN)
            run.font.name = FONT
        return rtl(par)

    def para(text):
        return rtl(doc.add_paragraph(text))

    def table(headers, rows):
        t = doc.add_table(rows=1, cols=len(headers))
        t.style = "Table Grid"
        tbl_pr = t._tbl.tblPr
        tbl_pr.append(OxmlElement("w:bidiVisual"))
        for cell, text in zip(t.rows[0].cells, headers, strict=True):
            shd = OxmlElement("w:shd")
            shd.set(qn("w:val"), "clear")
            shd.set(qn("w:fill"), FERN)
            cell._tc.get_or_add_tcPr().append(shd)
            cell.text = ""
            run = cell.paragraphs[0].add_run(text)
            run.font.bold = True
            run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
            rtl(cell.paragraphs[0])
        for row in rows:
            cells = t.add_row().cells
            for cell, text in zip(cells, row, strict=True):
                cell.text = str(text if text is not None else "—")
                rtl(cell.paragraphs[0])
        return t

    def save() -> bytes:
        buf = io.BytesIO()
        doc.save(buf)
        return buf.getvalue()

    # The Title style draws a blue rule under it; make it the house green.
    for bdr in doc.styles["Title"].element.iter(qn("w:bottom")):
        bdr.set(qn("w:color"), FERN)
    para.rtl = rtl   # for callers that add their own paragraphs (titles, lists)
    return doc, heading, para, table, save


def to_docx(rep: dict) -> bytes:
    """The final report as a Word file in the owner's house style: Tajawal, fern-green headings and table
    headers with white text, cream page background, right-to-left."""
    from docx.shared import RGBColor

    doc, heading, para, table, save = house_doc()
    rtl = para.rtl
    m, v = rep["meta"], rep["verdict"]
    title = doc.add_heading(f"تقرير المراجعة الفنية: {m['project']}", 0)
    for run in title.runs:
        run.font.color.rgb = RGBColor.from_string(FERN)
    rtl(title)
    # One fact per line: a wrapped line splits the date and reverses its parts in right-to-left text.
    para(f"الجهة: {m['owner']}")
    para(f"رقم المنافسة: {m['tender_no']}")
    para(f"تاريخ المراجعة: {m['review_date']}")
    heading("الملخص التنفيذي")
    para(f"الحكم العام: {v['status']}")
    para(f"الدرجة الفنية الموزونة (تقديري): {v['estimated_score']}"
         + (f" · الحد الأدنى للنجاح: {m['technical_pass_mark']}" if m.get("technical_pass_mark") is not None else ""))
    para(v["summary"])
    if v.get("at_risk_top"):
        heading("أعلى المعايير في الدرجات المعرّضة للخطر", 2)
        for t in v["at_risk_top"]:
            para("• " + t)
    if v.get("top_fixes"):
        heading("أهم التعديلات الفورية", 2)
        for t in v["top_fixes"]:
            para("• " + t)
    if rep["alerts"]:
        heading("تنبيهات الاستبعاد")
        for a in rep["alerts"]:
            para("• " + a["text"])
    heading("المعايير وشروط العبور")
    table(["المرجع", "المعيار", "النوع", "الوزن", "الدرجة", "الحكم"],
          [(c["id"], c["name"], "شرط عبور" if c["kind"] == "gate" else "مرجّح", c.get("weight"), c.get("score"),
            c["status"]) for c in rep["criteria"]])
    coverage = (rep.get("notes") or {}).get("coverage") or {}
    if coverage:
        heading("تغطية المعايير في العرض", 2)
        para("فحص كلمات من غير ذكاء اصطناعي: هل في فقرة في العرض بتتكلم عن المعيار؟ مش بيقيّم الجودة.")
        table(["المرجع", "المعيار", "في العرض"],
              [(c["id"], c["name"], "موجود" if coverage[c["id"]] else "مش لاقيين له فقرة")
               for c in rep["criteria"] if c["kind"] == "weighted" and c["id"] in coverage])
    if rep["mandatory"]:
        heading("المتطلبات الإلزامية (M)")
        table(["المرجع", "المتطلب", "الحكم"], [(q["id"], q["requirement"], q["status"]) for q in rep["mandatory"]])
    if rep["compliance"]:
        heading("مصفوفة المطابقة (S وD)")
        table(["المرجع", "النوع", "المتطلب", "الحكم"],
              [(q["id"], q["type"], q["requirement"], q["status"]) for q in rep["compliance"]])
    if rep["documents"]:
        heading("تذكيرات خارج التقييم الفني")
        for d in rep["documents"]:
            para("• " + d["name"])
    para("أُعد هذا التقرير آليًا من سجلات منصة النور وأحكام المراجعين؛ القرار النهائي للمعتمد.")
    return save()
