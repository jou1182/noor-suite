"""Booklet registers by code, the knowledge library and the AI provider settings (2026-12-30)."""

import sys
from pathlib import Path

from app_fixtures import password_for, post

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "samples" / "synthetic" / "tender-001"))


def test_registers_from_the_sample_booklet(tmp_path):
    from make_docs import write
    from noor_registry import booklet
    regs = booklet.registers(write(tmp_path))
    assert [c["weight"] for c in regs["criteria"]] == [35, 20, 30, 15]
    assert regs["weight_total"] == 100 and regs["passing_mark"] == 70
    assert len(regs["gates"]) == 1 and len(regs["boq"]) == 3
    assert any(r["type"] == "M" for r in regs["requirements"])
    sheet = booklet.score_sheet(regs["criteria"], regs["gates"], {"E-01": {"score": 60}})
    assert sheet["weighted"] == 21.0  # 35 × 60 / 100
    assert sheet["recover_first"][0]["id"] == "E-03"  # 30 points not marked yet


def test_arabic_normalisation():
    from noor_registry.booklet import normalize
    assert normalize("الكمّيةُ ٣٥") == "الكميه 35"


def test_library_and_ai_settings_are_owner_scoped(client_for):
    assert client_for("pm").get("/library").status_code == 200
    assert client_for("view").get("/library").status_code == 200
    assert client_for("pm").get("/settings/ai").status_code == 200
    assert client_for("view").get("/settings/ai").status_code == 403


FAKE_KEY = "sk-test-" + "0" * 10 + "abcd"  # synthetic, built so no key-like literal sits in the repo


def test_ai_settings_need_the_owner_password_and_hide_the_key(nmis_app, client_for):
    pm = client_for("pm")
    post(pm, "/settings/ai", mode="cloud", base_url="https://api.example.com/v1", model="m-1",
         api_key=FAKE_KEY, owner_password="wrong")  # noqa: S106 - synthetic
    assert "مزود سحابي" not in pm.get("/settings/ai").get_data(as_text=True).split("الاختيار الحالي")[1][:400]
    post(pm, "/settings/ai", mode="cloud", base_url="https://api.example.com/v1", model="m-1",
         api_key=FAKE_KEY, owner_password=password_for(nmis_app, "pm"))  # noqa: S106
    page = pm.get("/settings/ai").get_data(as_text=True)
    assert "…abcd" in page and FAKE_KEY not in page
    stored = (Path(nmis_app.config.data_dir) / "ai_provider.json")
    assert oct(stored.stat().st_mode)[-3:] == "600"


def test_cloud_provider_must_use_https(nmis_app, client_for):
    pm = client_for("pm")
    post(pm, "/settings/ai", mode="cloud", base_url="http://api.example.com/v1", model="m",
         api_key="k" * 20, owner_password=password_for(nmis_app, "pm"))
    assert not (Path(nmis_app.config.data_dir) / "ai_provider.json").exists()


def test_expiry_is_read_from_the_file_name():
    from noor_registry.views_knowledge import expiry_from_name
    assert expiry_from_name("GOSI_EXP-17-01-2027.pdf") == "2027-01-17"
    assert expiry_from_name("ISO_9001-EXP-27-11-2028.pdf") == "2028-11-27"
    assert expiry_from_name("profile.pdf") is None


def test_proposal_outline_sends_criteria_to_sections():
    from noor_registry.knowledge import proposal_outline
    out = proposal_outline([
        {"id": "E-01", "group": "المنهجية", "name": "منهجية التنفيذ", "weight": 35},
        {"id": "E-02", "group": "الجودة", "name": "خطة الجودة والسلامة", "weight": 20},
        {"id": "E-03", "group": "الكوادر", "name": "خبرة الفريق والسير الذاتية", "weight": 30},
        {"id": "E-04", "group": "", "name": "شيء غير مصنف", "weight": 15},
    ])
    by = {s["no"]: s for s in out}
    assert by["4"]["weight"] == 20 and by["6"]["weight"] == 30
    assert by["3"]["weight"] == 50
    assert any(i["guessed"] for i in by["3"]["items"])
    assert sum(s["weight"] for s in out) == 100


