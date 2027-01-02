"""001 T058: the headless ATPAS build — RTL Word in Tajawal, Noor identity, rejected activities."""

import json
import sys
from pathlib import Path

import pytest
from docx import Document

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "platforms" / "atpas"))
from atpas_cli.build import build, main  # noqa: E402

LIBRARY = REPO / "samples/synthetic/tender-001/activities/activities.json"
TENDER = {"schema": "noor.tender/v1", "tender_id": "NT-2026-0001", "title": "شبكة مصطنعة",
          "issuing_entity": "جهة مصطنعة", "closing_at": "2027-02-15T10:00:00+03:00",
          "project_type": "water_network", "status": "accepted",
          "activity_codes": ["001", "002", "003", "004", "999"], "synthetic": True}


def _profile():
    return json.loads((REPO / "config/identity/noor/profile.json").read_text(encoding="utf-8"))


def test_build_writes_rtl_tajawal_noor_document(tmp_path):
    result = build(tender=TENDER, library=json.loads(LIBRARY.read_text(encoding="utf-8")),
                   profile=_profile(), out_dir=tmp_path, version=1, requested_by="pm")
    doc = Document(result["docx"])
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "شركة النور للمقاولات" in text and "[001]" in text and "[003]" in text
    # Cover: the company and a plain closing date; our internal tender number only as a team note.
    assert "2027-02-15" in text and "T10:00" not in text
    assert "رقم المنافسة في المنظومة" not in text and "المرجع الداخلي" in text
    assert "محتوى غير مصرَّح" not in text
    xml = doc.element.xml
    assert "<w:bidi/>" in xml and 'w:cs="Tajawal"' in xml
    assert doc.core_properties.author == "شركة النور للمقاولات"
    record = result["record"]
    assert record["activity_codes"] == ["001", "002", "003"]
    assert record["rejected_activities"] == [{"code": "004", "reason": "content_not_licensed"},
                                             {"code": "999", "reason": "unknown_code"}]
    from noor_contracts.validate import validate
    validate(record, "proposal-version")


def test_cli_validates_tender_and_prints_digest(tmp_path, capsys):
    tender = tmp_path / "tender.json"
    tender.write_text(json.dumps(TENDER, ensure_ascii=False), encoding="utf-8")
    code = main(["--tender", str(tender), "--library", str(LIBRARY),
                 "--identity-dir", str(REPO / "config/identity/noor"),
                 "--out-dir", str(tmp_path / "out"), "--version", "2", "--requested-by", "pm"])
    assert code == 0 and len(json.loads(capsys.readouterr().out)["sha256"]) == 64


@pytest.mark.parametrize("change", [{"status": "candidate"}, {"tender_id": "bad"}, {"extra": 1}])
def test_cli_refuses_invalid_tender(tmp_path, change):
    tender = tmp_path / "tender.json"
    tender.write_text(json.dumps({**TENDER, **change}, ensure_ascii=False), encoding="utf-8")
    assert main(["--tender", str(tender), "--library", str(LIBRARY),
                 "--identity-dir", str(REPO / "config/identity/noor"),
                 "--out-dir", str(tmp_path / "out"), "--version", "1", "--requested-by", "pm"]) == 2
    assert not (tmp_path / "out" / "proposal-version.json").exists()


