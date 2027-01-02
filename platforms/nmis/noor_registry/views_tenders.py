"""Tender list and tender page (T044, FR-005, RAD-07). Read only."""

from __future__ import annotations

import json
from pathlib import Path

from flask import Blueprint, render_template

from .authz import AuthzError, authorize
from .db import utc_now
from .registry import ACCEPT_REQUIRED_FIELDS
from .security import login_required
from .thread_tools import PROJECT_TYPES  # noqa: E402
from .views_approval import GAP_STATE_AR  # noqa: E402
from .views_common import (
    DECISION_LABELS,
    FIELD_LABELS,
    STATUS_LABELS,
    check_tender_id,
    data_age,
    db,
    refused,
    user,
)

bp = Blueprint("tenders", __name__)


def _missing(row) -> list[str]:
    try:
        fields = json.loads(row["missing_fields"] or "[]")
    except ValueError:
        # A stored value we cannot read must not hide a missing field.
        return list(ACCEPT_REQUIRED_FIELDS)
    return [f for f in fields if isinstance(f, str)]


def _source(row) -> dict:
    """Where the record comes from and how old its data is (never shown as live)."""
    if row["source_name"]:
        return {"label": f"{row['source_name']} (مرجع {row['source_ref']})",
                "updated_at": row["source_updated_at"],
                "age": data_age(row["source_updated_at"])}
    return {"label": "إدخال يدوي في NMIS", "updated_at": row["created_at"],
            "age": data_age(row["created_at"])}


def _allowed(conn, tender_id: str, action: str) -> bool:
    try:
        authorize(conn, user(), tender_id, action)
    except AuthzError:
        return False
    return True


@bp.get("/tenders")
@login_required
def list_tenders():
    rows = db().execute("SELECT * FROM tenders ORDER BY created_at DESC, tender_id DESC").fetchall()
    from . import pipeline
    conn = db()
    tenders = [{"row": row, "status": STATUS_LABELS.get(row["status"], row["status"]),
                "missing": [FIELD_LABELS.get(f, f) for f in _missing(row)],
                "source": _source(row), **pipeline.decorate(conn, [row])[0]} for row in rows]
    return render_template("tenders/list.html", tenders=tenders, stages=pipeline.STAGES)


def _latest_analysis(tender_id):
    from flask import current_app

    from .views_analysis import latest
    return latest(current_app.config["NOOR_CONFIG"], tender_id)