def test_staffing_match_reads_roles_years_and_cvs():
    from noor_registry.knowledge import staffing_match
    regs = {"requirements": [
        {"id": "REQ-001", "text": "يجب تعيين مدير مشروع بخبرة لا تقل عن 15 سنة في مشاريع المياه",
         "words": ["مشاريع", "المياه", "مدير"]},
        {"id": "REQ-002", "text": "يلتزم المقاول بتوفير مسؤول سلامة متفرغ", "words": ["متفرغ"]},
    ], "criteria": []}
    cvs = [{"title": "أحمد علي - مدير مشروع (18 سنة)"}, {"title": "Omar - Project Manager 8 years"},
           {"title": "سالم - مساح"}]
    out = {r["role"]: r for r in staffing_match(regs, cvs)}
    assert out["مدير المشروع"]["years"] == 15 and out["مدير المشروع"]["status"] == "OK"
    assert out["مدير المشروع"]["cvs"] == ["أحمد علي - مدير مشروع (18 سنة)"]
    assert out["مسؤول سلامة"]["status"] == "INSUFFICIENT"
    weak = {r["role"]: r for r in staffing_match(regs, cvs[1:])}
    assert weak["مدير المشروع"]["status"] == "WEAK_MATCH"


def test_image_only_pdf_is_flagged_when_no_ocr_engine(tmp_path, monkeypatch):
    from noor_registry import booklet
    from pypdf import PdfWriter
    pdf = tmp_path / "scan.pdf"
    w = PdfWriter()
    w.add_blank_page(width=595, height=842)
    with pdf.open("wb") as fh:
        w.write(fh)
    monkeypatch.setattr(booklet, "ocr_engine", lambda: None)
    regs = booklet._registers_pdf(pdf)
    assert regs["scan"]["scanned"] == [1] and regs["scan"]["still_need_ocr"] == [1]
    assert any("Tesseract" in n for n in regs["notes"])


def test_ai_cost_gate_stops_before_spending():
    import pytest
    from noor_registry import ai_provider
    cloud = {"mode": "cloud", "base_url": "https://api.example.com/v1", "model": "m", "api_key": "x" * 12,
             "price_in": 900.0, "price_out": 900.0, "cost_cap": 0.01}
    est = ai_provider.estimate(cloud, "نص " * 3000)
    assert est["usd"] > est["cap"]
    with pytest.raises(ai_provider.ProviderError, match="السقف"):
        ai_provider.summarize_requirements(cloud, "نص " * 3000)
    local = dict(cloud, mode="local", base_url="http://127.0.0.1:11434/v1")
    assert ai_provider.estimate(local, "نص " * 3000)["usd"] == 0


def test_consistency_finds_duration_city_and_placeholder():
    from noor_registry.consistency import check
    booklet = "مدة تنفيذ المشروع (30) شهراً في المدينة المنورة."
    proposal = "خطة التنفيذ: مدة المشروع 20 شهرا.\nالموقع: الدمام.\nمدير المشروع: XXXX"
    kinds = {f["kind"] for f in check(booklet, proposal)}
    assert kinds == {"duration", "city", "placeholder"}
    assert check(booklet, "مدة تنفيذ المشروع 30 شهرا في المدينة المنورة") == []
    # Whole words only: «الخبرة» is expertise, not the city الخبر; «العلاقة» is not العلا.
    assert check(booklet, "الكوادر ذات الخبرة والعلاقة مع الجهة في المدينة المنورة") == []
    assert [f["kind"] for f in check(booklet, "نفذنا مشروعًا مماثلًا بالرياض")] == ["city"]


