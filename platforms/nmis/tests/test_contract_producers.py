"""002 T008 (003 S305): what the real producers emit passes the full contract validator.

Consumer-side rejection (extra field, absolute path, unknown version) is covered in
packages/noor_contracts/tests/test_suite_contracts.py; here the producer half of the
table runs for every contract whose producer exists in this repository today.
Synthetic data only.
"""

import base64
import json
from pathlib import Path

import pytest
from app_fixtures import TENDER_ID, give_membership
from noor_contracts.validate import validate
from noor_registry import sso
from noor_registry.authz import load_user
from noor_registry.db import open_db
from noor_registry.platforms_registry import BROWSER_ORIGINS, load_platforms, status_documents

REPO = Path(__file__).resolve().parents[3]


def _payload(assertion: str) -> dict:
    return json.loads(base64.urlsafe_b64decode(assertion.split(".")[1] + "=="))


@pytest.mark.parametrize("platform_id", sorted(BROWSER_ORIGINS))
@pytest.mark.parametrize("user_id", ["pm", "mem", "view", "ra"])
def test_principal_producer_passes_validator(nmis_app, client_for, platform_id, user_id):
    client_for("pm")
    conn = open_db(nmis_app.config.data_dir)
    parent = conn.execute("SELECT * FROM system_session").fetchone()
    key = nmis_app.app.extensions["noor_registry"]["signing_key"]
    bindings = nmis_app.app.extensions["noor_registry"]["bindings"]
    assertion = sso.sign_assertion(key, load_user(conn, user_id), platform_id, "light",
                                   parent["csrf_token"], "a" * 64, bindings)
    validate(_payload(assertion), "principal")
    conn.close()


@pytest.mark.parametrize("action", ["read", "upload_analyze"])
def test_authz_decision_producer_passes_validator(nmis_app, client_for, monkeypatch, action):
    monkeypatch.setenv("NOOR_PLATFORM_KEY_RADAR", "synthetic-platform-key")
    give_membership(nmis_app, "pm", TENDER_ID, "approver")
    client_for("pm")
    conn = open_db(nmis_app.config.data_dir)
    parent = conn.execute("SELECT * FROM system_session").fetchone()
    psid = sso.exchange_entry(conn, sso.entry_code(conn, parent["sid_hash"], "radar"), "radar")
    ext = nmis_app.app.extensions["noor_registry"]
    assertion = sso.sign_assertion(ext["signing_key"], load_user(conn, "pm"), "radar", "system",
                                   parent["csrf_token"], sso.digest(psid), ext["bindings"])
    response = nmis_app.app.test_client().post(
        "/internal/authz/check", json={"assertion": assertion, "tender_id": TENDER_ID, "action": action},
        headers={"Authorization": "Noor-Platform synthetic-platform-key"})
    assert response.status_code == 200
    validate(response.json, "authz-decision")
    conn.close()


@pytest.mark.parametrize("windows", [True, False])
def test_platform_status_producer_passes_validator(windows):
    validate(status_documents(load_platforms(), windows=windows), "platform-status")


def test_identity_profile_file_passes_validator():
    validate(json.loads((REPO / "config/identity/noor/profile.json").read_text(encoding="utf-8")),
             "identity-profile")


def test_labels_file_passes_validator():
    validate(json.loads((REPO / "packages/noor_identity/noor_identity/labels.ar.json").read_text(encoding="utf-8")),
             "labels")


@pytest.mark.parametrize("manifest", sorted((REPO / "platforms/_snapshots").glob("*.json")),
                         ids=lambda p: p.name)
def test_received_snapshot_manifests_pass_validator(manifest):
    validate(json.loads(manifest.read_text(encoding="utf-8")), "snapshot-manifest")
