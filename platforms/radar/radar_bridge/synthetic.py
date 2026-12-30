"""Create a synthetic radar database with the radar ``tenders`` columns the bridge reads (002 T051)."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

MARKER_TABLE = "noor_synthetic_marker"
ROWS = (
    ("SYN-NOOR-0001", "تنفيذ شبكة مياه وصرف صحي لحي مصطنع (عينة النور)", "أمانة مدينة مصطنعة",
     "2027-02-15T10:00:00+03:00", "2026-12-28T08:00:00+03:00", "SYN-0001"),
    ("SYN-NOOR-0002", "صيانة طرق داخلية في مخطط مصطنع", "بلدية مصطنعة باء",
     "2027-03-01T10:00:00+03:00", "2026-12-29T08:00:00+03:00", "SYN-0002"),
    ("SYN-NOOR-0003", "إنشاء شبكة تصريف سيول مصطنعة", "هيئة مصطنعة جيم",
     "2027-03-20T10:00:00+03:00", "2026-12-29T09:30:00+03:00", "SYN-0003"),
)


def create(path: Path) -> Path:
    path = Path(path)
    if path.exists():
        raise FileExistsError("refusing to overwrite an existing database")
    conn = sqlite3.connect(str(path))
    with conn:
        conn.execute(
            "CREATE TABLE tenders (reference TEXT PRIMARY KEY, title TEXT NOT NULL, agency TEXT NOT NULL,"
            " fee INTEGER NOT NULL DEFAULT 0, region TEXT NOT NULL DEFAULT '', deadline TEXT NOT NULL,"
            " tender_number TEXT NOT NULL DEFAULT '', etimad_url TEXT NOT NULL DEFAULT '',"
            " first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1)")
        conn.execute("CREATE TABLE noor_synthetic_marker (note TEXT NOT NULL)")
        conn.execute("INSERT INTO noor_synthetic_marker VALUES (?)", ("invented values only — Noor sample",))
        for ref, title, agency, deadline, seen, number in ROWS:
            conn.execute("INSERT INTO tenders (reference, title, agency, deadline, tender_number,"
                         " first_seen_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (ref, title, agency, deadline, number, seen, seen))
    conn.close()
    return path


if __name__ == "__main__":
    print(create(Path(sys.argv[1])))
