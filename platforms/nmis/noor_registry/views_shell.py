"""Arabic home shell and honest placeholders for unimported platforms."""

from __future__ import annotations

from flask import Blueprint, abort, current_app, g, redirect, render_template, send_file

from .security import login_required

bp = Blueprint("shell", __name__)


def _platforms() -> list[dict]:
    from .platforms_registry import ORDER, status_documents

    extension = current_app.extensions["noor_registry"]
    entries = extension["platforms"]
    labels = extension["labels"]
    states = status_documents(entries)["platforms"]
    disclosures = extension["disclosures"]
    return [{"id": platform_id, "name": labels[f"platform.{platform_id}"],
             "status": states[platform_id],
             "state_label": labels[f"platform_state.{states[platform_id]['run_state']}"],
             "fr010_text": (f"{states[platform_id]['fr010']['passed']}/{states[platform_id]['fr010']['total']}"
                             if states[platform_id]["fr010"] else disclosures["fr010_unmeasured"]),
             "provider_label": labels[f"provider_mode.{states[platform_id]['provider_mode']}"]}
            for platform_id in ORDER]


def home():
    from . import pipeline
    from .app import get_db
    conn = get_db()
    rows = conn.execute("SELECT * FROM tenders ORDER BY created_at DESC LIMIT 8").fetchall()
    from .db import utc_now
    from .views_common import user
    me = user()
    mine = conn.execute(
        "SELECT t.task_id, t.title, t.due_at, t.tender_id, d.title AS tender_title FROM tasks t"
        " JOIN tenders d ON d.tender_id = t.tender_id WHERE t.owner_user_id = ? AND t.status = 'open'"
        " ORDER BY t.due_at IS NULL, t.due_at LIMIT 10", (me.user_id if me else "",)).fetchall()
    return render_template("shell/home.html", platforms=_platforms(), active_id=None, my_tasks=mine,
                           now=utc_now(), upcoming=_upcoming(conn),
                           stages=pipeline.STAGES, future=pipeline.FUTURE,
                           counts=pipeline.stage_counts(conn), count_label=pipeline.COUNT_LABEL,
                           tenders=pipeline.decorate(conn, rows))


def _upcoming(conn, days: int = 14) -> list[dict]:
    """Closing dates and booklet inquiry deadlines in the next ``days`` days, and company documents that
    expire within 30 days, nearest first."""
    from datetime import date, timedelta

    from .views_knowledge import saved_registers
    today = date.today()
    horizon = (today + timedelta(days=days)).isoformat()
    out = []
    for t in conn.execute("SELECT tender_id, title, closing_at FROM tenders WHERE status != 'rejected'"):
        closing = (t["closing_at"] or "")[:10]
        if today.isoformat() <= closing <= horizon:
            out.append({"date": closing, "what": "إغلاق المنافسة", "tender_id": t["tender_id"], "title": t["title"]})
        inquiry = (saved_registers(t["tender_id"]) or {}).get("inquiry_deadline") or ""
        if today.isoformat() <= inquiry <= horizon:
            out.append({"date": inquiry, "what": "آخر موعد للاستفسارات", "tender_id": t["tender_id"],
                        "title": t["title"]})
    # Company documents that expire within a month: renewing a certificate takes longer than two weeks.
    from flask import current_app

    from . import knowledge
    doc_horizon = (today + timedelta(days=30)).isoformat()
    with knowledge.open_kb(current_app.config["NOOR_CONFIG"].data_dir) as kb:
        for e in kb.execute("SELECT title, valid_until FROM evidence WHERE valid_until IS NOT NULL"
                            " AND valid_until >= ? AND valid_until <= ?", (today.isoformat(), doc_horizon)):
            out.append({"date": e["valid_until"][:10], "what": "ينتهي مستند الشركة", "tender_id": None,
                        "title": e["title"]})
    for item in out:
        item["days"] = (date.fromisoformat(item["date"]) - today).days
    return sorted(out, key=lambda x: x["date"])[:10]


