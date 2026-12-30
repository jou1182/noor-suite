"""001 T093 / 003 US1: one synthetic tender through every stage, from one home, offline.

radar candidate (exchange) → NMIS import → accept + template tasks → ATPAS build (Word)
→ JoUReady review (report, seal, gaps; all "proposed") → review_approver decides the
findings → approver turns gaps into tasks. Every child process runs with the network guard.
"""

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

    # W4 JoUReady review
    response = post(pm, f"/tenders/{tender_id}/review", rfp_name="rfp.docx")
    assert response.status_code == 302, response.get_data(as_text=True)
    report = query(app, "SELECT * FROM review_reports WHERE tender_id=?", (tender_id,))[0]
    assert report["approval_state"] == "proposed" and report["seal_artifact_id"]
    gaps = query(app, "SELECT * FROM gap_proposals WHERE tender_id=? ORDER BY criterion_id", (tender_id,))
    assert [g["criterion_id"] for g in gaps] == ["ACT-01", "SBC-01"]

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
    assert post(pm, "/radar/..%2Fx/send").status_code in (404, 409)
