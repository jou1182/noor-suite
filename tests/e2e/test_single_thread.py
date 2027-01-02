"""001 T093 / 003 US1: one synthetic tender through every stage, from one home, offline.

radar candidate (exchange) → NMIS import → accept + template tasks → ATPAS build (Word)
→ JoUReady review (report, seal, gaps; all "proposed") → review_approver decides the
findings → approver turns gaps into tasks. Every child process runs with the network guard.
"""

import io
import json
import shutil
from pathlib import Path

import pytest
from app_fixtures import give_creation_grant, give_membership, post, query
from make_docs import write as write_rfp
from noor_registry.db import open_db

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "samples" / "synthetic" / "tender-001"


@pytest.fixture
def thread_env(nmis_app, tmp_path, monkeypatch):
    content = tmp_path / "atpas-content"
    content.mkdir()
    shutil.copy(SAMPLE / "activities" / "activities.json", content / "activities.json")
    monkeypatch.setenv("NOOR_ATPAS_CONTENT_DIR", str(content))
    guard = ROOT / "tests" / "support" / "no_network"
    monkeypatch.setenv("NOOR_NETGUARD", "1")
    import os
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(guard), os.environ.get("PYTHONPATH", "")]))
    shutil.copy(SAMPLE / "tender-candidate.json", nmis_app.config.exchange_dir / "cand.json")
    import sys
    sys.path.insert(0, str(ROOT / "platforms" / "radar"))
    from radar_bridge.synthetic import create
    monkeypatch.setenv("NOOR_RADAR_DB", str(create(tmp_path / "radar.sqlite")))
    write_rfp(Path(nmis_app.config.exchange_dir))
    conn = open_db(nmis_app.config.data_dir)
    with conn:
        conn.execute("UPDATE users SET enabled = 1, operator_label = 'مشغّل اختبار مصطنع' WHERE user_id = 'ra'")
    conn.close()
    give_creation_grant(nmis_app, "pm")
    return nmis_app


