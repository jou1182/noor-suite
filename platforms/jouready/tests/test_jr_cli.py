"""001 T075–T079: SBC references, seal, expected gaps, unreadable files, path confinement."""

import json
import sys
from pathlib import Path

import pytest
from docx import Document

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "platforms" / "jouready"))
sys.path.insert(0, str(REPO / "platforms" / "atpas"))
sys.path.insert(0, str(REPO / "samples" / "synthetic" / "tender-001"))
from atpas_cli.build import build  # noqa: E402
from jr_cli import seal  # noqa: E402
from jr_cli.docs import read_docx  # noqa: E402
from jr_cli.review import review  # noqa: E402
from jr_cli.sbc_refs import extract  # noqa: E402
from make_docs import write as write_rfp  # noqa: E402
from noor_contracts.validate import validate  # noqa: E402

TENDER = {"schema": "noor.tender/v1", "tender_id": "NT-2026-0001", "title": "شبكة مصطنعة",
          "issuing_entity": "جهة مصطنعة", "closing_at": "2027-02-15T10:00:00+03:00",
          "project_type": "water_network", "status": "accepted",
          "activity_codes": ["001", "002", "003", "004"], "synthetic": True}


@pytest.fixture
def files(tmp_path):
    rfp = write_rfp(tmp_path)
    library = json.loads((REPO / "samples/synthetic/tender-001/activities/activities.json").read_text(encoding="utf-8"))
    profile = json.loads((REPO / "config/identity/noor/profile.json").read_text(encoding="utf-8"))
    built = build(tender=TENDER, library=library, profile=profile, out_dir=tmp_path, version=1, requested_by="pm")
    return tmp_path, rfp, Path(built["docx"])


def _doc(tmp_path, *lines):
    doc = Document()
    for line in lines:
        doc.add_paragraph(line)
    path = tmp_path / "x.docx"
    doc.save(str(path))
    return read_docx(tmp_path, path)


def test_sbc_refs_normalise_arabic_and_hindi_digits(tmp_path):
    refs = extract(_doc(tmp_path, "حسب الكود السعودي ٣٠١", "SBC-701/2018 و SBC ۸۰۱"))
    assert [(r.code, r.edition, r.locator) for r in refs] == [("301", None, "p1"), ("701", "2018", "p2"),
                                                              ("801", None, "p2")]


def test_review_finds_expected_gaps_and_validates(files):
    root, rfp, proposal = files
    result = review(root=root, rfp_path=rfp, proposal_path=proposal, tender=TENDER, version=1,
                    out_dir=root / "review")
    report = json.loads(Path(result["report"]).read_text(encoding="utf-8"))
    texts = {report["rfp_sha256"]: read_docx(root, rfp).text,
             report["proposal_sha256"]: read_docx(root, proposal).text}
    validate(report, "review-report", quote_resolver=texts.get)
    mismatches = {(f["criterion_id"], f["message"]) for f in report["findings"] if f["result"] == "mismatch"}
    assert any(c == "SBC-01" and "SBC 801-2018" in m for c, m in mismatches)
    assert any(c == "ACT-01" and "004" in m for c, m in mismatches)
    assert len(mismatches) == 2
    assert all(f["result"] == "match" for f in report["findings"]
               if f["criterion_id"] == "SBC-01" and ("301" in f["message"] or "701" in f["message"]))
    gaps = json.loads(Path(result["gaps"]).read_text(encoding="utf-8"))
    assert len(gaps) == 2
    for gap in gaps:
        validate(gap, "gap-proposal")
    validate(json.loads(Path(result["seal"]).read_text(encoding="utf-8")), "seal")


def test_seal_detects_one_changed_byte(files):
    root, rfp, proposal = files
    result = review(root=root, rfp_path=rfp, proposal_path=proposal, tender=TENDER, version=1,
                    out_dir=root / "review")
    sealed = json.loads(Path(result["seal"]).read_text(encoding="utf-8"))
    paths = {"rfp": rfp, "proposal": proposal, "report": Path(result["report"])}
    assert seal.verify(sealed, paths) == []
    assert "not a signature" in sealed["notice"]
    for role, path in paths.items():
        original = path.read_bytes()
        path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        assert seal.verify(sealed, paths) == [role]
        path.write_bytes(original)