@bp.get("/tenders/<tender_id>")
@login_required
def tender_page(tender_id):
    check_tender_id(tender_id)
    conn = db()
    try:
        authorize(conn, user(), tender_id, "view")
    except AuthzError as exc:
        return refused(exc)
    row = conn.execute("SELECT * FROM tenders WHERE tender_id = ?", (tender_id,)).fetchone()
    missing = _missing(row)
    candidate = row["status"] == "candidate"
    context = {
        "tender": row,
        "status": STATUS_LABELS.get(row["status"], row["status"]),
        "missing": [(f, FIELD_LABELS.get(f, f)) for f in missing],
        "source": _source(row),
        "can_decide": candidate and _allowed(conn, tender_id, "accept_tender"),
        "can_complete": bool(missing) and _allowed(conn, tender_id, "field_completion"),
        "tasks": conn.execute(
            "SELECT t.*, u.display_name AS owner_name FROM tasks t"
            " LEFT JOIN users u ON u.user_id = t.owner_user_id"
            " WHERE t.tender_id = ? ORDER BY t.due_at, t.task_id", (tender_id,)).fetchall(),
        "versions": conn.execute(
            "SELECT * FROM proposal_versions WHERE tender_id = ? ORDER BY version",
            (tender_id,)).fetchall(),
        "reports": conn.execute(
            "SELECT * FROM review_reports WHERE tender_id = ? ORDER BY report_id",
            (tender_id,)).fetchall(),
        "gaps": conn.execute(
            "SELECT * FROM gap_proposals WHERE tender_id = ? ORDER BY finding_key",
            (tender_id,)).fetchall(),
        "decisions": conn.execute(
            "SELECT a.*, u.display_name AS actor_name FROM approvals a"
            " JOIN users u ON u.user_id = a.actor_user_id"
            " WHERE a.tender_id = ? ORDER BY a.decided_at, a.approval_id",
            (tender_id,)).fetchall(),
        "changes": conn.execute(
            "SELECT * FROM change_log WHERE tender_id = ? ORDER BY id", (tender_id,)).fetchall(),
        "decision_labels": DECISION_LABELS,
        "gap_state_ar": GAP_STATE_AR,
        "can_build": row["status"] == "accepted" and _allowed(conn, tender_id, "request_build"),
        "can_review": row["status"] == "accepted" and _allowed(conn, tender_id, "run_review"),
        "project_types": PROJECT_TYPES,
        "analysis": _latest_analysis(tender_id),
        "activity_codes_text": ",".join(json.loads(row["activity_codes"] or "[]"))
        or ",".join(s["code"] for s in ((_latest_analysis(tender_id) or {}).get("result", {})
                                         .get("suggested_activities", []))),
    }
    from . import pipeline
    progress = pipeline.tender_progress(conn, row)
    context.update({
        "progress": progress, "stages": pipeline.STAGES, "state_word": pipeline.STATE_WORD,
        "next_step": pipeline.summary(progress), "deadline": pipeline.deadline(row["closing_at"]),
        "rfp_files": _rfp_files(), "project_type_labels": PROJECT_TYPE_AR,
    })
    context.update(_intelligence(row, context.get("analysis")))
    from .views_approval import task_rights
    context["task_rights"] = task_rights(conn, tender_id)
    context["review_progress"] = _review_progress(conn, tender_id)
    context["team"] = conn.execute(
        "SELECT DISTINCT u.user_id, u.display_name FROM memberships m JOIN users u ON u.user_id = m.user_id"
        " WHERE m.tender_id = ? AND m.role != 'viewer' ORDER BY u.display_name", (tender_id,)).fetchall()
    now = utc_now()
    context["task_count"] = {"done": sum(t["status"] == "done" for t in context["tasks"]),
                             "late": sum(t["status"] == "open" and (t["due_at"] or "9") < now
                                         for t in context["tasks"])}
    context["now"] = now
    context["claims"] = (context.get("matrix") or {}).get("claims") or []
    context["readiness"] = _readiness(conn, tender_id, context)
    if not context["activity_codes_text"] and context.get("plan_codes"):
        # Nothing chosen and the booklet suggested nothing: start from the codes registry for the project type.
        context["activity_codes_text"] = ",".join(context["plan_codes"])
        context["codes_from_registry"] = True
    return render_template("tenders/page.html", **context)


def _matrix(tender_id):
    from flask import current_app

    from . import booklet, knowledge
    from .views_knowledge import booklet_files, saved_registers
    regs = saved_registers(tender_id)
    out = {"files": booklet_files(), "regs": regs, "status_ar": booklet.STATUS}
    if regs:
        with knowledge.open_kb(current_app.config["NOOR_CONFIG"].data_dir) as kb:
            marks = {r["item_id"]: dict(r) for r in kb.execute(
                "SELECT * FROM marks WHERE tender_id = ?", (tender_id,))}
        out["sheet"] = booklet.score_sheet(regs["criteria"], regs["gates"], marks)
        with knowledge.open_kb(current_app.config["NOOR_CONFIG"].data_dir) as kb:
            out["past"] = knowledge.past_scores(kb, current_app.config["NOOR_CONFIG"].data_dir, tender_id,
                                                regs["criteria"])
        out["marks"] = marks
        out["outline"] = knowledge.proposal_outline(regs["criteria"])
        with knowledge.open_kb(current_app.config["NOOR_CONFIG"].data_dir) as kb:
            cvs = [dict(r) for r in kb.execute("SELECT * FROM evidence WHERE kind = 'cv'")]
        out["staffing"] = knowledge.staffing_match(regs, cvs)
        out["coverage"] = knowledge.criteria_coverage(regs["criteria"], _proposal_text(tender_id))
    # Certificates the proposal claims, with or without booklet registers.
    with knowledge.open_kb(current_app.config["NOOR_CONFIG"].data_dir) as kb:
        evidence = [dict(r) for r in kb.execute("SELECT title, valid_until FROM evidence")]
    closing = db().execute("SELECT closing_at FROM tenders WHERE tender_id = ?", (tender_id,)).fetchone()
    out["claims"] = knowledge.certificate_claims(_proposal_text(tender_id), evidence,
                                                 closing["closing_at"] if closing else None)
    return out


