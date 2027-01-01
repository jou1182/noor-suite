"""The proposed-staff file for one tender, as Word: which CV in the vault fills each role the booklet
asks for, what the booklet wants that CV to show, and a checklist for tailoring it to this project.

Built from knowledge.staffing_match only. Nothing here rewrites a CV or invents experience: a role
with no CV in the vault says so and tells the team what to prepare.
"""

from __future__ import annotations

STATUS = {"OK": "مطابقة", "WEAK_MATCH": "مطابقة جزئيًا", "INSUFFICIENT": "ناقصة"}

CHECKLIST = (
    "الخلاصة المهنية في أول السيرة تذكر خبرة مباشرة في نوع هذا المشروع.",
    "سنوات الخبرة مكتوبة صراحة وتحقق الحد المطلوب في الكراسة.",
    "المشاريع المماثلة مذكورة بالاسم والجهة والقيمة ودور صاحب السيرة فيها.",
    "الشهادات المهنية والاعتماد من الهيئة السعودية للمهندسين سارية حتى تاريخ الإغلاق.",
    "الكلمات المطلوب إبرازها من الكراسة ظاهرة في وصف المهام.",
    "السيرة بنفس القالب والترتيب لكل الكوادر في العرض.",
)


def to_docx(tender: dict, staffing: list[dict]) -> bytes:
    from .report import house_doc

    doc, heading, para, table, save = house_doc()
    heading(f"ملف الكوادر المقترحة: {tender.get('title') or tender.get('tender_id')}", 0)
    para(f"رقم المنافسة: {tender.get('tender_id')}")
    if tender.get("closing_at"):
        para(f"تاريخ الإغلاق: {str(tender['closing_at'])[:10]}")
    counts = {k: sum(1 for s in staffing if s["status"] == k) for k in STATUS}
    heading("الملخص")
    para(f"الكراسة تطلب {len(staffing)} وظيفة: {counts['OK']} مطابقة، {counts['WEAK_MATCH']} مطابقة جزئيًا،"
         f" {counts['INSUFFICIENT']} ناقصة.")
    table(["الوظيفة", "الخبرة المطلوبة", "السيرة المقترحة", "الحالة", "مرجع الكراسة"],
          [[s["role"], f"{s['years']} سنة" if s.get("years") else "غير محددة",
            "، ".join(s.get("cvs") or []) or "لا توجد", STATUS.get(s["status"], s["status"]),
            "، ".join(r for r in s.get("refs") or [] if r)] for s in staffing])
    for s in staffing:
        heading(s["role"], 2)
        need = f"{s['years']} سنة على الأقل" if s.get("years") else "الكراسة لم تحدد سنوات الخبرة"
        para(f"المطلوب: {need}.")
        if s["status"] == "INSUFFICIENT":
            para("لا توجد سيرة ذاتية لهذه الوظيفة في خزنة الأدلة. ارفع سيرة مناسبة أو جهّز بديلًا قبل الإغلاق.")
        else:
            para(f"السيرة المقترحة: {'، '.join(s['cvs'])}.")
            if s["status"] == "WEAK_MATCH":
                para("المسمى مطابق، لكن سنوات الخبرة أقل من المطلوب أو غير مكتوبة في اسم الملف. راجعها قبل الاعتماد.")
        if s.get("stress"):
            para(f"تبرز السيرة من كلام الكراسة: {'، '.join(s['stress'])}.")
        for line in CHECKLIST:
            para(f"☐ {line}")
    return save()