def test_single_thread_end_to_end(thread_env, client_for):
    app = thread_env
    pm = client_for("pm")

    # W1 radar → NMIS
    response = post(pm, "/import", filename="cand.json")
    assert response.status_code == 302
    tender_id = response.location.rstrip("/").rsplit("/", 1)[-1]
    give_membership(app, "ra", tender_id, "review_approver")

    # W2 accept → template tasks
    assert post(pm, f"/tenders/{tender_id}/accept", decision="approved").status_code == 302
    template_tasks = query(app, "SELECT count(*) FROM tasks WHERE tender_id=? AND origin NOT LIKE 'gap:%'",
                           (tender_id,))[0][0]
    assert template_tasks > 0

    # Stage 2: booklet first look suggests activity codes for the build form
    assert post(pm, f"/tenders/{tender_id}/analyze", rfp_name="rfp.docx").status_code == 302
    page = pm.get(f"/tenders/{tender_id}").get_data(as_text=True)
    assert "SBC 801-2018" in page and "[001]" in page

    # W3 ATPAS build
    response = post(pm, f"/tenders/{tender_id}/build", project_type="water_network",
                    activity_codes="001,002,003,004")
    assert response.status_code == 302, response.get_data(as_text=True)
    version = query(app, "SELECT * FROM proposal_versions WHERE tender_id=?", (tender_id,))[0]
    assert version["status"] == "built" and json.loads(version["rejected_activities"]) == [
        {"code": "004", "reason": "content_not_licensed"}]
    # Download: the editable copy keeps the team notes; the copy to submit has none.
    from docx import Document as _D
    full = _D(io.BytesIO(pm.get(f"/tenders/{tender_id}/proposal/1.docx").data))
    clean = _D(io.BytesIO(pm.get(f"/tenders/{tender_id}/proposal/1.docx?clean=1").data))
    note = "ملاحظة للفريق (تُحذف قبل التقديم)"
    assert any(p.text.startswith(note) for p in full.paragraphs)
    assert not any(note in p.text for p in clean.paragraphs) and len(clean.paragraphs) < len(full.paragraphs)
    assert pm.get(f"/tenders/{tender_id}/proposal/9.docx").status_code == 404

    # W4 JoUReady review
    response = post(pm, f"/tenders/{tender_id}/review", rfp_name="rfp.docx")
    assert response.status_code == 302, response.get_data(as_text=True)
    report = query(app, "SELECT * FROM review_reports WHERE tender_id=?", (tender_id,))[0]
    assert report["approval_state"] == "proposed" and report["seal_artifact_id"]
    gaps = query(app, "SELECT * FROM gap_proposals WHERE tender_id=? ORDER BY criterion_id", (tender_id,))
    assert [g["criterion_id"] for g in gaps] == ["ACT-01", "SBC-01"]
    # Readiness: reviewed, but the review has gaps and the built proposal still carries team notes.
    page = pm.get(f"/tenders/{tender_id}").get_data(as_text=True)
    assert "جاهزية التقديم:" in page and "آخر إصدار (1) اتراجع بـ JoUReady" in page
    assert "ثغرة مفتوحة." in page and "ملاحظة: الأقسام دي محتاجة تتكتب" in page

    # W5 two decisions per gap → tasks
    ra = client_for("ra")
    for gap in gaps:
        assert post(ra, f"/tenders/{tender_id}/gaps/{gap['report_id']}/{gap['finding_key']}/finding",
                    decision="approved").status_code == 302
        assert post(pm, f"/tenders/{tender_id}/gaps/{gap['report_id']}/{gap['finding_key']}/task").status_code == 302
    gap_tasks = query(app, "SELECT * FROM tasks WHERE tender_id=? AND origin LIKE 'gap:%'", (tender_id,))
    assert len(gap_tasks) == 2 and all(t["proposal_version"] == 1 for t in gap_tasks)

    page = pm.get(f"/tenders/{tender_id}").get_data(as_text=True)
    assert "صارت مهمة" in page and "الإصدار 1" in page


def test_review_refused_before_any_build(thread_env, client_for):
    pm = client_for("pm")
    tender_id = post(pm, "/import", filename="cand.json").location.rstrip("/").rsplit("/", 1)[-1]
    post(pm, f"/tenders/{tender_id}/accept", decision="approved")
    assert post(pm, f"/tenders/{tender_id}/review", rfp_name="rfp.docx").status_code == 409


def test_build_refused_for_candidate_and_bad_input(thread_env, client_for):
    pm = client_for("pm")
    tender_id = post(pm, "/import", filename="cand.json").location.rstrip("/").rsplit("/", 1)[-1]
    assert post(pm, f"/tenders/{tender_id}/build", project_type="water_network",
                activity_codes="001").status_code == 409
    assert post(pm, f"/tenders/{tender_id}/build", project_type="x",
                activity_codes="001").status_code == 400
    assert post(pm, f"/tenders/{tender_id}/build", project_type="water_network",
                activity_codes="../etc").status_code == 400


def test_review_rfp_name_cannot_escape_exchange(thread_env, client_for):
    pm = client_for("pm")
    tender_id = post(pm, "/import", filename="cand.json").location.rstrip("/").rsplit("/", 1)[-1]
    post(pm, f"/tenders/{tender_id}/accept", decision="approved")
    post(pm, f"/tenders/{tender_id}/build", project_type="water_network", activity_codes="001")
    for name in ("../rfp.docx", "/etc/passwd", "rfp.json"):
        assert post(pm, f"/tenders/{tender_id}/review", rfp_name=name).status_code == 409