def test_rfi_csv_is_excel_safe(nmis_app, client_for):
    from noor_registry.views_knowledge import _csv_cell
    assert _csv_cell("=HYPERLINK(1)") == "'=HYPERLINK(1)" and _csv_cell("سؤال") == "سؤال"
    from app_fixtures import candidate, give_creation_grant, write_exchange
    give_creation_grant(nmis_app, "pm")
    write_exchange(nmis_app, "cand.json", candidate())
    pm = client_for("pm")
    tid = post(pm, "/import", filename="cand.json").location.rstrip("/").rsplit("/", 1)[-1]
    resp = pm.get(f"/tenders/{tid}/rfi.csv")
    assert resp.status_code == 200 and resp.data.startswith("\ufeff".encode())


def test_same_file_is_not_added_twice_and_entity_is_kept(nmis_app, client_for):
    import io
    pm = client_for("pm")
    pdf = b"%PDF-1.4 synthetic evidence"

    def send(title):
        return post(pm, "/library/evidence", kind="cr", title=title, entity="sister", data_class="synthetic",
                    file=(io.BytesIO(pdf), "CR_EXP-01-01-2030.pdf"))
    assert send("سجل تجاري").status_code == 302
    second = send("نفس السجل باسم تاني")
    assert second.status_code == 409 and "مرفوع قبل كده" in second.get_data(as_text=True)
    page = pm.get("/library").get_data(as_text=True)
    assert "شركة شقيقة" in page and "2030-01-01" in page


def test_fix_pack_page_and_board(nmis_app, client_for):
    from app_fixtures import candidate, give_creation_grant, write_exchange
    from noor_registry.knowledge import fix_pack
    pack = fix_pack({"failing_gates": [{"id": "G-01", "name": "شهادة التصنيف"}], "recover_first": []},
                    {"requirements": [{"id": "REQ-001", "type": "D", "text": "يقدم شهادة", "criterion": "—"}],
                     "criteria": [{"id": "E-01", "name": "خطة الجودة", "weight": 10}]},
                    [{"role": "مدير المشروع", "years": 10, "status": "INSUFFICIENT"}],
                    [{"title": "علي - مدير مشروع (12 سنة)"}], None, {"missing": [], "expiring": []}, [], None)
    assert pack["board"][0]["prio"] == 1 and pack["plans"][0]["title"] == "خطة الجودة"
    assert pack["alternatives"][0]["options"] == ["علي - مدير مشروع (12 سنة)"]
    give_creation_grant(nmis_app, "pm")
    write_exchange(nmis_app, "cand.json", candidate())
    pm = client_for("pm")
    tid = post(pm, "/import", filename="cand.json").location.rstrip("/").rsplit("/", 1)[-1]
    assert "لوحة الإغلاق" in pm.get(f"/tenders/{tid}/fix-pack").get_data(as_text=True)


