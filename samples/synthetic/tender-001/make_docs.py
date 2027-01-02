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
    doc.add_paragraph("معايير التقييم الفني (الحد الأدنى للنجاح الفني 70 درجة، ونسبة الفني إلى المالي 70/30):")
    table = doc.add_table(rows=1, cols=3)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text, table.rows[0].cells[2].text = "م", "المعيار", "الوزن"
    for row in (("1", "خبرة المشاريع المماثلة", "35"), ("2", "الهيكل التنظيمي وفريق العمل", "20"),
                ("3", "منهجية التنفيذ", "30"), ("4", "خطة الجودة والسلامة", "15"),
                ("5", "خطاب زيارة الموقع، ويستبعد العرض بدونه", "")):
        cells = table.add_row().cells
        for i, value in enumerate(row):
            cells[i].text = value
    doc.add_paragraph("يجب على المقاول تقديم شهادة تصنيف سارية، ويستبعد العرض الذي لا يرفقها.")
    doc.add_paragraph("يلتزم المقاول بتقديم خطة زمنية مفصلة ضمن العرض الفني.")
    boq = doc.add_table(rows=1, cols=4)
    for i, h in enumerate(("رقم البند", "الوصف", "الوحدة", "الكمية")):
        boq.rows[0].cells[i].text = h
    for row in (("1.1", "حفر خنادق للخطوط", "م3", "1200"), ("1.2", "توريد وتمديد مواسير قطر 200 مم", "م.ط", "850"),
                ("2.1", "غرف تفتيش خرسانية", "عدد", "24")):
        cells = boq.add_row().cells
        for i, value in enumerate(row):
            cells[i].text = value
    target = out_dir / "rfp.docx"
    doc.save(str(target))
    return target


if __name__ == "__main__":
    print(write(Path(sys.argv[1])))
