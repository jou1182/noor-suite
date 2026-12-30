"""Build an Arabic technical proposal (.docx) from an accepted tender record.

Usage::

    python -m atpas_cli.build --tender tender.json --library activities.json \
        --identity-dir DIR --out-dir OUT --version 1 --requested-by pm

The library is a JSON object ``{"<code>": {"title": ..., "paragraphs": [...], "licensed": true}}``.
Codes the tender lists but the library lacks, or marks unlicensed, are reported in
``rejected_activities`` and never written into the document (Q6).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor


def _rtl(paragraph, font: str) -> None:
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    ppr = paragraph._p.get_or_add_pPr()
    bidi = ppr.makeelement(qn("w:bidi"), {})
    ppr.append(bidi)
    for run in paragraph.runs:
        run.font.name = font
        rpr = run._r.get_or_add_rPr()
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is None:
            fonts = rpr.makeelement(qn("w:rFonts"), {})
            rpr.append(fonts)
        for attr in ("w:ascii", "w:hAnsi", "w:cs"):
            fonts.set(qn(attr), font)
        rpr.append(rpr.makeelement(qn("w:rtl"), {}))


def _hex(color: str) -> RGBColor:
    color = color.lstrip("#")
    return RGBColor(int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16))


def build(*, tender: dict, library: dict, profile: dict, out_dir: Path, version: int,
          requested_by: str) -> dict:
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

    para(profile["system_name"], size=14, color=primary)
    para(f"العرض الفني: {tender['title']}", size=20, bold=True, color=primary)
    para(f"الجهة: {tender['issuing_entity']}")
    para(f"رقم المنافسة في المنظومة: {tender['tender_id']}")
    para(f"موعد الإغلاق: {tender['closing_at']}")
    para(f"مقدَّم من: {profile['company_name']} — الإصدار {version}")
    doc.add_page_break()
    para("فهرس الأنشطة", size=16, bold=True, color=primary)
    for code in accepted:
        para(f"[{code}] {library[code]['title']}")
    for code in accepted:
        doc.add_page_break()
        para(f"[{code}] {library[code]['title']}", size=16, bold=True, color=primary)
        for text in library[code]["paragraphs"]:
            para(text)
    if rejected:
        doc.add_page_break()
        para("أنشطة لم تُضمَّن", size=14, bold=True, color=primary)
        for item in rejected:
            para(f"{item['code']}: {item['reason']}")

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
    args = parser.parse_args(argv)
    try:
        from noor_contracts.validate import validate
        tender = json.loads(Path(args.tender).read_text(encoding="utf-8"))
        validate(tender, "tender")
        library = json.loads(Path(args.library).read_text(encoding="utf-8"))
        profile = json.loads((Path(args.identity_dir) / "profile.json").read_text(encoding="utf-8"))
        result = build(tender=tender, library=library, profile=profile, out_dir=Path(args.out_dir),
                       version=args.version, requested_by=args.requested_by)
        validate(result["record"], "proposal-version")
    except Exception as exc:  # noqa: BLE001 - one honest failure line, no partial result
        print(f"build failed: {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
        return 2
    print(json.dumps({"sha256": result["record"]["sha256"],
                      "rejected": len(result["record"]["rejected_activities"])}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
