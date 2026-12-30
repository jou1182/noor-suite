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
