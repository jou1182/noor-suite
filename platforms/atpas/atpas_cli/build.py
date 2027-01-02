"""Build an Arabic technical proposal (.docx) from an accepted tender record.

Usage::

    python -m atpas_cli.build --tender tender.json --library activities.json \
        --identity-dir DIR --out-dir OUT --version 1 --requested-by pm

The library is a JSON object ``{"<code>": {"title": ..., "paragraphs": [...], "licensed": true}}``.
Codes the tender lists but the library lacks, or marks unlicensed, are reported in
``rejected_activities`` and never written into the document (Q6).

With ``--context`` (a ``noor.proposal-context/v1`` file from NMIS) the proposal is laid out the way the
evaluator reads it: a criteria response table, one chapter per proposal section that names the booklet
criteria it answers and carries the activities that fit it, the codes and standards that apply, and a
compliance matrix appendix. Without it the document keeps the plain activities layout.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

_AFTER_BIDI = ("w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind", "w:contextualSpacing",
               "w:mirrorIndents", "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment",
               "w:textboxTightWrap", "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange")


_ISO_DATE = re.compile(r"(?<![\d\u2066])(\d{4}-\d{2}-\d{2})(?![\d\u2069])")


def _rtl(paragraph, font: str) -> None:
    # A right-to-left paragraph starts on the right by itself. An explicit jc="right" is read as
    # "end" by LibreOffice and some Word builds, which pushes Arabic text to the left, so none is set.
    paragraph.alignment = None
    ppr = paragraph._p.get_or_add_pPr()
    if ppr.find(qn("w:bidi")) is None:
        ppr.insert_element_before(ppr.makeelement(qn("w:bidi"), {}), *_AFTER_BIDI)
    for run in paragraph.runs:
        run.font.name = font
        # ISO dates in a left-to-right isolate, or 2027-02-15 shows as 15-02-2027 in Arabic text.
        run.text = _ISO_DATE.sub("\u2066\\1\u2069", run.text or "")
        rpr = run._r.get_or_add_rPr()
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is None:
            fonts = rpr.makeelement(qn("w:rFonts"), {})
            rpr.append(fonts)
        for attr in ("w:ascii", "w:hAnsi", "w:cs"):
            fonts.set(qn(attr), font)
        rpr.append(rpr.makeelement(qn("w:rtl"), {}))


def _shade(cell, color: str) -> None:
    tcpr = cell._tc.get_or_add_tcPr()
    shd = tcpr.makeelement(qn("w:shd"), {qn("w:val"): "clear", qn("w:color"): "auto",
                                         qn("w:fill"): color.lstrip("#")})
    tcpr.append(shd)


def _hex(color: str) -> RGBColor:
    color = color.lstrip("#")
    return RGBColor(int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16))


def _toc(doc) -> None:
    """A Word table of contents field; Word fills it when the file opens (updateFields is set)."""
    p = doc.add_paragraph()
    run = p.add_run()
    switch = chr(92)  # Word field switches start with a backslash
    field = f'TOC {switch}o "1-2" {switch}h {switch}z {switch}u'
    for kind, text in (("begin", None), (None, field), ("separate", None),
                       (None, None), ("end", None)):
        if kind:
            run._r.append(run._r.makeelement(qn("w:fldChar"), {qn("w:fldCharType"): kind}))
        elif text:
            instr = run._r.makeelement(qn("w:instrText"), {qn("xml:space"): "preserve"})
            instr.text = text
            run._r.append(instr)
        else:
            t = run._r.makeelement(qn("w:t"), {})
            t.text = "حدّث الفهرس من Word لو ما ظهرش (كليك يمين ثم تحديث الحقل)."
            run._r.append(t)
    settings = doc.settings.element
    settings.append(settings.makeelement(qn("w:updateFields"), {qn("w:val"): "true"}))


def _summary_lines(context: dict, accepted: list[str], tender: dict, company: str) -> list[str]:
    """A short opening summary built only from facts the platform holds (no model, nothing invented)."""
    sections = context.get("sections") or []
    criteria = [c for s in sections for c in s.get("criteria", [])]
    weight = sum(float(c.get("weight") or 0) for c in criteria)
    lines = [f"تتقدم {company} بعرضها الفني لمنافسة «{tender['title']}» لصالح {tender['issuing_entity']}."]
    if criteria:
        lines.append(f"رُتّب العرض وفق معايير التقييم الواردة في كراسة الشروط ({len(criteria)} معيارًا بإجمالي"
                     f" وزن {weight:g})، وخُصص لكل معيار قسم يستجيب له بالاسم.")
    if accepted:
        lines.append(f"تغطي منهجية التنفيذ {len(accepted)} نشاطًا من مكتبة الشركة المعتمدة.")
    team = [t for t in context.get("team") or [] if t.get("cv")]
    if team:
        lines.append(f"حُددت الكوادر الرئيسية لعدد {len(team)} من الوظائف التي تطلبها الكراسة.")
    if context.get("booklet_codes") or context.get("standards"):
        lines.append("تُنفَّذ الأعمال وفق كود البناء السعودي والمواصفات المسماة في كراسة الشروط.")
    if context.get("matrix"):
        lines.append(f"يستجيب ملحق مصفوفة الالتزام لعدد {len(context['matrix'])} من متطلبات الكراسة.")
    return lines


def _cover_letter(tender: dict, company: str) -> list[str]:
    """A formal submission letter for section 0, from the tender's own facts. Nothing is signed here:
    the signatory block is left for the company's authorised signatory."""
    ref = f" رقم ({tender['etimad_ref']})" if tender.get("etimad_ref") else ""
    return [
        f"السادة / {tender['issuing_entity']} المحترمين",
        "السلام عليكم ورحمة الله وبركاته،",
        f"الموضوع: تقديم العرض الفني لمنافسة «{tender['title']}»{ref}",
        f"بالإشارة إلى المنافسة المذكورة أعلاه، يسرّ {company} أن تتقدم بعرضها الفني المرفق، والمُعَدّ وفق"
        " كراسة الشروط والمواصفات ومعايير التقييم الواردة فيها.",
        "ويتضمن العرض منهجية التنفيذ والبرنامج الزمني والهيكل التنظيمي والكوادر الرئيسية وخطط الجودة"
        " والسلامة، إضافة إلى مصفوفة الالتزام بمتطلبات الكراسة.",
        "ونؤكد استعدادنا لتقديم أي إيضاحات أو مستندات إضافية تطلبونها.",
        "وتفضلوا بقبول فائق الاحترام والتقدير،",
        f"{company}",
        # Labels only, no dotted blanks: the consistency check reads a run of dots as a template leftover.
        "الاسم:", "الصفة:", "التوقيع والختم:", "التاريخ:",
    ]