def _readiness(conn, tender_id: str, context: dict) -> list[dict]:
    """Before submission: each check, whether it passes, and what is left. Reads only what the page has."""
    from .views_build import TEAM_NOTE
    versions = list(context.get("versions") or [])
    latest = max((v["version"] for v in versions), default=None)
    review = conn.execute("SELECT report_id FROM review_reports WHERE tender_id = ? AND proposal_version = ?"
                          " ORDER BY rowid DESC LIMIT 1", (tender_id, latest)).fetchone() if latest else None
    gaps = conn.execute("SELECT COUNT(*) FROM findings WHERE report_id = ? AND result != 'match'",
                        (review["report_id"],)).fetchone()[0] if review else None
    notes = (_proposal_text(tender_id) or "").count(TEAM_NOTE) if latest else 0
    open_tasks = sum(t["status"] == "open" for t in context.get("tasks") or [])
    assets = context.get("assets") or {}
    held = len(assets.get("missing") or []) + len(assets.get("expiring") or [])
    claims = context.get("claims") or []
    unbacked = [c["name"] for c in claims if c["status"] != "backed"]
    return [
        {"ok": latest is not None, "label": "فيه إصدار من العرض الفني",
         "left": "ابنِ العرض بـ ATPAS أو ارفع عرض الفريق."},
        {"ok": review is not None, "label": f"آخر إصدار ({latest or '—'}) اتراجع بـ JoUReady",
         "left": "شغّل المراجعة على آخر إصدار."},
        {"ok": gaps == 0, "label": "مفيش ثغرات مفتوحة في آخر مراجعة",
         "left": f"{gaps} ثغرة مفتوحة." if gaps else "لسه مفيش مراجعة على آخر إصدار."},
        {"ok": latest is not None and notes == 0, "label": "مفيش ملاحظات للفريق في آخر إصدار",
         "left": f"{notes} ملاحظة: الأقسام دي محتاجة تتكتب، أو نزّل «نسخة للتقديم»." if notes else
         "لسه مفيش إصدار."},
        {"ok": open_tasks == 0, "label": "مهام الفريق كلها اتقفلت", "left": f"{open_tasks} مهمة مفتوحة."},
        {"ok": held == 0, "label": "مستندات الشركة كاملة وسارية لحد الإغلاق",
         "left": f"{held} مستند ناقص أو بينتهي قبل الإغلاق."},
        {"ok": not unbacked, "label": "كل شهادة مذكورة في العرض ليها مستند ساري في الخزنة",
         "left": "من غير مستند ساري: " + "، ".join(unbacked) + "."},
    ]


def _review_progress(conn, tender_id: str) -> dict:
    """Per review: matches, gaps and unverifiable counts; and between the last two reviews, which gaps
    closed and which are new (finding keys are stable across proposal versions)."""
    rows = conn.execute("SELECT report_id, proposal_version FROM review_reports WHERE tender_id = ?"
                        " ORDER BY proposal_version, rowid", (tender_id,)).fetchall()
    counts, gaps = {}, {}
    for r in rows:
        found = conn.execute("SELECT finding_key, criterion_id, result, message FROM findings WHERE report_id = ?",
                             (r["report_id"],)).fetchall()
        counts[r["report_id"]] = {k: sum(f["result"] == k for f in found) for k in ("match", "mismatch", "unverifiable")}
        gaps[r["report_id"]] = {f["finding_key"]: f"{f['criterion_id']}: {f['message']}" for f in found
                                if f["result"] != "match"}
    out = {"counts": counts, "closed": [], "new": [], "compared": None}
    if len(rows) >= 2:
        prev, last = rows[-2], rows[-1]
        before, now = gaps[prev["report_id"]], gaps[last["report_id"]]
        out["closed"] = [before[k] for k in before if k not in now]
        out["new"] = [now[k] for k in now if k not in before]
        out["compared"] = (prev["proposal_version"], last["proposal_version"])
    return out