def test_build_lays_the_proposal_out_the_way_the_evaluator_reads_it(tmp_path, monkeypatch):
    """003: with an NMIS context, criteria get a response table, sections carry their activities,
    the codes library and the booklet's own codes get a chapter, and a compliance matrix closes it."""
    sys.path.insert(0, str(REPO / "platforms" / "nmis"))
    from noor_registry.knowledge import proposal_context
    monkeypatch.setenv("NOOR_ATPAS_CONTENT_DIR", str(LIBRARY.parent))
    library = json.loads(LIBRARY.read_text(encoding="utf-8"))
    regs = {"criteria": [{"id": "E-01", "name": "منهجية تنفيذ الشبكات", "weight": 40},
                         {"id": "E-02", "name": "خطة الجودة", "weight": 30},
                         {"id": "E-03", "name": "الهيكل التنظيمي والكوادر", "weight": 30}],
            "requirements": [{"id": "REQ-001", "type": "D", "text": "صورة السجل التجاري", "criterion": "—"},
                             {"id": "REQ-002", "type": "S", "text": "الاختبار الهيدروستاتيكي", "criterion": "E-01"}],
            "codes": ["301", "701"], "passing_mark": 70, "weight_total": 100, "period": "12 شهرًا"}
    context = proposal_context(regs, "water_network", ["001", "002", "003"], library,
                               [{"role": "مدير المشروع", "years": 10, "cvs": ["م. أحمد - مدير مشروع (16 سنة)"],
                                 "status": "OK"}],
                               [{"title": "شبكة مياه حي ألف", "kind": "project_similar"}])
    assert context["booklet_codes"][0].startswith("SBC 301")
    result = build(tender=TENDER, library=library, profile=_profile(), out_dir=tmp_path, version=2,
                   requested_by="pm", context=context)
    doc = Document(result["docx"])
    text = "\n".join(p.text for p in doc.paragraphs)
    cells = "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
    assert "الاستجابة لمعايير التقييم" in text and "الحد الأدنى للنجاح الفني 70" in text
    assert "E-02 خطة الجودة" in cells and "4. خطط الجودة والسلامة والبيئة والمخاطر" in cells
    assert "الأكواد والمواصفات المرجعية" in text and "SBC 701" in cells
    assert "REQ-001" in cells and "0.x خطابات الالتزام والمستندات النظامية" in cells
    assert [p.style.name for p in doc.paragraphs if p.text.startswith("[001]")] == ["Heading 2"]
    assert "TOC" in doc.element.xml and "w:updateFields" in doc.settings.element.xml
    assert "ملخص العرض" in text and "3 معيارًا بإجمالي وزن 100" in text and "3 نشاطًا" in text
    assert "حُددت الكوادر الرئيسية لعدد 1" in text
    assert "ملاحظة للفريق (تُحذف قبل التقديم): الكراسة تقيّم هذه الخطة" in text and "خطة الفحص والاختبار (ITP)" in text
    assert "تسلسل مراحل التنفيذ" in text and "تبدأ بعد" in cells
    assert "خلال مدة التنفيذ المحددة في كراسة الشروط (12 شهرًا)" in text
    assert "خطاب تقديم العرض الفني" in text and "الموضوع: تقديم العرض الفني لمنافسة «شبكة مصطنعة»" in text
    assert "السادة / جهة مصطنعة المحترمين" in text and "التوقيع والختم:" in text
    from noor_registry.consistency import PLACEHOLDER
    assert not PLACEHOLDER.search(text)   # the built proposal carries no template leftovers
    assert "الكوادر الرئيسية المقترحة" in text and "م. أحمد - مدير مشروع (16 سنة)" in cells
    assert "شبكة مياه حي ألف" in cells and "مشروع مماثل" in cells
    assert result["record"]["activity_codes"] == ["001", "002", "003"]


def test_team_gaps_stay_in_team_notes_not_in_the_evaluators_text(tmp_path, monkeypatch):
    """A candidate short of the asked years is for the team: a marked note, never a table cell."""
    monkeypatch.setenv("NOOR_ATPAS_CONTENT_DIR", str(LIBRARY.parent))
    library = json.loads(LIBRARY.read_text(encoding="utf-8"))
    context = {"schema": "noor.proposal-context/v1", "sections": [
        {"no": "6", "title": "الهيكل التنظيمي والكوادر", "criteria": [], "activities": []}],
        "team": [{"role": "مدير المشروع", "years": 15, "cv": "م. سامي - مدير مشروع (9 سنوات)", "status": "WEAK_MATCH"},
                 {"role": "مهندس سلامة", "years": 5, "cv": None, "status": "INSUFFICIENT"}]}
    doc = Document(build(tender=TENDER, library=library, profile=_profile(), out_dir=tmp_path, version=1,
                         requested_by="pm", context=context)["docx"])
    cells = "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
    assert "أقل من المطلوب" not in cells and "خزنة" not in cells and "م. سامي" in cells
    notes = [p for p in doc.paragraphs if "أقل من المطلوب" in p.text or "لا يوجد مرشح" in p.text]
    assert len(notes) == 2 and all(p.text.startswith("ملاحظة للفريق (تُحذف قبل التقديم)") for p in notes)
    assert all(r.italic for p in notes for r in p.runs)
