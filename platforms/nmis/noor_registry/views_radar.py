"""Stage 1 in the home: list radar tenders (read-only copy) and send one to NMIS as a candidate."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from flask import Blueprint, current_app, flash, redirect, render_template, url_for

from .authz import AuthzError, authorize_creation
from .runners import ToolError
from .security import login_required, state_change
from .thread_tools import run_platform_cli, work_dir
from .views_common import db, message, refused, user

bp = Blueprint("radar", __name__)


def _radar_db() -> Path | None:
    value = os.environ.get("NOOR_RADAR_DB")
    if not value or not Path(value).is_absolute() or not Path(value).is_file():
        return None
    return Path(value)


@bp.get("/radar")
@login_required
def radar_list():
    path = _radar_db()
    rows = []
    if path is not None:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute("SELECT reference, title, agency, deadline FROM tenders WHERE active = 1"
                                " ORDER BY deadline LIMIT 200").fetchall()
        except sqlite3.Error:
            rows = []
        finally:
            conn.close()
    from .views_tenders import PROJECT_TYPE_AR
    return render_template("tenders/radar.html", rows=_triage(rows), configured=path is not None,
                           type_labels=PROJECT_TYPE_AR)


def _triage(rows):
    """Radar rows with what helps decide before importing: days left, already in the registry, and what
    the platform remembers about the issuing entity (tenders and wins with it)."""
    from datetime import date

    from . import knowledge
    from .views_common import db
    known = {r["source_ref"]: r["tender_id"] for r in db().execute(
        "SELECT source_ref, tender_id FROM tenders WHERE source_name = 'radar'")}
    with knowledge.open_kb(current_app.config["NOOR_CONFIG"].data_dir) as kb:
        memory = {c["entity"]: c for c in knowledge.client_profiles(db(), kb)}
    out = []
    today = date.today()
    for r in rows:
        row = dict(r)
        try:
            row["days_left"] = (date.fromisoformat(str(r["deadline"])[:10]) - today).days
        except (TypeError, ValueError):
            row["days_left"] = None
        row["tender_id"] = known.get(r["reference"])
        row["memory"] = memory.get(r["agency"])
        row["type"] = knowledge.type_from_title(r["title"])
        out.append(row)
    # The same transparent go/no-go the tender page shows, run on the radar row before importing it.
    with knowledge.open_kb(current_app.config["NOOR_CONFIG"].data_dir) as kb:
        for row in out:
            if row["days_left"] is not None and row["days_left"] < 0:
                row["fit"] = None
                continue
            row["fit"] = knowledge.go_no_go(db(), kb, {"closing_at": row["deadline"], "project_type": row["type"],
                                                       "tender_id": ""})
    return out


@bp.post("/radar/<reference>/send")
@state_change
@login_required
def radar_send(reference):
    path = _radar_db()
    if path is None:
        return message("قاعدة الرادار غير مضبوطة على هذا الجهاز (NOOR_RADAR_DB).", 409)
    try:
        authorize_creation(db(), user())
    except AuthzError as exc:
        return refused(exc)
    config = current_app.config["NOOR_CONFIG"]
    try:
        run_platform_cli("radar", "radar_bridge.export", [
            "--db", str(path), "--reference", reference,
            "--exchange-dir", str(Path(config.exchange_dir).resolve())], cwd=work_dir(config))
    except ToolError:
        return message("تعذّر تصدير المنافسة من الرادار.", 409)
    # One click: the exported file goes straight through the same checked import path.
    from noor_contracts.validate import ContractError, validate_bytes

    from .registry import RegistryError, upsert_candidate
    from .views_import import ExchangeNameError, read_exchange_file, resolve_exchange_name
    exchange = Path(config.exchange_dir).resolve()
    try:
        exported = resolve_exchange_name(exchange, f"radar-{reference}.json")
        document = validate_bytes(read_exchange_file(exported), "tender-candidate")
        conn = db()
        with conn:
            result = upsert_candidate(conn, user=user(), candidate=document)
    except (ExchangeNameError, OSError, ContractError, RegistryError, AuthzError):
        flash(f"صُدِّرت المنافسة {reference} من الرادار؛ كمّل استيرادها من هنا.")
        return redirect(url_for("imports.import_form"))
    flash(f"المنافسة {result.tender_id} دخلت السجل «مرشَّحة». الخطوة الجاية: حلّل الكراسة.")
    return redirect(url_for("tenders.tender_page", tender_id=result.tender_id))