def test_radar_page_sends_candidate_to_import(thread_env, client_for):
    pm = client_for("pm")
    page = pm.get("/radar").get_data(as_text=True)
    assert "SYN-NOOR-0003" in page and "أرسل إلى NMIS" in page
    assert post(pm, "/radar/SYN-NOOR-0003/send").status_code == 302
    assert (Path(thread_env.config.exchange_dir) / "radar-SYN-NOOR-0003.json").is_file()
    response = post(pm, "/import", filename="radar-SYN-NOOR-0003.json")
    assert response.status_code == 302 and "/tenders/NT-" in response.location
    page = pm.get("/radar").get_data(as_text=True)
    assert "في السجل" in page and "يوم" in page
    assert "ندخلها؟" in page and ("ادخل" in page or "ادرسها كويس" in page or "الأرجح لأ" in page)
    assert post(pm, "/radar/..%2Fx/send").status_code in (404, 409)


def test_whole_tender_to_final_report(thread_env, client_for):
    """003 US1 extended: the same synthetic tender carried on to the closing pack and the final report.

    registers by Python → reviewers' marks → built proposal → consistency check → closing pack →
    final report (page, constitution JSON, Word) → clarification questions CSV → award outcome.
    """
    import io

    from docx import Document
    app = thread_env
    pm = client_for("pm")
    tender_id = post(pm, "/import", filename="cand.json").location.rstrip("/").rsplit("/", 1)[-1]
    assert post(pm, f"/tenders/{tender_id}/accept", decision="approved").status_code == 302

    assert post(pm, f"/tenders/{tender_id}/registers", booklet="rfp.docx").status_code == 302
    regs = json.loads((Path(app.config.data_dir) / "registers" / f"{tender_id}.json").read_text(encoding="utf-8"))
    assert regs["weight_total"] == 100 and regs["passing_mark"] == 70
    marks = {f"score-{c['id']}": s for c, s in zip(regs["criteria"], ("90", "80", "85", "75"), strict=True)}
    marks.update({f"status-{c['id']}": "FC" for c in regs["criteria"]})
    marks.update({f"status-{g['id']}": "FC" for g in regs["gates"]})
    marks.update({f"status-{q['id']}": "FC" for q in regs["requirements"]})
    assert post(pm, f"/tenders/{tender_id}/marks", **marks).status_code == 302

    assert post(pm, f"/tenders/{tender_id}/build", project_type="water_network",
                activity_codes="001,002,003").status_code == 302
    assert post(pm, f"/tenders/{tender_id}/consistency", rfp_name="rfp.docx").status_code == 302

    page = pm.get(f"/tenders/{tender_id}").get_data(as_text=True)
    assert "مصفوفة التقييم" in page and "هيكل العرض الفني حسب معايير الكراسة" in page and "فحص التناسق" in page
    assert "لوحة الإغلاق" in pm.get(f"/tenders/{tender_id}/fix-pack").get_data(as_text=True)

    # Stage 3, team tasks: the closing board becomes tasks once, each can be handed over and ticked.
    before = query(app, "SELECT COUNT(*) FROM tasks WHERE tender_id = ?", (tender_id,))[0][0]
    assert post(pm, f"/tenders/{tender_id}/tasks/from-pack").status_code == 302
    pack_tasks = query(app, "SELECT task_id, due_at FROM tasks WHERE tender_id = ? AND origin LIKE 'pack:%'",
                       (tender_id,))
    assert pack_tasks and query(app, "SELECT COUNT(*) FROM tasks WHERE tender_id = ?", (tender_id,))[0][0] \
        == before + len(pack_tasks)
    assert post(pm, f"/tenders/{tender_id}/tasks/from-pack").status_code == 302
    assert len(query(app, "SELECT 1 FROM tasks WHERE tender_id = ? AND origin LIKE 'pack:%'",
                     (tender_id,))) == len(pack_tasks)
    first = pack_tasks[0][0]
    assert post(pm, f"/tenders/{tender_id}/tasks/{first}/status", status="done").status_code == 302
    assert query(app, "SELECT status FROM tasks WHERE task_id = ?", (first,))[0][0] == "done"
    assert post(pm, f"/tenders/{tender_id}/tasks/{first}/status", status="late").status_code == 400
    assert post(pm, f"/tenders/{tender_id}/tasks/{first}/assign", owner_user_id="nobody").status_code == 400
    give_membership(app, "ra", tender_id, "review_approver")
    ra = client_for("ra")
    assert post(ra, f"/tenders/{tender_id}/tasks/{first}/status", status="open").status_code == 403
    assert post(ra, f"/tenders/{tender_id}/tasks/from-pack").status_code == 403
    ra_id = query(app, "SELECT user_id FROM memberships WHERE tender_id = ? AND role = 'review_approver'",
                  (tender_id,))[0][0]
    assert post(pm, f"/tenders/{tender_id}/tasks/{first}/assign", owner_user_id=ra_id).status_code == 302
    assert query(app, "SELECT owner_user_id FROM tasks WHERE task_id = ?", (first,))[0][0] == ra_id
    assert post(ra, f"/tenders/{tender_id}/tasks/{first}/status", status="open").status_code == 302
    assert "مهامي" in pm.get("/").get_data(as_text=True)
    ics = pm.get(f"/tenders/{tender_id}/calendar.ics")
    body = ics.get_data(as_text=True)
    assert ics.status_code == 200 and body.startswith("BEGIN:VCALENDAR") and "إغلاق المنافسة" in body
    assert body.count("BEGIN:VEVENT") >= 2 and "\r\n" in body
    page = pm.get(f"/tenders/{tender_id}").get_data(as_text=True)
    assert "مهام الفريق" in page and "من حزمة الإغلاق" in page and "خلصت" in page

    data = json.loads(pm.get(f"/tenders/{tender_id}/report.json").get_data(as_text=True))
    weighted = sum(c["weight"] * c["score"] / 100 for c in data["criteria"] if c["kind"] == "weighted")
    assert data["verdict"]["estimated_score"] == round(weighted, 1) >= data["meta"]["technical_pass_mark"]
    assert not data["alerts"] or not any(a["related"] for a in data["alerts"])
    word = Document(io.BytesIO(pm.get(f"/tenders/{tender_id}/report.docx").data))
    assert word.styles["Normal"].font.name == "Tajawal"

    csv = pm.get(f"/tenders/{tender_id}/rfi.csv")
    assert csv.status_code == 200 and csv.data.startswith("\ufeff".encode())
    assert post(pm, f"/tenders/{tender_id}/outcome", result="won", lesson="منهجية واضحة").status_code == 302
    entity = query(app, "SELECT issuing_entity FROM tenders WHERE tender_id = ?", (tender_id,))[0][0]
    library = pm.get("/library").get_data(as_text=True)
    assert entity in library and "1 (100%)" in library
    insights = pm.get("/insights").get_data(as_text=True)
    assert "مؤشرات الفوز والخسارة" in insights and "100%" in insights and "منهجية واضحة" in insights
    assert "فين بنخسر درجات" in insights and "75 من 100" in insights
    assert "أكتر ثغرات بتتكرر في عروضنا" in insights