def _proposal_text(tender_id: str) -> str | None:
    """The text of the newest proposal version (built or uploaded), or ``None`` when there is none."""
    from flask import current_app

    from .artifacts import StoreError
    from .thread_tools import docx_text, store
    row = db().execute("SELECT sha256 FROM proposal_versions WHERE tender_id = ? ORDER BY version DESC LIMIT 1",
                       (tender_id,)).fetchone()
    if row is None:
        return None
    try:
        return docx_text(store(current_app.config["NOOR_CONFIG"]).read_bytes(row["sha256"]))
    except (StoreError, OSError, ValueError):
        return None


def _consistency(tender_id):
    from .views_knowledge import saved_consistency
    return saved_consistency(tender_id)


def _intelligence(row, analysis):
    """Go/no-go, company assets, activity plan, standards, lessons, questions, AI notes, outcome."""
    import os

    from flask import current_app

    from . import ai_provider, knowledge
    config = current_app.config["NOOR_CONFIG"]
    plan = knowledge.activity_plan(row["project_type"])
    licensed = set()
    folder = os.environ.get("NOOR_ATPAS_CONTENT_DIR")
    if folder:
        try:
            lib = json.loads((Path(folder) / "activities.json").read_text(encoding="utf-8"))
            licensed = {k for k, v in lib.items() if isinstance(v, dict) and v.get("licensed")}
        except (OSError, ValueError):
            licensed = set()
    with knowledge.open_kb(config.data_dir) as kb:
        gng = knowledge.go_no_go(db(), kb, row)
        client = next(iter(knowledge.client_profiles(db(), kb, row["issuing_entity"])), None)
        assets = knowledge.asset_check(kb, row["closing_at"], row["project_type"])
        notes = [dict(r) for r in kb.execute(
            "SELECT * FROM ai_notes WHERE tender_id = ? ORDER BY note_id DESC LIMIT 3", (row["tender_id"],))]
        outcome = kb.execute("SELECT * FROM outcomes WHERE tender_id = ?", (row["tender_id"],)).fetchone()
        spend = kb.execute("SELECT COUNT(*) AS runs, COALESCE(SUM(usd), 0) AS usd,"
                           " COALESCE(SUM(tokens_in + tokens_out), 0) AS tokens FROM ai_runs WHERE tender_id = ?",
                           (row["tender_id"],)).fetchone()
    agents = json.loads(Path(__file__).with_name("agents.ar.json").read_text(encoding="utf-8"))["stages"]
    return {
        "gng": gng, "client": client, "assets": assets, "ai_notes": notes, "outcome": outcome, "ai_spend": dict(spend),
        "plan": plan, "plan_codes": knowledge.plan_categories(plan, licensed),
        "standards": knowledge.standards_for(row["project_type"]), "standards_source": knowledge.STANDARDS_SOURCE,
        "lessons": knowledge.lessons_by_criterion(db()),
        "questions": knowledge.clarification_questions(db(), row["tender_id"], analysis,
                                                       (_matrix(row["tender_id"]) or {}).get("regs")),
        "ai": ai_provider.public_view(ai_provider.load(config.data_dir)),
        "matrix": _matrix(row["tender_id"]),
        "consistency": _consistency(row["tender_id"]),
        "crew": agents, "outcome_labels": {"won": "كسبناها", "lost": "خسرناها", "withdrawn": "انسحبنا",
                                          "cancelled": "اتلغت"},
        "verdict_ar": {"match": "مطابق", "mismatch": "غير مطابق", "unverifiable": "يحتاج تحقق"},
        "review_findings": [dict(r) for r in db().execute(
            "SELECT f.* FROM findings f JOIN review_reports r ON r.report_id = f.report_id"
            " WHERE r.tender_id = ? ORDER BY r.proposal_version DESC, f.criterion_id", (row["tender_id"],))],
    }


PROJECT_TYPE_AR = {"water_network": "شبكة مياه", "sewer_network": "شبكة صرف صحي",
                   "storm_network": "شبكة تصريف أمطار", "roads": "طرق", "buildings": "مباني"}


def _rfp_files() -> list[str]:
    from pathlib import Path

    from flask import current_app

    from .registry import RegistryError
    from .views_review import resolve_rfp
    exchange = Path(current_app.config["NOOR_CONFIG"].exchange_dir).resolve()
    names = []
    for entry in sorted(exchange.glob("*.docx")):
        try:
            resolve_rfp(exchange, entry.name)
        except (RegistryError, OSError):
            continue
        names.append(entry.name)
    return names
