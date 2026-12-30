"""RFP .docx ⇒ Arabic brief (.docx) + ``noor.qa-analysis/v1``, with suggested activity codes.

Usage::

    python -m qa_cli.brief --rfp rfp.docx --library activities.json --out-dir OUT [--tender-id NT-2026-0001]

The brief lists: the scope lines, the Saudi Building Code references the RFP names, dates
written in the RFP, and the activity codes whose library keywords occur in the text. Every
item is a pointer for the team, not a verdict (``nature = general_first_look_no_evidence``).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from docx import Document

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_SBC = re.compile(r"(?:\bSBC|الكود\s+السعودي(?:\s+للبناء)?)\s*[-‐–]?\s*(\d{3})(?:\s*[-‐–/]\s*((?:19|20)\d{2}))?",
                  re.IGNORECASE)
_DATE = re.compile(r"\b(20\d{2}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/(?:14|20)\d{2})\b")
_SCOPE = ("نطاق", "يشمل", "تنفيذ", "توريد")
_STOP = frozenset({"أعمال", "توريد", "وتركيب", "خطة", "في", "من", "و", "الموقع", "للخطوط"})
MODEL = "deterministic-rules-v1"


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[\u0600-\u06FFA-Za-z]{3,}", text) if w not in _STOP}


def analyse(paragraphs: list[str], library: dict) -> dict:
    text = "\n".join(paragraphs)
    clean = text.translate(_DIGITS)
    refs = sorted({f"SBC {m.group(1)}" + (f"-{m.group(2)}" if m.group(2) else "") for m in _SBC.finditer(clean)})
    dates = sorted(set(_DATE.findall(clean)))
    scope = [p for p in paragraphs if any(word in p for word in _SCOPE)][:5]
    words = _words(text)
    suggested = []
    for code, item in sorted(library.items()):
        keywords = _words(item.get("title", ""))
        hits = sorted(keywords & words)
        if hits:
            suggested.append({"code": code, "title": item.get("title", ""), "because": hits[:5]})
    return {"scope": scope, "sbc_refs": refs, "dates": dates, "suggested_activities": suggested}


def write_brief(result: dict, out: Path, font: str = "Tajawal") -> None:
    doc = Document()
    doc.styles["Normal"].font.name = font

    def add(text: str, bold: bool = False):
        paragraph = doc.add_paragraph()
        run = paragraph.add_run(text)
        run.bold = bold
        paragraph.alignment = 2  # right

    add("نظرة أولى على الكراسة — عامة وبلا أحكام بالدليل", bold=True)
    add("هذه مؤشرات للفريق، وليست حكمًا بالمطابقة. الحكم بالدليل في مرحلة المراجعة (JoUReady).")
    for title, items in (("نطاق العمل", result["scope"]), ("إحالات الكود السعودي", result["sbc_refs"]),
                         ("تواريخ مذكورة", result["dates"])):
        add(title, bold=True)
        for item in items or ["لا شيء ظاهر في النص"]:
            add(f"• {item}")
    add("أنشطة مقترحة لبناء العرض (ATPAS)", bold=True)
    for item in result["suggested_activities"] or [{"code": "—", "title": "لا اقتراح", "because": []}]:
        add(f"• [{item['code']}] {item['title']} — كلمات: {'، '.join(item['because'])}")
    doc.save(str(out))


def run(*, rfp: Path, library: dict, out_dir: Path, tender_id: str | None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    source = Document(str(rfp))
    paragraphs = [p.text for p in source.paragraphs if p.text.strip()]
    result = analyse(paragraphs, library)
    brief = out_dir / "brief.docx"
    write_brief(result, brief)
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    record = {"schema": "noor.qa-analysis/v1", "job_id": str(uuid.uuid4()), "tender_id": tender_id,
              "level": "quick", "state": "done",
              "report_docx_sha256": hashlib.sha256(brief.read_bytes()).hexdigest(),
              "report_pdf_sha256": None, "provider_mode": "local", "model": MODEL,
              "nature": "general_first_look_no_evidence", "updated_at": now, "synthetic": True}
    (out_dir / "analysis.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "findings.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"record": record, "result": result, "brief": str(brief)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="qa_cli.brief")
    parser.add_argument("--rfp", required=True)
    parser.add_argument("--library", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--tender-id")
    args = parser.parse_args(argv)
    try:
        from noor_contracts.validate import validate
        library = json.loads(Path(args.library).read_text(encoding="utf-8"))
        out = run(rfp=Path(args.rfp), library=library, out_dir=Path(args.out_dir), tender_id=args.tender_id)
        validate(out["record"], "qa-analysis")
    except Exception as exc:  # noqa: BLE001 - one honest failure line
        print(f"analysis failed: {type(exc).__name__}", file=sys.stderr)
        return 2
    print(json.dumps({"suggested": [s["code"] for s in out["result"]["suggested_activities"]]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