def _laid_out(doc, context: dict, accepted: list[str], library: dict, para, heading, table,
              summary: list[str] | None = None, note=None, letter: list[str] | None = None) -> None:
    """The evaluator's layout: criteria response, one chapter per section, codes, compliance matrix.

    What the evaluator reads is formal Arabic. Guidance for our own team (what to write, a candidate
    short of the asked years) goes through ``note``: grey italic lines marked for removal before
    submission, so nothing internal reaches the client by mistake.
    """
    note = note or para
    heading("المحتويات", 1)
    _toc(doc)
    doc.add_page_break()
    if summary:
        heading("ملخص العرض", 1)
        for line in summary:
            para(line)
        doc.add_page_break()
    sections = context.get("sections") or []
    criteria = [(c, s) for s in sections for c in s.get("criteria", [])]
    heading("الاستجابة لمعايير التقييم", 1)
    if criteria:
        head = "خُصص لكل معيار من معايير التقييم الواردة في كراسة الشروط قسم مستقل في هذا العرض يحمل رقمه ووزنه."
        if context.get("pass_mark"):
            head += f" الحد الأدنى للنجاح الفني {context['pass_mark']:g} من {context.get('weight_total') or 100:g}."
        para(head)
        table(["المعيار", "الوزن", "القسم في العرض"],
              [[f"{c['id']} {c['name']}", f"{float(c.get('weight') or 0):g}", f"{s['no']}. {s['title']}"]
               for c, s in criteria])
    else:
        note("لم تُحلَّل الكراسة بعد، لذا اتبعت الأقسام الهيكل المعتاد للعرض الفني.")
    placed = set()
    plans_in = {}
    for plan in context.get("plans") or []:
        plans_in.setdefault(plan.get("section", "4"), []).append(plan)
    for s in sections:
        filled = bool(s.get("criteria") or plans_in.get(s["no"]) or any(c in accepted for c in s.get("activities", []))
                      or (s["no"] == "5" and (context.get("phases") or context.get("period")))
                      or (s["no"] == "0" and letter)
                      or (s["no"] == "6" and (context.get("team") or context.get("projects"))))
        if filled:   # an empty section gets its heading and one line, not a page of its own
            doc.add_page_break()
        heading(f"{s['no']}. {s['title']}", 1)
        if s.get("criteria"):
            para("يستجيب هذا القسم لمعايير التقييم التالية: " + "، ".join(
                f"{c['id']} {c['name']} (وزن {float(c.get('weight') or 0):g})" for c in s["criteria"]))
        if s["no"] == "0" and letter:
            heading("خطاب تقديم العرض الفني", 2)
            for line in letter:
                para(line)
            note("يُطبع الخطاب على ورق الشركة الرسمي، ويوقّعه المفوض بالتوقيع ويختمه قبل التقديم.")
        for code in s.get("activities", []):
            if code not in accepted or code in placed:
                continue
            placed.add(code)
            heading(f"[{code}] {library[code]['title']}", 2)
            for text in library[code]["paragraphs"]:
                para(text)
        if plans_in.get(s["no"]):
            for plan in plans_in[s["no"]]:
                heading(plan["title"], 2)
                note("الكراسة تقيّم هذه الخطة. هذه عناوينها، ويُكتب تحت كل عنوان محتوى تفصيلي لهذا المشروع.")
                for n, head in enumerate(plan["heads"], start=1):
                    para(f"{n}. {head}")
        if s["no"] == "5" and context.get("period"):
            para(f"نلتزم بتنفيذ الأعمال خلال مدة التنفيذ المحددة في كراسة الشروط ({context['period']})،"
                 " ويُعدّ البرنامج الزمني التفصيلي في حدودها.")
        if s["no"] == "5" and context.get("phases"):
            heading("تسلسل مراحل التنفيذ", 2)
            para("تُنفَّذ الأنشطة التي تحمل رقم المرحلة نفسه بالتوازي، وتبدأ كل مرحلة بعد اكتمال ما يسبقها.")
            table(["المرحلة", "النشاط", "تبدأ بعد"], [[str(p["step"]), p["name"], p["after"]] for p in context["phases"]])
        has_team = (s["no"] == "0" and bool(letter)) or \
            (s["no"] == "6" and (context.get("team") or context.get("projects"))) or \
            (s["no"] == "5" and context.get("phases")) or bool(plans_in.get(s["no"]))
        if s["no"] == "6" and context.get("team"):
            heading("الكوادر الرئيسية المقترحة", 2)
            table(["الوظيفة", "الخبرة المطلوبة", "المرشح"],
                  [[t["role"], f"{t['years']} سنة" if t.get("years") else "—", t.get("cv") or "—"]
                   for t in context["team"]])
            # A candidate short of the asked years, or a missing one, is for the team, never the evaluator.
            gaps = {"WEAK_MATCH": "خبرة المرشح أقل من المطلوب أو غير مكتوبة في اسم السيرة",
                    "INSUFFICIENT": "لا يوجد مرشح في خزنة الشركة"}
            for t in context["team"]:
                if t["status"] in gaps:
                    note(f"{t['role']}: {gaps[t['status']]}.")
        if s["no"] == "6" and context.get("projects"):
            heading("المشاريع المماثلة والمكتملة والجارية", 2)
            table(["المشروع", "النوع"], [[p["title"], p["kind"]] for p in context["projects"]])
        if not s.get("criteria") and not has_team and not any(c in accepted for c in s.get("activities", [])):
            note("لا يوجد معيار في الكراسة ولا نشاط في المكتبة لهذا القسم؛ يكتبه الفريق إن كان مطلوبًا.")
    left = [c for c in accepted if c not in placed]
    if left:
        heading("أنشطة إضافية", 1)
        for code in left:
            heading(f"[{code}] {library[code]['title']}", 2)
            for text in library[code]["paragraphs"]:
                para(text)
    standards = context.get("standards") or []
    named = context.get("booklet_codes") or []
    if standards or named:
        doc.add_page_break()
        heading("الأكواد والمواصفات المرجعية", 1)
        para("تُنفَّذ الأعمال وفق أحدث إصدار معتمد من الأكواد والمواصفات التالية، مع أولوية ما ورد في كراسة الشروط.")
        rows = [["مذكور في الكراسة", "، ".join(named)]] if named else []
        rows += [[s["area"], "، ".join(s["codes"])] for s in standards]
        table(["المجال", "الكود أو المواصفة"], rows)
    matrix = context.get("matrix") or []
    if matrix:
        doc.add_page_break()
        heading("ملحق: مصفوفة الالتزام بمتطلبات الكراسة", 1)
        kinds = {"M": "إلزامي", "D": "مستند", "S": "مواصفة"}
        table(["البند", "النوع", "المتطلب", "مكانه في العرض"],
              [[r["id"], kinds.get(r["type"], r["type"]), r["text"][:220], r["section"]] for r in matrix])