@bp.get("/platform/<platform_id>")
@login_required
def platform(platform_id: str):
    from . import pipeline
    from .app import get_db
    from .platforms_registry import BROWSER_ORIGINS, ORDER
    platforms = _platforms()
    selected = next((item for item in platforms if item["id"] == platform_id), None)
    if selected is None:
        abort(404)
    stage = pipeline.STAGES[ORDER.index(platform_id)]
    conn = get_db()
    rows = conn.execute("SELECT * FROM tenders ORDER BY created_at DESC LIMIT 100").fetchall()
    tenders = pipeline.decorate(conn, rows)
    extra = {}
    if stage.id == "radar":
        extra["radar_rows"], extra["radar_configured"] = _radar_rows()
    elif stage.id == "atpas":
        extra["library"] = _activity_library()
    elif stage.id == "jouready":
        extra["reports"] = conn.execute(
            "SELECT r.report_id, r.tender_id, r.proposal_version, r.approval_state, t.title,"
            " (SELECT COUNT(*) FROM gap_proposals g WHERE g.report_id = r.report_id) AS gaps,"
            " (SELECT COUNT(*) FROM gap_proposals g WHERE g.report_id = r.report_id AND g.state = 'pending') AS pending"
            " FROM review_reports r JOIN tenders t ON t.tender_id = r.tender_id"
            " ORDER BY r.rowid DESC LIMIT 50").fetchall()
    import json as _json
    from pathlib import Path as _Path

    from . import ai_provider
    crew = _json.loads(_Path(__file__).with_name("agents.ar.json").read_text(encoding="utf-8"))["stages"]
    extra["crew"] = crew.get(stage.id, [])
    extra["ai"] = ai_provider.public_view(ai_provider.load(current_app.config["NOOR_CONFIG"].data_dir))
    frame_src = entry_url(platform_id)
    return render_template("shell/platform.html", platforms=platforms, selected=selected,
                           active_id=platform_id, stage=stage, stages=pipeline.STAGES,
                           tenders=tenders, state_word=pipeline.STATE_WORD,
                           frame_src=frame_src,
                           frame_origin=BROWSER_ORIGINS.get(platform_id) if frame_src else None,
                           **extra)


def _radar_rows():
    import sqlite3

    from .views_radar import _radar_db
    path = _radar_db()
    if path is None:
        return [], False
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT reference, title, agency, deadline FROM tenders WHERE active = 1"
                            " ORDER BY deadline LIMIT 50").fetchall(), True
    except sqlite3.Error:
        return [], True
    finally:
        conn.close()


def _activity_library() -> list[dict]:
    import json
    import os
    from pathlib import Path
    folder = os.environ.get("NOOR_ATPAS_CONTENT_DIR")
    path = Path(folder) / "activities.json" if folder else None
    if path is None or not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [{"code": code, "title": item.get("title", ""), "licensed": bool(item.get("licensed")),
             "paragraphs": len(item.get("paragraphs", []))} for code, item in sorted(data.items())]


def entry_url(platform_id: str) -> str | None:
    """Issue a short code only for a platform cleared and running now."""
    from . import sso
    from .app import get_db
    from .platforms_registry import BROWSER_ORIGINS
    if platform_id not in BROWSER_ORIGINS:
        return None
    item = current_app.extensions['noor_registry']['platforms'][platform_id]
    if item['demo_gate'] != 'passed' or item['run_state'] != 'running':
        return None
    code = sso.entry_code(get_db(), g.system_session['sid_hash'], platform_id)
    return BROWSER_ORIGINS[platform_id] + '/__noor/enter?c=' + code


@bp.get('/platform/<platform_id>/enter')
@login_required
def enter_platform(platform_id: str):
    url = entry_url(platform_id)
    if url is None:
        abort(403)
    return redirect(url, code=302)


@bp.get("/identity/<path:name>")
def identity_asset(name: str):
    """Serve only the compiled CSS, referenced fonts, and valid profile logo."""
    extension = current_app.extensions["noor_registry"]
    tokens = extension["identity"]
    allowed = {"build/noor-tokens.css", *tokens["font_files"]}
    if tokens["logo_ok"]:
        allowed.add(tokens["logo"])
    if name not in allowed:
        abort(404)
    root = extension["config"].identity_dir.resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        abort(404)
    if name == "build/noor-tokens.css":
        mime = "text/css"
    elif name == tokens.get("logo") and tokens["logo_ok"]:
        mime = tokens["logo_mimetype"]
    else:
        mime = "font/ttf"
    return send_file(path, mimetype=mime)