def test_final_report_follows_the_constitution(tmp_path, nmis_app, client_for):
    import json

    from app_fixtures import candidate, give_creation_grant, write_exchange
    from make_docs import write
    from noor_registry import booklet, report
    write(tmp_path)
    regs = booklet.registers(tmp_path / "rfp.docx")
    marks = {regs["gates"][0]["id"]: {"status": "FC"}, "E-01": {"score": 80, "status": "FC"}}
    sheet = booklet.score_sheet(regs["criteria"], regs["gates"], marks)
    pack = {"board": [], "alternatives": []}
    rep = report.build({"title": "ت", "issuing_entity": "ج", "etimad_ref": None, "tender_id": "NT-2026-0001",
                        "project_type": "water_network"}, regs, marks, sheet, None, pack, [])
    assert {c["kind"] for c in rep["criteria"]} == {"gate", "weighted"}
    assert all(q["id"] not in {c["id"] for c in rep["compliance"]} for q in rep["mandatory"])
    assert rep["unjudged"] and "اتحوّل" in rep["verdict"]["summary"]
    assert rep["verdict"]["status"] in report.VERDICTS
    give_creation_grant(nmis_app, "pm")
    write_exchange(nmis_app, "cand.json", candidate())
    pm = client_for("pm")
    tid = post(pm, "/import", filename="cand.json").location.rstrip("/").rsplit("/", 1)[-1]
    assert pm.get(f"/tenders/{tid}/report").status_code == 409
    folder = Path(nmis_app.config.data_dir) / "registers"
    folder.mkdir(exist_ok=True)
    regs["inquiry_deadline"] = "2027-01-20"
    (folder / f"{tid}.json").write_text(json.dumps(regs, ensure_ascii=False), encoding="utf-8")
    ics = pm.get(f"/tenders/{tid}/calendar.ics").get_data(as_text=True)
    assert "آخر موعد للاستفسارات" in ics and "20270120T060000Z" in ics
    assert "آخر موعد للاستفسارات في الكراسة" in pm.get(f"/tenders/{tid}").get_data(as_text=True)
    # Home: a deadline in the next two weeks shows with its countdown.
    from datetime import date, timedelta
    (folder / f"{tid}.json").write_text(json.dumps({**regs, "inquiry_deadline": (
        date.today() + timedelta(days=3)).isoformat()}, ensure_ascii=False), encoding="utf-8")
    home = pm.get("/").get_data(as_text=True)
    assert "مواعيد الأسبوعين الجايين" in home and "بعد 3 يوم" in home
    (folder / f"{tid}.json").write_text(json.dumps(regs, ensure_ascii=False), encoding="utf-8")
    page = pm.get(f"/tenders/{tid}/report").get_data(as_text=True)
    assert "الملخص التنفيذي" in page
    tender_page = pm.get(f"/tenders/{tid}")
    assert tender_page.status_code == 200 and "هيكل العرض الفني حسب معايير الكراسة" in tender_page.get_data(as_text=True)
    data = json.loads(pm.get(f"/tenders/{tid}/report.json").get_data(as_text=True))
    assert set(data) >= {"meta", "verdict", "criteria", "mandatory", "compliance"} and "unjudged" not in data
    word = pm.get(f"/tenders/{tid}/report.docx")
    assert word.status_code == 200 and word.data.startswith(b"PK")
    import io as _io

    from docx import Document
    wdoc = Document(_io.BytesIO(word.data))
    text = "\n".join(p.text for p in wdoc.paragraphs)
    assert "الملخص التنفيذي" in text and wdoc.styles["Normal"].font.name == "Tajawal"


def test_sbc_parts_named_by_the_booklet_and_suggested_by_type():
    from noor_registry.booklet import codes_named
    from noor_registry.knowledge import standards_for
    assert codes_named("يلتزم المقاول بكود البناء السعودي SBC 304 و SBC-301 وSBC ٣٠٤") == ["304", "301"]
    rows = dict(standards_for("buildings"))
    assert any("SBC 801" in x for x in rows["كود البناء السعودي"])
    assert "كود الطرق السعودي SHC" in dict(standards_for("roads"))["الطرق"]


def test_team_proposal_upload_becomes_a_version(nmis_app, client_for):
    import io

    from app_fixtures import candidate, give_creation_grant, query, write_exchange
    give_creation_grant(nmis_app, "pm")
    write_exchange(nmis_app, "cand.json", candidate())
    pm = client_for("pm")
    tid = post(pm, "/import", filename="cand.json").location.rstrip("/").rsplit("/", 1)[-1]
    assert post(pm, f"/tenders/{tid}/accept", decision="approved").status_code == 302
    bad = post(pm, f"/tenders/{tid}/proposal-upload", proposal=(io.BytesIO(b"not a docx"), "p.docx"))
    assert bad.status_code == 400
    ok = post(pm, f"/tenders/{tid}/proposal-upload", proposal=(io.BytesIO(b"PK\x03\x04synthetic"), "p.docx"))
    assert ok.status_code == 302
    rows = query(nmis_app, "SELECT version, activity_codes FROM proposal_versions WHERE tender_id = ?", (tid,))
    assert [tuple(r) for r in rows] == [(1, '["uploaded"]')]
    assert "مرفوع من الفريق" in pm.get(f"/tenders/{tid}").get_data(as_text=True)