def build(*, tender: dict, library: dict, profile: dict, out_dir: Path, version: int,
          requested_by: str, context: dict | None = None) -> dict:
    font = profile.get("font", {}).get("family", "Tajawal")
    primary = profile.get("palette", {}).get("light", {}).get("primary", "#0b5d4b")
    accepted, rejected = [], []
    for code in tender["activity_codes"]:
        item = library.get(code)
        if item is None:
            rejected.append({"code": code, "reason": "unknown_code"})
        elif not item.get("licensed", False):
            rejected.append({"code": code, "reason": "content_not_licensed"})
        elif not item.get("paragraphs"):
            rejected.append({"code": code, "reason": "content_missing"})
        else:
            accepted.append(code)

    doc = Document()
    props = doc.core_properties
    props.author = profile["company_name"]
    props.title = f"العرض الفني — {tender['title']}"[:250]
    props.comments = "synthetic"
    style = doc.styles["Normal"]
    style.font.name = font
    style.font.size = Pt(12)

    def para(text: str, *, size: int | None = None, bold: bool = False, color: str | None = None):
        p = doc.add_paragraph()
        run = p.add_run(text)
        run.bold = bold
        if size:
            run.font.size = Pt(size)
        if color:
            run.font.color.rgb = _hex(color)
        _rtl(p, font)
        return p

    def note(text: str):
        """A line for our own team, grey italic and marked, to be removed before submission."""
        p = para(f"ملاحظة للفريق (تُحذف قبل التقديم): {text}", color="#7A7A7A")
        for run in p.runs:
            run.italic = True
        return p

    def heading(text: str, level: int = 1):
        p = doc.add_heading(text, level=level)
        for run in p.runs:
            run.font.color.rgb = _hex(primary)
            run.font.size = Pt(18 if level == 1 else 14)
        _rtl(p, font)
        return p

    def table(headers: list[str], rows: list[list[str]]):
        t = doc.add_table(rows=1, cols=len(headers))
        t.style = "Table Grid"
        tblpr = t._tbl.tblPr
        tblpr.append(tblpr.makeelement(qn("w:bidiVisual"), {}))
        for cell, text in zip(t.rows[0].cells, headers, strict=True):
            cell.text = ""
            run = cell.paragraphs[0].add_run(text)
            run.bold = True
            run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
            _rtl(cell.paragraphs[0], font)
            _shade(cell, primary)
        for values in rows:
            cells = t.add_row().cells
            for cell, text in zip(cells, values, strict=True):
                cell.text = ""
                cell.paragraphs[0].add_run(str(text))
                _rtl(cell.paragraphs[0], font)
        return t

    # The cover is the client's first page: the company, not the tool; Etimad's number, not ours.
    para(profile["company_name"], size=14, color=primary)
    para(f"العرض الفني: {tender['title']}", size=20, bold=True, color=primary)
    para(f"الجهة: {tender['issuing_entity']}")
    if tender.get("etimad_ref"):
        para(f"رقم المنافسة في منصة اعتماد: {tender['etimad_ref']}")
    para(f"موعد الإغلاق: {str(tender['closing_at'])[:10]}")
    para(f"مقدَّم من: {profile['company_name']} — الإصدار {version}")
    note(f"المرجع الداخلي في {profile['system_name']}: {tender['tender_id']}.")
    doc.add_page_break()
    if context:
        _laid_out(doc, context, accepted, library, para, heading, table,
                  _summary_lines(context, accepted, tender, profile["company_name"]), note=note,
                  letter=_cover_letter(tender, profile["company_name"]))
    else:
        para("فهرس الأنشطة", size=16, bold=True, color=primary)
        for code in accepted:
            para(f"[{code}] {library[code]['title']}")
        for code in accepted:
            doc.add_page_break()
            para(f"[{code}] {library[code]['title']}", size=16, bold=True, color=primary)
            for text in library[code]["paragraphs"]:
                para(text)
    if rejected:   # which codes were left out, and why, is for the team; the record keeps the codes
        reasons = {"content_not_licensed": "محتواه غير مرخّص في مكتبة الشركة",
                   "unknown_code": "الكود غير موجود في المكتبة"}
        for item in rejected:
            note(f"النشاط {item['code']} لم يُضمَّن: {reasons.get(item['reason'], item['reason'])}.")

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    docx_path = out_dir / f"{tender['tender_id']}-v{version}.docx"
    doc.save(str(docx_path))
    digest = hashlib.sha256(docx_path.read_bytes()).hexdigest()
    record = {"schema": "noor.proposal-version/v1", "tender_id": tender["tender_id"], "version": version,
              "sha256": digest,
              "built_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
              "requested_by": requested_by, "activity_codes": accepted, "rejected_activities": rejected,
              "identity_profile": "noor", "synthetic": True}
    (out_dir / "proposal-version.json").write_text(json.dumps(record, ensure_ascii=False, indent=2),
                                                   encoding="utf-8")
    return {"docx": str(docx_path), "record": record}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="atpas_cli.build")
    parser.add_argument("--tender", required=True)
    parser.add_argument("--library", required=True)
    parser.add_argument("--identity-dir", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--version", type=int, required=True)
    parser.add_argument("--requested-by", required=True)
    parser.add_argument("--context", help="noor.proposal-context/v1 JSON from NMIS (optional)")
    args = parser.parse_args(argv)
    try:
        from noor_contracts.validate import validate
        tender = json.loads(Path(args.tender).read_text(encoding="utf-8"))
        validate(tender, "tender")
        library = json.loads(Path(args.library).read_text(encoding="utf-8"))
        profile = json.loads((Path(args.identity_dir) / "profile.json").read_text(encoding="utf-8"))
        context = json.loads(Path(args.context).read_text(encoding="utf-8")) if args.context else None
        if context is not None and context.get("schema") != "noor.proposal-context/v1":
            raise ValueError("unknown context schema")
        result = build(tender=tender, library=library, profile=profile, out_dir=Path(args.out_dir),
                       version=args.version, requested_by=args.requested_by, context=context)
        validate(result["record"], "proposal-version")
    except Exception as exc:  # noqa: BLE001 - one honest failure line, no partial result
        print(f"build failed: {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
        return 2
    print(json.dumps({"sha256": result["record"]["sha256"],
                      "rejected": len(result["record"]["rejected_activities"])}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