def test_unreadable_proposal_is_unverifiable_not_missing(files):
    root, rfp, _ = files
    broken = root / "broken.docx"
    broken.write_bytes(b"not a word file")
    result = review(root=root, rfp_path=rfp, proposal_path=broken, tender=TENDER, version=1,
                    out_dir=root / "review2")
    report = json.loads(Path(result["report"]).read_text(encoding="utf-8"))
    assert [f["result"] for f in report["findings"]] == ["unverifiable"]
    assert "تعذّر التحقق" in report["findings"][0]["message"]
    validate(report, "review-report")
    assert json.loads(Path(result["gaps"]).read_text(encoding="utf-8")) == []


def test_files_outside_root_are_refused(files, tmp_path_factory):
    root, rfp, proposal = files
    other = tmp_path_factory.mktemp("outside")
    with pytest.raises(PermissionError):
        review(root=other, rfp_path=rfp, proposal_path=proposal, tender=TENDER, version=1,
               out_dir=other / "r")


def test_international_standards_named_by_the_rfp_are_checked(tmp_path):
    """003 STD-01: a standard the booklet names by number and the proposal never cites becomes a gap."""
    rfp_doc = Document()
    for line in ("يتم دمك طبقات الردم وفق ASTM D-1557 بنسبة لا تقل عن 95%.",
                 "تكون المواسير طبقًا لـ BS EN 1401-1 وتختبر حسب AWWA C600."):
        rfp_doc.add_paragraph(line)
    rfp = tmp_path / "rfp.docx"
    rfp_doc.save(str(rfp))
    prop_doc = Document()
    prop_doc.add_paragraph("الدمك حسب ASTM D1557 والمواسير حسب BS EN 1401-1.")
    prop = tmp_path / "proposal.docx"
    prop_doc.save(str(prop))
    tender = {**TENDER, "activity_codes": []}
    result = review(root=tmp_path, rfp_path=rfp, proposal_path=prop, tender=tender, version=1,
                    out_dir=tmp_path / "out")
    report = json.loads(Path(result["report"]).read_text(encoding="utf-8"))
    std = {f["message"]: f["result"] for f in report["findings"] if f["criterion_id"] == "STD-01"}
    assert std == {"العرض بيذكر ASTM D1557 زي الكراسة.": "match", "العرض بيذكر BS EN 1401-1 زي الكراسة.": "match",
                   "الكراسة بتذكر AWWA C600 والعرض ما ذكرهاش.": "mismatch"}
    assert "STD-01" in report["checks_run"] and result["mismatches"] == 1
    texts = {report["rfp_sha256"]: read_docx(tmp_path, rfp).text,
             report["proposal_sha256"]: read_docx(tmp_path, prop).text}
    validate(report, "review-report", quote_resolver=texts.get)


def test_execution_period_longer_than_the_booklet_is_a_gap(tmp_path):
    """003 DUR-01: the proposal's stated execution period against the booklet's."""
    def docx(name, lines):
        d = Document()
        for line in lines:
            d.add_paragraph(line)
        path = tmp_path / name
        d.save(str(path))
        return path

    rfp = docx("rfp.docx", ["الضمان سنتان بعد الاستلام.", "مدة تنفيذ المشروع (١٢) شهرًا من تاريخ الاستلام."])
    tender = {**TENDER, "activity_codes": []}

    def run(lines, out):
        prop = docx(f"{out}.docx", lines)
        result = review(root=tmp_path, rfp_path=rfp, proposal_path=prop, tender=tender, version=1,
                        out_dir=tmp_path / out)
        report = json.loads(Path(result["report"]).read_text(encoding="utf-8"))
        texts = {report["rfp_sha256"]: read_docx(tmp_path, rfp).text,
                 report["proposal_sha256"]: read_docx(tmp_path, prop).text}
        validate(report, "review-report", quote_resolver=texts.get)
        return [(f["result"], f["message"]) for f in report["findings"] if f["criterion_id"] == "DUR-01"]

    assert run(["مدة التنفيذ المقترحة 18 شهرا."], "long") == [
        ("mismatch", "العرض بيقول مدة التنفيذ 18 شهرا، وده أطول من 12 شهرًا في الكراسة.")]
    assert run(["نلتزم بمدة تنفيذ 360 يوما."], "ok")[0][0] == "match"
    assert run(["منهجية الحفر والتمديد."], "silent")[0][0] == "mismatch"
    from jr_cli.docs import read_docx as rd
    from jr_cli.duration import period
    assert period(rd(tmp_path, docx("none.docx", ["الضمان سنتان."]))) is None