def test_consistency_reads_english_tenders_too():
    from noor_registry.consistency import check
    booklet = "The Works shall be completed within 24 months. Site: Dhurma, Riyadh Region."
    proposal = "Project duration: 18 months.\nOur team mobilises from Dammam yard to Dhurma."
    kinds = sorted(f["kind"] for f in check(booklet, proposal))
    assert kinds == ["city", "duration"]


def test_past_scores_learn_from_earlier_tenders(tmp_path):
    import json

    from noor_registry import knowledge
    (tmp_path / "registers").mkdir()
    (tmp_path / "registers" / "NT-2026-0001.json").write_text(json.dumps({"criteria": [
        {"id": "E-01", "name": "خطة الجودة والسلامة", "words": ["خطه", "الجوده", "السلامه"], "weight": 20}]}))
    with knowledge.open_kb(tmp_path) as kb:
        kb.execute("INSERT INTO marks (tender_id, item_id, score, status, marked_by, marked_at)"
                   " VALUES ('NT-2026-0001', 'E-01', 45, 'PC', 'pm', 'now')")
        past = knowledge.past_scores(kb, tmp_path, "NT-2026-0002",
                                     [{"id": "E-03", "words": ["خطه", "الجوده", "البيئه"]}])
    assert past == {"E-03": {"avg": 45, "tenders": 1}}


def test_insights_page_explains_itself_when_nothing_is_recorded(nmis_app, client_for):
    page = client_for("pm").get("/insights")
    text = page.get_data(as_text=True)
    assert page.status_code == 200 and "لسه مفيش نتيجة ترسية متسجلة" in text and "لسه مفيش درجات" in text


def test_empty_vault_offers_marked_sample_assets_once(nmis_app, client_for):
    pm = client_for("pm")
    assert "حط مستندات عينة" in pm.get("/library").get_data(as_text=True)
    assert post(pm, "/library/sample").status_code == 302
    page = pm.get("/library").get_data(as_text=True)
    assert "شهادة الزكاة والدخل (عينة)" in page and "تجريبي" in page and "منتهي" in page
    assert "حط مستندات عينة" not in page
    # Home: the chamber certificate (25 days out) shows; the expired one and the 40-day one do not.
    home = pm.get("/").get_data(as_text=True)
    assert "ينتهي مستند الشركة" in home and "شهادة الغرفة التجارية (عينة)" in home
    assert "شهادة الزكاة والدخل (عينة)" not in home and "التأمينات الاجتماعية (عينة)" not in home
    assert post(pm, "/library/sample").status_code == 409


def test_booklet_period_skips_warranty_and_reads_arabic_digits():
    from noor_registry.booklet import period_of
    assert period_of("الضمان 24 شهرا بعد الاستلام. مدة تنفيذ المشروع (١٢) شهرًا من تاريخ الاستلام.") == "12 شهرًا"
    assert period_of("مدة العقد 365 يوما") == "365 يوما"
    assert period_of("الضمان سنتان") is None


def test_clarification_asks_for_a_missing_period_once():
    import sqlite3

    from noor_registry.knowledge import clarification_questions
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("CREATE TABLE review_reports (report_id TEXT, tender_id TEXT);"
                       "CREATE TABLE findings (report_id TEXT, criterion_id TEXT, result TEXT, message TEXT);")
    # A gap in our own proposal is for the team, never a question to the client.
    conn.execute("INSERT INTO review_reports VALUES ('RR-1', 'NT-1')")
    conn.execute("INSERT INTO findings VALUES ('RR-1', 'STD-01', 'mismatch', 'الكراسة بتذكر AWWA C600 والعرض ما ذكرهاش.')")
    regs = {"criteria": [{"id": "E-01", "weight": 100}], "weight_total": 100, "passing_mark": 70, "period": None}
    qs = clarification_questions(conn, "NT-1", {"result": {"sbc_refs": ["301"], "dates": []}}, regs)
    assert sum("مدة" in q for q in qs) == 1 and any("مدة تنفيذ المشروع المعتمدة" in q for q in qs)
    assert not any("AWWA" in q or "STD-01" in q for q in qs)
    qs = clarification_questions(conn, "NT-1", {"result": {"sbc_refs": ["301"], "dates": []}},
                                 {**regs, "period": "12 شهرًا"})
    assert not any("مدة" in q for q in qs)


