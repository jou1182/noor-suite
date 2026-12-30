"""The five stages as one pipeline: what each does, and where every tender stands in it.

Used by the home dashboard, the stage pages and the tender page. Read-only: it only counts
what the stages already wrote (tenders, analyses, proposal versions, review reports, gaps, tasks).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from flask import current_app


@dataclass(frozen=True)
class Stage:
    id: str
    name: str
    product: str
    does: str
    anchor: str


STAGES = (
    Stage("radar", "الرصد", "الرادار", "يرصد منافسات اعتماد، ويبعت المناسب منها لسجل المنافسات.", "source"),
    Stage("quick_analysis", "تحليل الكراسة", "التحليل السريع",
          "يقرأ الكراسة ويطلع نوع المشروع والأنشطة ومراجع كود البناء.", "analysis"),
    Stage("nmis", "السجل والمهام", "NMIS", "سجل المنافسات، وقرارات القبول، ومهام الفريق.", "decision"),
    Stage("atpas", "العرض الفني", "ATPAS", "يجمّع العرض الفني من مكتبة الأنشطة في ملف Word عربي.", "build"),
    Stage("jouready", "المراجعة قبل التقديم", "JoUReady",
          "يراجع العرض مقابل الكراسة، ويطلع الثغرات بالدليل وتتحول لمهام.", "review"),
)
FUTURE = Stage("financial", "العرض المالي", "قريبًا",
               "امتداد قادم على نفس العقود: التسعير ومراجعة جداول الكميات.", "")
STAGE_BY_ID = {stage.id: stage for stage in STAGES}


def _analysis_ids() -> set[str]:
    folder = Path(current_app.config["NOOR_CONFIG"].data_dir) / "analyses"
    if not folder.is_dir():
        return set()
    return {path.stem for path in folder.glob("NT-*.json")}


def tender_progress(conn: sqlite3.Connection, tender) -> dict:
    """Per-stage state for one tender: 'done', 'current' (next to act on) or 'waiting'."""
    tid = tender["tender_id"]
    analyzed = (Path(current_app.config["NOOR_CONFIG"].data_dir) / "analyses" / f"{tid}.json").is_file()
    built = conn.execute("SELECT COUNT(*) FROM proposal_versions WHERE tender_id = ? AND status = 'built'",
                         (tid,)).fetchone()[0]
    reports = conn.execute("SELECT COUNT(*) FROM review_reports WHERE tender_id = ?", (tid,)).fetchone()[0]
    gaps_open = conn.execute("SELECT COUNT(*) FROM gap_proposals WHERE tender_id = ? AND state IN"
                             " ('pending','finding_approved')", (tid,)).fetchone()[0]
    tasks_open = conn.execute("SELECT COUNT(*) FROM tasks WHERE tender_id = ? AND status = 'open'",
                              (tid,)).fetchone()[0]
    done = {
        "radar": tender["source_name"] == "radar",
        "quick_analysis": analyzed,
        "nmis": tender["status"] == "accepted",
        "atpas": built > 0,
        "jouready": reports > 0 and gaps_open == 0,
    }
    states, current_set = {}, False
    for stage in STAGES:
        if stage.id == "radar" and not done["radar"]:
            states[stage.id] = "skipped"  # entered by hand or imported from another source
            continue
        if done[stage.id]:
            states[stage.id] = "done"
        elif not current_set:
            states[stage.id] = "current"
            current_set = True
        else:
            states[stage.id] = "waiting"
    return {"states": states, "built": built, "reports": reports, "gaps_open": gaps_open,
            "tasks_open": tasks_open, "analyzed": analyzed}


def radar_count() -> int | None:
    from .views_radar import _radar_db
    path = _radar_db()
    if path is None:
        return None
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        return conn.execute("SELECT COUNT(*) FROM tenders WHERE active = 1").fetchone()[0]
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def stage_counts(conn: sqlite3.Connection) -> dict:
    """One headline number per stage for the dashboard."""
    def one(sql, params=()):
        return conn.execute(sql, params).fetchone()[0]
    return {
        "radar": radar_count(),
        "quick_analysis": len(_analysis_ids()),
        "nmis": one("SELECT COUNT(*) FROM tenders"),
        "atpas": one("SELECT COUNT(*) FROM proposal_versions WHERE status = 'built'"),
        "jouready": one("SELECT COUNT(*) FROM review_reports"),
        "tasks_open": one("SELECT COUNT(*) FROM tasks WHERE status = 'open'"),
        "gaps_open": one("SELECT COUNT(*) FROM gap_proposals WHERE state IN ('pending','finding_approved')"),
    }


COUNT_LABEL = {
    "radar": "منافسة مرصودة",
    "quick_analysis": "كراسة اتحللت",
    "nmis": "منافسة في السجل",
    "atpas": "نسخة عرض اتبنت",
    "jouready": "تقرير مراجعة",
}


def tenders_with_progress(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    rows = conn.execute("SELECT * FROM tenders ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [{"row": row, "progress": tender_progress(conn, row)} for row in rows]


def activity_codes(row) -> list:
    try:
        return json.loads(row["activity_codes"] or "[]")
    except ValueError:
        return []


NEXT_STEP = {
    "radar": "الخطوة الجاية: ابعتها من الرادار",
    "quick_analysis": "الخطوة الجاية: حلّل الكراسة",
    "nmis": "الخطوة الجاية: قرار القبول",
    "atpas": "الخطوة الجاية: ابنِ العرض الفني",
    "jouready": "الخطوة الجاية: راجع العرض وقرّر الثغرات",
}
STATE_WORD = {"done": "خلصت", "current": "الخطوة الجاية", "waiting": "مستنية", "skipped": "مدخلة يدويًا"}


def summary(progress: dict) -> str:
    states = progress["states"]
    current = next((sid for sid, state in states.items() if state == "current"), None)
    if current is None:
        return "كل المراحل خلصت" + (f" · {progress['tasks_open']} مهمة مفتوحة" if progress["tasks_open"] else "")
    return NEXT_STEP[current]


def deadline(closing_at: str | None) -> dict | None:
    """'باقي N يوم' / 'انتهى الموعد' from an ISO date; None when there is no date."""
    if not closing_at:
        return None
    from datetime import datetime, timezone
    try:
        when = datetime.fromisoformat(closing_at.replace("Z", "+00:00"))
    except ValueError:
        return {"text": closing_at, "late": False}
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    days = (when - datetime.now(timezone.utc)).days
    if days < 0:
        return {"text": "انتهى الموعد", "late": True}
    if days == 0:
        return {"text": "يقفل النهارده", "late": False}
    return {"text": f"باقي {days} يوم", "late": False}


def decorate(conn: sqlite3.Connection, rows) -> list[dict]:
    items = []
    for row in rows:
        progress = tender_progress(conn, row)
        items.append({"row": row, "progress": progress, "summary": summary(progress),
                      "deadline": deadline(row["closing_at"])})
    return items
