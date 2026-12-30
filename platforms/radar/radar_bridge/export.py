"""Export one radar tender as ``noor.tender-candidate/v1`` into the exchange folder.

Usage::

    python -m radar_bridge.export --db radar-copy.sqlite --reference SYN-NOOR-0001 --exchange-dir DIR
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from .synthetic import MARKER_TABLE

_REF = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
_ETIMAD = re.compile(r"^[0-9A-Za-z-]{1,40}$")


class BridgeError(Exception):
    pass


def candidate(db: Path, reference: str) -> dict:
    if not _REF.match(reference):
        raise BridgeError("bad reference")
    conn = sqlite3.connect(f"file:{Path(db).resolve().as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        marked = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                              (MARKER_TABLE,)).fetchone()
        if not marked:
            raise BridgeError("database is not marked synthetic; real tenders need the personal edition")
        row = conn.execute("SELECT * FROM tenders WHERE reference = ?", (reference,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise BridgeError("reference not found")
    number = row["tender_number"] if _ETIMAD.match(row["tender_number"] or "") else None
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return {"schema": "noor.tender-candidate/v1", "source_name": "radar", "source_ref": reference,
            "title": row["title"][:300], "issuing_entity": row["agency"][:200],
            "closing_at": row["deadline"] or None, "etimad_ref": number,
            "source_updated_at": row["last_seen_at"], "exported_at": now, "synthetic": True}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="radar_bridge.export")
    parser.add_argument("--db", required=True)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--exchange-dir", required=True)
    args = parser.parse_args(argv)
    try:
        from noor_contracts.validate import validate
        doc = candidate(Path(args.db), args.reference)
        validate(doc, "tender-candidate")
        target = Path(args.exchange_dir) / f"radar-{args.reference}.json"
        target.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    except BridgeError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 3
    except Exception as exc:  # noqa: BLE001
        print(f"export failed: {type(exc).__name__}", file=sys.stderr)
        return 2
    print(target.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
