"""Booklet first look from the tender page (003 stage 2): local, no model, no verdicts.

The brief is stored by hash in the artifact store; the latest result per tender is kept in
``NOOR_DATA_DIR/analyses/<tender_id>.json`` (no schema change). Suggested activity codes
pre-fill the ATPAS build form; the team decides.
"""

from __future__ import annotations

import json
from pathlib import Path

from flask import Blueprint, current_app, flash, redirect, request, url_for

from .authz import AuthzError, authorize
from .registry import RegistryError
from .runners import ToolError
from .security import login_required, state_change
from .thread_tools import env_dir, run_platform_cli, store, work_dir
from .views_common import check_tender_id, conflict, db, message, refused, user
from .views_review import resolve_rfp

bp = Blueprint("analysis", __name__)


def latest(config, tender_id: str) -> dict | None:
    path = Path(config.data_dir) / "analyses" / f"{tender_id}.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


@bp.post("/tenders/<tender_id>/analyze")
@state_change
@login_required
def analyze(tender_id):
    check_tender_id(tender_id)
    config = current_app.config["NOOR_CONFIG"]
    conn = db()
    try:
        authorize(conn, user(), tender_id, "run_review")
        rfp = resolve_rfp(Path(config.exchange_dir).resolve(), request.form.get("rfp_name", ""))
        library = env_dir("NOOR_ATPAS_CONTENT_DIR") / "activities.json"
        work = work_dir(config)
        run_platform_cli("quick-analysis", "qa_cli.brief", [
            "--rfp", str(rfp), "--library", str(library), "--out-dir", str(work / "out"),
            "--tender-id", tender_id], cwd=work)
        record = json.loads((work / "out" / "analysis.json").read_text(encoding="utf-8"))
        result = json.loads((work / "out" / "findings.json").read_text(encoding="utf-8"))
        from noor_contracts.validate import validate
        validate(record, "qa-analysis")
        digest = store(config).put_file(work / "out" / "brief.docx")
        if digest != record["report_docx_sha256"]:
            raise RegistryError("hash_mismatch")
        folder = Path(config.data_dir) / "analyses"
        folder.mkdir(exist_ok=True)
        (folder / f"{tender_id}.json").write_text(
            json.dumps({"record": record, "result": result, "rfp_name": rfp.name}, ensure_ascii=False),
            encoding="utf-8")
    except AuthzError as exc:
        return refused(exc)
    except RegistryError as exc:
        return conflict(exc)
    except ToolError:
        return message("تعذّر تحليل الكراسة؛ لم يُسجَّل شيء.", 502)
    flash("اكتملت النظرة الأولى على الكراسة (مؤشرات عامة بلا أحكام).")
    return redirect(url_for("tenders.tender_page", tender_id=tender_id))


@bp.post("/tenders/<tender_id>/rfp")
@state_change
@login_required
def upload_rfp(tender_id):
    """Put a booklet (.docx) for this tender into the exchange folder, under a safe fixed name."""
    from .views_review import MAX_RFP_BYTES
    check_tender_id(tender_id)
    config = current_app.config["NOOR_CONFIG"]
    try:
        authorize(db(), user(), tender_id, "run_review")
    except AuthzError as exc:
        return refused(exc)
    upload = request.files.get("rfp")
    name = (upload.filename or "").lower() if upload is not None else ""
    if not (name.endswith(".docx") or name.endswith(".pdf")):
        return message("اختار ملف الكراسة أو معايير التقييم بصيغة Word (.docx) أو PDF.", 400)
    data = upload.stream.read(MAX_RFP_BYTES + 1)
    if len(data) > MAX_RFP_BYTES:
        return message("الملف أكبر من 20 ميجا.", 400)
    is_pdf = name.endswith(".pdf")
    if not data.startswith(b"%PDF" if is_pdf else b"PK\x03\x04"):
        return message("الملف ده مش سليم بالصيغة المكتوبة في اسمه.", 400)
    exchange = Path(config.exchange_dir).resolve()
    target = exchange / (f"{tender_id}-criteria.pdf" if is_pdf else f"{tender_id}-rfp.docx")
    tmp = exchange / f".{tender_id}-rfp.uploading"
    tmp.write_bytes(data)
    tmp.replace(target)
    flash(f"اترفعت الكراسة باسم {target.name}. دلوقتي تقدر تحللها أو تراجع العرض عليها.")
    return redirect(url_for("tenders.tender_page", tender_id=tender_id) + "#analysis")
