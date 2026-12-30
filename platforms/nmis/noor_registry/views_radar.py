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
    return render_template("tenders/radar.html", rows=rows, configured=path is not None)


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
    flash(f"صُدِّرت المنافسة {reference} من الرادار؛ اخترها من قائمة الاستيراد لتدخل مرشَّحة.")
    return redirect(url_for("imports.import_form"))
