import json

import pytest
from noor_registry.platforms_registry import ORDER, load_platforms, status_documents

EVIDENCE = {"exposure_closure_ref": "EXP-SYN-1", "route_enumeration_ref": "RT-SYN-1",
            "surface_catalog_ref": "SC-SYN-1", "iso_real_ref": "ISO-SYN-1"}


def test_fixed_inventory_and_status_contract():
    entries = load_platforms()
    assert set(entries) == set(ORDER)
    document = status_documents(entries, windows=True)
    assert document["schema"] == "noor.platform-status/v1"
    assert all(value["maturity"] == "L0" and value["fr010"] is None
               for value in document["platforms"].values())


def test_non_windows_atpas_is_unavailable():
    assert status_documents(load_platforms(), windows=False)["platforms"]["atpas"]["run_state"] == "unavailable_on_device"


def test_running_pending_is_not_cleared(tmp_path):
    entries = list(load_platforms().values())
    entries[0] = {**entries[0], "run_state": "running"}
    path = tmp_path / "platforms.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    loaded = load_platforms(path)
    assert status_documents(loaded, windows=True)["platforms"][entries[0]["platform_id"]]["run_state"] == "not_cleared_for_demo"


@pytest.mark.parametrize("change", [
    {},
    {"fr010": {"passed": 1, "total": 2, "at": "2026-10-27T00:00:00Z", "run_id": "FR-123456789abc"}},
    {"fr010": {"passed": 2, "total": 2, "at": "2026-10-27T00:00:00Z", "run_id": "FR-123456789abc"}},
])
def test_passed_gate_requires_complete_evidence_at_load(tmp_path, change):
    entries = list(load_platforms().values())
    entries[0] = {**entries[0], "demo_gate": "passed", **change}
    path = tmp_path / "platforms.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    with pytest.raises(ValueError, match="complete FR-010 evidence"):
        load_platforms(path)


def test_complete_count_record_with_decision_allows_running(tmp_path):
    entries = list(load_platforms().values())
    entries[0] = {**entries[0], "run_state": "running", "demo_gate": "passed",
                  "demo_gate_decision_ref": "AP-SYN-001", "snapshot_tree_sha256": "a" * 64,
                  **EVIDENCE,
                  "fr010": {"passed_count": 2, "total_count": 2,
                            "at": "2026-10-27T00:00:00Z", "run_id": "FR-123456789abc"}}
    path = tmp_path / "platforms.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    status = status_documents(load_platforms(path), windows=True)["platforms"][entries[0]["platform_id"]]
    assert status["run_state"] == "running" and status["fr010"]["passed"] == 2


@pytest.mark.parametrize("target", ["https://example.invalid", "http://localhost:5312", "http://127.0.0.2:5312"])
def test_non_loopback_refused_at_load(tmp_path, target):
    entries = list(load_platforms().values())
    entries[0] = {**entries[0], "upstream": target}
    path = tmp_path / "platforms.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    with pytest.raises(ValueError, match="loopback"):
        load_platforms(path)


# --- T029 (003): the remaining demo_gate rules — evidence and the owner's recorded decision ---

from noor_registry.authz import AuthzError, load_user  # noqa: E402
from noor_registry.db import open_db  # noqa: E402
from noor_registry.platforms_registry import passed_gate_gaps, record_demo_gate_decision  # noqa: E402

COUNT = {"passed_count": 3, "total_count": 3, "at": "2026-12-30T00:00:00Z", "run_id": "FR-123456789abc"}


@pytest.mark.parametrize("missing", ["exposure_closure_ref", "route_enumeration_ref",
                                     "surface_catalog_ref", "iso_real_ref"])
def test_passed_web_gate_names_each_missing_evidence(tmp_path, missing):
    entries = list(load_platforms().values())
    evidence = {k: v for k, v in EVIDENCE.items() if k != missing}
    entries[0] = {**entries[0], "demo_gate": "passed", "demo_gate_decision_ref": "AP-SYN-001",
                  "snapshot_tree_sha256": "a" * 64, "fr010": COUNT, **evidence}
    path = tmp_path / "platforms.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    with pytest.raises(ValueError, match=missing):
        load_platforms(path)


def test_desktop_platform_needs_no_iso_real():
    item = {k: v for k, v in EVIDENCE.items() if k != "iso_real_ref"}
    assert passed_gate_gaps("atpas", item) == []
    assert passed_gate_gaps("radar", item) == ["iso_real_ref"]


def _seed_entries(nmis_app):
    conn = open_db(nmis_app.config.data_dir)
    with conn:
        for platform_id, item in load_platforms().items():
            conn.execute(
                "INSERT INTO platform_entry (platform_id,display_name,upstream,browser_origin,run_state,"
                "maturity,provider_mode,demo_gate) VALUES (?,?,?,?,?,?,?,?)",
                (platform_id, item["display_key"], item["upstream"], item["browser_origin"],
                 item["run_state"], item["maturity"], item["provider_mode"], item["demo_gate"]))
    return conn


def test_owner_decision_writes_approval_and_updates_gate(nmis_app):
    conn = _seed_entries(nmis_app)
    with conn:
        approval = record_demo_gate_decision(conn, actor=load_user(conn, "pm"),
                                             platform_id="radar", gate="at_risk")
    row = conn.execute("SELECT subject_type, subject_id, actor_user_id FROM approvals WHERE approval_id=?",
                       (approval,)).fetchone()
    assert tuple(row) == ("demo_gate_decision", "radar:at_risk", "pm")
    assert conn.execute("SELECT demo_gate FROM platform_entry WHERE platform_id='radar'").fetchone()[0] == "at_risk"
    conn.close()


@pytest.mark.parametrize("user_id", ["mem", "view", "ra"])
def test_non_owner_cannot_decide_gate(nmis_app, user_id):
    conn = _seed_entries(nmis_app)
    actor = load_user(conn, user_id)
    with pytest.raises(AuthzError):
        with conn:
            record_demo_gate_decision(conn, actor=actor, platform_id="radar", gate="failed")
    assert conn.execute("SELECT count(*) FROM approvals WHERE subject_type='demo_gate_decision'").fetchone()[0] == 0
    conn.close()


def test_passed_decision_without_evidence_is_refused(nmis_app):
    conn = _seed_entries(nmis_app)
    with pytest.raises(ValueError):
        with conn:
            record_demo_gate_decision(conn, actor=load_user(conn, "pm"), platform_id="radar",
                                      gate="passed", entries=load_platforms())
    assert conn.execute("SELECT demo_gate FROM platform_entry WHERE platform_id='radar'").fetchone()[0] == "pending"
    conn.close()


def test_rejected_decision_is_recorded_but_changes_nothing(nmis_app):
    conn = _seed_entries(nmis_app)
    with conn:
        record_demo_gate_decision(conn, actor=load_user(conn, "pm"), platform_id="atpas",
                                  gate="failed", decision="rejected")
    assert conn.execute("SELECT demo_gate FROM platform_entry WHERE platform_id='atpas'").fetchone()[0] == "pending"
    conn.close()
