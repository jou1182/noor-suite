"""002 T051 / 001 W1: synthetic radar DB → tender-candidate, read-only, synthetic only."""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "platforms" / "radar"))
from noor_contracts.validate import validate  # noqa: E402
from radar_bridge.export import BridgeError, candidate, main  # noqa: E402
from radar_bridge.synthetic import create  # noqa: E402


def test_export_writes_valid_candidate(tmp_path):
    db = create(tmp_path / "radar.sqlite")
    assert main(["--db", str(db), "--reference", "SYN-NOOR-0002", "--exchange-dir", str(tmp_path)]) == 0
    doc = json.loads((tmp_path / "radar-SYN-NOOR-0002.json").read_text(encoding="utf-8"))
    validate(doc, "tender-candidate")
    assert doc["source_ref"] == "SYN-NOOR-0002" and doc["etimad_ref"] == "SYN-0002"


def test_unmarked_database_is_refused(tmp_path):
    db = tmp_path / "real.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE tenders (reference TEXT)")
    conn.close()
    with pytest.raises(BridgeError, match="not marked synthetic"):
        candidate(db, "X")


def test_bridge_never_writes_the_database(tmp_path):
    db = create(tmp_path / "radar.sqlite")
    before = db.read_bytes()
    candidate(db, "SYN-NOOR-0001")
    assert db.read_bytes() == before


@pytest.mark.parametrize("ref", ["../x", "a b", "", "x" * 65])
def test_bad_reference_is_refused(tmp_path, ref):
    db = create(tmp_path / "radar.sqlite")
    with pytest.raises(BridgeError):
        candidate(db, ref)


def test_existing_database_is_never_overwritten(tmp_path):
    db = create(tmp_path / "radar.sqlite")
    with pytest.raises(FileExistsError):
        create(db)