def test_team_word_proposal_reviewed_end_to_end(thread_env, client_for):
    """003: the team writes its own proposal in Word, uploads it with the booklet from the browser,
    and JoUReady reviews it like a built one: findings, gaps, then the final report."""
    import io

    from docx import Document
    app = thread_env
    pm = client_for("pm")
    tender_id = post(pm, "/import", filename="cand.json").location.rstrip("/").rsplit("/", 1)[-1]
    assert post(pm, f"/tenders/{tender_id}/accept", decision="approved").status_code == 302
    rfp = (Path(app.config.exchange_dir) / "rfp.docx").read_bytes()
    assert post(pm, f"/tenders/{tender_id}/rfp", rfp=(io.BytesIO(rfp), "كراسة.docx")).status_code == 302
    booklet = f"{tender_id}-rfp.docx"
    assert (Path(app.config.exchange_dir) / booklet).is_file()

    doc = Document()
    for text in ("العرض الفني لشبكة المياه والصرف",
                 "منهجية التنفيذ: الحفر والتمديد وغرف التفتيش طبقًا للكود الصحي السعودي SBC 701.",
                 "الأحمال والإنشاءات المؤقتة حسب SBC 301.",
                 "مدة التنفيذ 18 شهرا، والهيكل التنظيمي يضم مدير مشروع بخبرة 15 سنة."):
        doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    assert post(pm, f"/tenders/{tender_id}/proposal-upload",
                proposal=(io.BytesIO(buf.getvalue()), "عرض الفريق.docx")).status_code == 302
    assert post(pm, f"/tenders/{tender_id}/review", rfp_name=booklet).status_code == 302
    reports = query(app, "SELECT report_id, proposal_version FROM review_reports WHERE tender_id = ?", (tender_id,))
    assert len(reports) == 1 and reports[0][1] == 1
    findings = query(app, "SELECT criterion_id, result, message FROM findings WHERE report_id = ?", (reports[0][0],))
    assert findings and any("801" in (m or "") for _, _, m in findings)
    assert not any(c == "ACT-01" for c, _, _ in findings)   # no ATPAS activity sections in a team proposal
    assert post(pm, f"/tenders/{tender_id}/registers", booklet=booklet).status_code == 302
    page = pm.get(f"/tenders/{tender_id}").get_data(as_text=True)
    assert "مرفوع من الفريق" in page
    # Coverage: the team proposal speaks to method and organisation, and is silent on quality and safety.
    assert "في العرض: «" in page and "العرض ساكت تقريبًا عن المعيار ده" in page
    data = json.loads(pm.get(f"/tenders/{tender_id}/report.json").get_data(as_text=True))
    assert any("العرض ساكت تقريبًا" in a["action"] for a in data["actions"])
    assert data["notes"]["coverage"] and False in data["notes"]["coverage"].values()
    assert "العرض ساكت تقريبًا" in pm.get(f"/tenders/{tender_id}/fix-pack").get_data(as_text=True)
    import io

    from docx import Document as _Doc
    word = _Doc(io.BytesIO(pm.get(f"/tenders/{tender_id}/report.docx").data))
    cells = [c.text for t in word.tables for r in t.rows for c in r.cells]
    assert "مش لاقيين له فقرة" in cells and "موجود" in cells
    # The proposed-staff file: every role the booklet asks for, with the CV status and a tailoring checklist.
    assert "ملف الكوادر المقترحة" in page
    staff = _Doc(io.BytesIO(pm.get(f"/tenders/{tender_id}/staffing.docx").data))
    text = "\n".join(p.text for p in staff.paragraphs)
    assert "ملف الكوادر المقترحة" in text and "☐" in text and "المطلوب:" in text
    assert staff.tables and staff.tables[0].rows[0].cells[0].text == "الوظيفة"
    # A second version that cites SBC 801 closes that gap; the page says so.
    doc2 = Document()
    for text in ("العرض الفني لشبكة المياه والصرف",
                 "منهجية التنفيذ طبقًا للكود الصحي السعودي SBC 701 والأحمال حسب SBC 301.",
                 "الحماية من الحريق في المرافق وفق SBC 801-2018."):
        doc2.add_paragraph(text)
    buf2 = io.BytesIO()
    doc2.save(buf2)
    assert post(pm, f"/tenders/{tender_id}/proposal-upload",
                proposal=(io.BytesIO(buf2.getvalue()), "عرض الفريق 2.docx")).status_code == 302
    assert post(pm, f"/tenders/{tender_id}/review", rfp_name=booklet).status_code == 302
    page = pm.get(f"/tenders/{tender_id}").get_data(as_text=True)
    assert "من الإصدار 1 للإصدار 2" in page and "اتقفلت 1 ثغرة" in page
    assert sum("العرض ساكت تقريبًا" in a["action"] for a in data["actions"]) == \
        list(data["notes"]["coverage"].values()).count(False)
    assert pm.get(f"/tenders/{tender_id}/report.json").status_code == 200
