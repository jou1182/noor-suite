"""Write the synthetic RFP for tender-001 (and an optional broken copy) — invented text only.

    python samples/synthetic/tender-001/make_docs.py OUT_DIR

The RFP requires SBC 301, SBC 701 and SBC 801-2018. The sample proposal built by
atpas_cli cites SBC 301 and SBC 701 only, so the review finds one known gap (SBC 801)
plus the unlicensed activity 004 (Q6/Q7). Nothing here comes from a real tender.
"""

import sys
from pathlib import Path

from docx import Document

RFP_PARAGRAPHS = (
    "كراسة شروط ومواصفات — منافسة مصطنعة لعينة منظومة النور",
    "نطاق العمل: تنفيذ شبكة مياه وصرف صحي لحي مصطنع، شاملًا الحفر والتمديد وغرف التفتيش.",
    "يلتزم المقاول بمتطلبات الكود السعودي SBC 301 للأحمال والإنشاءات المؤقتة.",
    "تخضع أعمال المياه والصرف للكود الصحي السعودي SBC 701.",
    "تُطبَّق اشتراطات الحماية من الحريق في المرافق وفق SBC 801-2018.",
    "يقدَّم العرض الفني بخطة تنفيذ لكل نشاط مسجّل على المنافسة.",
)


def write(out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = Document()
    for text in RFP_PARAGRAPHS:
        doc.add_paragraph(text)
    target = out_dir / "rfp.docx"
    doc.save(str(target))
    return target


if __name__ == "__main__":
    print(write(Path(sys.argv[1])))
