"""002 T042: the suite launcher refuses early and names why (US4-2, US5-2, principle III)."""

import json
import shutil
from pathlib import Path

import pytest
from noor_runtime.launcher import (
    HOME_VARS,
    LaunchRefused,
    check_provider_configs,
    main,
    missing_variables,
    plan,
    preflight,
    received,
)

REPO = Path(__file__).resolve().parents[3]


def _env(tmp_path, **extra):
    identity = tmp_path / "identity"
    shutil.copytree(REPO / "config" / "identity" / "noor", identity)
    env = {name: "x" for name in HOME_VARS}
    env.update({"NOOR_IDENTITY_DIR": str(identity), "NOOR_HOME_PUBLIC_KEY_FILE": "x",
                "NOOR_PLATFORM_KEY_NMIS_FULL": "x", "DASHBOARD_PASSWORD": "x", "ADMIN_PASSWORD": "x"})
    env.update(extra)
    return env


def test_repository_has_nmis_full_received_only():
    assert [spec.platform_id for spec in received(REPO)] == ["nmis_full"]


def test_every_missing_variable_is_named(tmp_path):
    specs = received(REPO)
    env = _env(tmp_path)
    del env["NOOR_SECRET_KEY"], env["ADMIN_PASSWORD"]
    assert missing_variables(env, specs) == ["NOOR_SECRET_KEY", "ADMIN_PASSWORD"]
    with pytest.raises(LaunchRefused, match="NOOR_SECRET_KEY, ADMIN_PASSWORD"):
        preflight(env, REPO)


def test_platform_variables_are_needed_only_once_received(tmp_path):
    repo = tmp_path / "repo"
    (repo / "platforms" / "_snapshots").mkdir(parents=True)
    assert missing_variables({name: "x" for name in HOME_VARS}, received(repo)) == []
    (repo / "platforms" / "_snapshots" / "radar.json").write_text("{}", encoding="utf-8")
    assert missing_variables({name: "x" for name in HOME_VARS}, received(repo)) == [
        "NOOR_HOME_PUBLIC_KEY_FILE", "NOOR_PLATFORM_KEY_RADAR", "NOOR_RADAR_DB"]


def test_missing_or_broken_identity_refuses(tmp_path):
    env = _env(tmp_path)
    (Path(env["NOOR_IDENTITY_DIR"]) / "profile.json").write_text("{", encoding="utf-8")
    with pytest.raises(LaunchRefused, match="identity profile"):
        preflight(env, REPO)


def _provider(tmp_path, **fields):
    folder = tmp_path / "providers"
    folder.mkdir(exist_ok=True)
    doc = {"schema": "noor.provider-config/v1", "platform_id": "jouready", "mode": "local",
           "endpoint": "http://127.0.0.1:11434", "model": "synthetic-model"}
    doc.update(fields)
    (folder / "jouready.json").write_text(json.dumps(doc), encoding="utf-8")
    return {"NOOR_PROVIDER_CONFIG_DIR": str(folder)}


def test_local_provider_is_accepted(tmp_path):
    assert check_provider_configs(_provider(tmp_path)) == ["jouready"]


@pytest.mark.parametrize("fields, reason", [
    ({"mode": "cloud", "endpoint": "https://api.example.invalid"}, "cloud provider mode refused"),
    ({"endpoint": "http://10.0.0.5:11434"}, "loopback"),
    ({"schema": "other/v1"}, "not noor.provider-config/v1"),
])
def test_cloud_or_remote_provider_refuses(tmp_path, fields, reason):
    with pytest.raises(LaunchRefused, match=reason):
        check_provider_configs(_provider(tmp_path, **fields))


def test_plan_starts_home_first_on_loopback_ports(tmp_path):
    repo = tmp_path / "repo"
    (repo / "platforms" / "_snapshots").mkdir(parents=True)
    for name in ("nmis_full.json", "atpas.json", "jouready.json"):
        (repo / "platforms" / "_snapshots" / name).write_text("{}", encoding="utf-8")
    steps = plan(received(repo), python="py")
    assert [(s["platform_id"], s["port"]) for s in steps] == [
        ("home", 5310), ("nmis_full", 5311), ("atpas", None), ("jouready", 5314)]
    assert steps[0]["argv"] == ["py", "-m", "noor_registry.app"]
    assert steps[2]["argv"] is None and steps[3]["argv"] is None


def test_check_mode_prints_refusal_and_exits_2(tmp_path, monkeypatch, capsys):
    for name in HOME_VARS:
        monkeypatch.delenv(name, raising=False)
    assert main(["--repo", str(REPO), "--check"]) == 2
    assert "Missing environment variables: NOOR_DATA_DIR" in capsys.readouterr().err
