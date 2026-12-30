"""001 T081 / 003 FR-304: a JoUReady gap reaches NMIS as a proposal and becomes a task
only after two recorded decisions (review_approver, then approver). Synthetic data only."""

import pytest
from app_fixtures import TENDER_ID, give_membership, post, query
from noor_registry.db import open_db, utc_now

KEY = "c" * 64
OTHER_KEY = "d" * 64


def _enable_review_approver(nmis_app):
    conn = open_db(nmis_app.config.data_dir)
    with conn:
        conn.execute("UPDATE users SET enabled = 1, operator_label = 'مشغّل اختبار مصطنع' WHERE user_id = 'ra'")
    conn.close()


def _report(nmis_app, report_id="RR-aaaaaaaaaaaa", key=KEY):
    conn = open_db(nmis_app.config.data_dir)
    with conn:
        if not conn.execute("SELECT 1 FROM review_reports WHERE report_id = ?", (report_id,)).fetchone():
            conn.execute(
                "INSERT INTO review_reports (report_id, tender_id, proposal_version, proposal_sha256,"
                " rfp_sha256, checks_run, limitations) VALUES (?, ?, 1, ?, ?, '[]', '[]')",
                (report_id, TENDER_ID, "a" * 64, "b" * 64))
        conn.execute(
            "INSERT INTO findings (finding_key, report_id, criterion_id, result, sources, message)"
            " VALUES (?, ?, 'SBC-01', 'mismatch', '[]', 'إحالة ناقصة (مصطنعة)')", (key, report_id))
        conn.execute(
            "INSERT INTO gap_proposals (finding_key, tender_id, report_id, proposal_version, criterion_id,"
            " summary) VALUES (?, ?, ?, 1, 'SBC-01', 'إحالة ناقصة إلى الكود (مصطنعة)')",
            (key, TENDER_ID, report_id))
    conn.close()
    return report_id


@pytest.fixture
def roles(nmis_app):
    _enable_review_approver(nmis_app)
    give_membership(nmis_app, "ra", TENDER_ID, "review_approver")
    give_membership(nmis_app, "pm", TENDER_ID, "approver")
    give_membership(nmis_app, "mem", TENDER_ID, "member")


def _finding_url(report_id, key=KEY):
    return f"/tenders/{TENDER_ID}/gaps/{report_id}/{key}/finding"


def _task_url(report_id, key=KEY):
    return f"/tenders/{TENDER_ID}/gaps/{report_id}/{key}/task"


def _gap(nmis_app, report_id, key=KEY):
    return query(nmis_app, "SELECT state, task_id FROM gap_proposals WHERE report_id=? AND finding_key=?",
                 (report_id, key))[0]


def test_two_decisions_turn_a_gap_into_one_task(nmis_app, client_for, roles):
    report = _report(nmis_app)
    assert post(client_for("ra"), _finding_url(report), decision="approved_with_reservation",
                reservations="تحفظ مصطنع").status_code == 302
    assert _gap(nmis_app, report)["state"] == "finding_approved"
    assert post(client_for("pm"), _task_url(report), decision="approved").status_code == 302
    gap = _gap(nmis_app, report)
    assert gap["state"] == "task_created" and gap["task_id"]
    task = query(nmis_app, "SELECT * FROM tasks WHERE task_id=?", (gap["task_id"],))[0]
    assert task["origin"] == f"gap:{KEY}" and task["tender_id"] == TENDER_ID and task["proposal_version"] == 1
    decisions = query(nmis_app, "SELECT subject_type, decision, reservations, actor_user_id FROM approvals"
                                " WHERE subject_type IN ('finding','gap_task') ORDER BY decided_at")
    assert [(d["subject_type"], d["actor_user_id"]) for d in decisions] == [("finding", "ra"), ("gap_task", "pm")]
    assert decisions[0]["reservations"] == "تحفظ مصطنع"
    assert query(nmis_app, "SELECT approval_state FROM findings WHERE finding_key=?", (KEY,))[0][0] == \
        "approved_with_reservation"


def test_second_review_with_same_key_links_existing_task(nmis_app, client_for, roles):
    first = _report(nmis_app, "RR-aaaaaaaaaaaa")
    post(client_for("ra"), _finding_url(first), decision="approved")
    post(client_for("pm"), _task_url(first))
    second = _report(nmis_app, "RR-bbbbbbbbbbbb")
    post(client_for("ra"), _finding_url(second), decision="approved")
    post(client_for("pm"), _task_url(second))
    assert _gap(nmis_app, first)["task_id"] == _gap(nmis_app, second)["task_id"]
    assert len(query(nmis_app, "SELECT 1 FROM tasks WHERE origin=?", (f"gap:{KEY}",))) == 1


@pytest.mark.parametrize("user_id", ["pm", "mem", "view"])
def test_only_review_approver_decides_the_finding(nmis_app, client_for, roles, user_id):
    report = _report(nmis_app)
    assert post(client_for(user_id), _finding_url(report), decision="approved").status_code in (401, 403)
    assert _gap(nmis_app, report)["state"] == "pending"


@pytest.mark.parametrize("user_id", ["ra", "mem", "view"])
def test_only_approver_creates_the_task(nmis_app, client_for, roles, user_id):
    report = _report(nmis_app)
    post(client_for("ra"), _finding_url(report), decision="approved")
    assert post(client_for(user_id), _task_url(report)).status_code in (401, 403)
    assert _gap(nmis_app, report)["state"] == "finding_approved"


def test_task_before_finding_decision_is_refused(nmis_app, client_for, roles):
    report = _report(nmis_app)
    assert post(client_for("pm"), _task_url(report)).status_code == 409
    assert not query(nmis_app, "SELECT 1 FROM tasks WHERE origin LIKE 'gap:%'")


def test_rejected_finding_never_becomes_a_task(nmis_app, client_for, roles):
    report = _report(nmis_app)
    post(client_for("ra"), _finding_url(report), decision="rejected")
    assert _gap(nmis_app, report)["state"] == "rejected"
    assert post(client_for("pm"), _task_url(report)).status_code == 409


def test_unknown_gap_and_bad_decision(nmis_app, client_for, roles):
    report = _report(nmis_app)
    assert post(client_for("ra"), _finding_url(report, OTHER_KEY), decision="approved").status_code == 409
    assert post(client_for("ra"), _finding_url(report), decision="maybe").status_code == 409


def test_tender_page_shows_gap_actions(nmis_app, client_for, roles):
    _report(nmis_app)
    html = client_for("ra").get(f"/tenders/{TENDER_ID}").get_data(as_text=True)
    assert "سجّل قرار الحكم" in html and "مقترحة" in html


def test_utc_now_is_available():
    assert utc_now().endswith("Z") or "+" in utc_now()