def test_review_gaps_count_each_tenders_latest_review_only():
    import sqlite3

    from noor_registry.knowledge import review_gaps
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        "CREATE TABLE review_reports (report_id TEXT, tender_id TEXT, proposal_version INTEGER);"
        "CREATE TABLE findings (report_id TEXT, criterion_id TEXT, result TEXT);"
        "INSERT INTO review_reports VALUES ('A1','T1',1),('A2','T1',2),('B1','T2',1);"
        "INSERT INTO findings VALUES ('A1','SBC-01','mismatch'),('A1','STD-01','mismatch'),"
        "('A2','STD-01','mismatch'),('A2','STD-01','mismatch'),('A2','SBC-01','match'),"
        "('B1','STD-01','mismatch'),('B1','DUR-01','mismatch');")
    out = review_gaps(conn)
    # T1's first review (SBC-01 gap) was superseded by version 2, where SBC-01 matches.
    assert [(g["check"], g["tenders"], g["gaps"]) for g in out] == [("STD-01", 2, 3), ("DUR-01", 1, 1)]
    assert out[0]["label"] == "المواصفات الدولية اللي الكراسة بتسميها"


def test_booklet_inquiry_deadline_gregorian_only():
    from noor_registry.booklet import inquiry_deadline_of
    assert inquiry_deadline_of("آخر موعد لتلقي الاستفسارات: ٢٠/٠١/٢٠٢٧") == "2027-01-20"
    assert inquiry_deadline_of("اخر يوم للاستفسارات 2027-1-5") == "2027-01-05"
    assert inquiry_deadline_of("آخر موعد لتقديم العروض 2027-02-15") is None
    assert inquiry_deadline_of("آخر موعد للاستفسارات 1448-07-10") is None   # Hijri


def test_certificate_claims_against_the_vault():
    from noor_registry.knowledge import certificate_claims
    vault = [{"title": "ISO 9001:2015", "valid_until": "2028-01-01"},
             {"title": "ISO 45001 السلامة", "valid_until": "2027-01-10"}]
    text = "الشركة حاصلة على ISO 9001 وISO 45001 وISO 14001."
    out = {c["name"]: c["status"] for c in certificate_claims(text, vault, "2027-02-15T10:00:00+03:00")}
    assert out == {"ISO 9001": "backed", "ISO 14001": "missing", "ISO 45001": "expires"}
    assert certificate_claims("منهجية التنفيذ", vault, None) == []


def test_fix_pack_lists_certificates_the_proposal_cannot_back():
    from noor_registry.knowledge import fix_pack
    claims = [{"name": "ISO 14001", "status": "missing", "doc": None},
              {"name": "ISO 45001", "status": "expires", "doc": "ISO 45001"},
              {"name": "ISO 9001", "status": "backed", "doc": "ISO 9001"}]
    pack = fix_pack(None, None, [], [], None, {"missing": [], "expiring": []}, [], None, None, claims)
    whats = [b["what"] for b in pack["board"]]
    assert "العرض بيذكر ISO 14001 ومفيش شهادة ليها في الخزنة" in whats
    assert "شهادة ISO 45001 بتنتهي قبل الإغلاق" in whats and not any("9001" in w for w in whats)


def test_monitoring_is_not_an_inspector_role():
    from noor_registry.knowledge import _roles_in
    assert _roles_in("ضبط ومراقبة الجودة") == set()
    assert _roles_in("مراقب موقع بخبرة 8 سنوات") == {"مراقب"}
