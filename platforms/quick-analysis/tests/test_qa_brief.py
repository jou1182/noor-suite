"""Local first look: SBC refs, suggested activity codes, contract, and no model/network use."""

import json
import sys
from pathlib import Path

from docx import Document

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "platforms" / "quick-analysis"))
sys.path.insert(0, str(REPO / "samples" / "synthetic" / "tender-001"))
from make_docs import write as write_rfp  # noqa: E402
from noor_contracts.validate import validate  # noqa: E402
from qa_cli.brief import main, run  # noqa: E402

LIBRARY = REPO / "samples/synthetic/tender-001/activities/activities.json"


def test_brief_lists_refs_and_suggests_codes(tmp_path):
    rfp = write_rfp(tmp_path)
    out = run(rfp=rfp, library=json.loads(LIBRARY.read_text(encoding="utf-8")), out_dir=tmp_path / "out",
              tender_id="NT-2026-0001")
    validate(out["record"], "qa-analysis")
    assert out["result"]["sbc_refs"] == ["SBC 301", "SBC 701", "SBC 801-2018"]
    codes = [s["code"] for s in out["result"]["suggested_activities"]]
    assert {"001", "003"} <= set(codes)
    text = "\n".join(p.text for p in Document(out["brief"]).paragraphs)
    assert "بلا أحكام بالدليل" in text and "[001]" in text
    assert out["record"]["provider_mode"] == "local" and out["record"]["nature"] == "general_first_look_no_evidence"


def test_cli_fails_cleanly_on_unreadable_file(tmp_path, capsys):
    bad = tmp_path / "bad.docx"
    bad.write_bytes(b"x")
    assert main(["--rfp", str(bad), "--library", str(LIBRARY), "--out-dir", str(tmp_path / "o")]) == 2
    assert "analysis failed" in capsys.readouterr().err
