"""W3 (001 T067): build the technical proposal from the tender record, from the home."""

from __future__ import annotations

import json
import re

from flask import Blueprint, current_app, flash, redirect, request, url_for

from .authz import AuthzError, authorize, record_approval
from .db import utc_now
from .registry import RegistryError
from .runners import ToolError
from .security import login_required, state_change
from .thread_tools import PROJECT_TYPES, env_dir, run_platform_cli, store, work_dir
from .views_common import check_tender_id, conflict, db, message, refused, user

bp = Blueprint("build", __name__)
_CODE = re.compile(r"^[0-9]{3}(-[0-9]{2,3})?$")


def tender_document(row) -> dict:
    return {"schema": "noor.tender/v1", "tender_id": row["tender_id"], "title": row["title"],
            "issuing_entity": row["issuing_entity"], "closing_at": row["closing_at"],
            "project_type": row["project_type"], "status": "accepted",
            "etimad_ref": row["etimad_ref"], "activity_codes": json.loads(row["activity_codes"] or "[]"),
            "synthetic": True}


def _context(config, tender, codes: list[str], content) -> dict:
    """The evaluator's layout for ATPAS: booklet criteria by section, codes library, compliance matrix."""
    from . import knowledge
    regs_file = config.data_dir / "registers" / f"{tender['tender_id']}.json"
    try:
        regs = json.loads(regs_file.read_text(encoding="utf-8")) if regs_file.is_file() else None
    except (OSError, ValueError):
        regs = None
    library = json.loads(content.read_text(encoding="utf-8"))
    with knowledge.open_kb(config.data_dir) as kb:
        cvs = [dict(r) for r in kb.execute("SELECT * FROM evidence WHERE kind = 'cv'")]
        projects = knowledge.asset_check(kb, tender["closing_at"], tender["project_type"])["projects"]
    return knowledge.proposal_context(regs, tender["project_type"], codes, library,
                                      knowledge.staffing_match(regs, cvs) if regs else [], projects)


@bp.post("/tenders/<tender_id>/build")
@state_change
@login_required
def build(tender_id):
    check_tender_id(tender_id)
    project_type = request.form.get("project_type", "")
    codes = [c.strip() for c in (request.form.get("activity_codes") or "").split(",") if c.strip()]
    if project_type not in PROJECT_TYPES:
        return message("نوع المشروع غير صالح.", 400)
    if not codes or len(codes) > 100 or not all(_CODE.match(c) for c in codes):
        return message("أكواد الأنشطة غير صالحة (مثال: 001,002).", 400)
    conn = db()
    config = current_app.config["NOOR_CONFIG"]
    try:
        with conn:
            role = authorize(conn, user(), tender_id, "request_build")
            tender = conn.execute("SELECT * FROM tenders WHERE tender_id = ?", (tender_id,)).fetchone()
            if tender["status"] != "accepted":
                raise RegistryError("not_accepted")
            content = env_dir("NOOR_ATPAS_CONTENT_DIR") / "activities.json"
            if not content.is_file():
                raise RegistryError("not_configured", "activity library missing")
            if tender["project_type"] != project_type or json.loads(tender["activity_codes"]) != codes:
                conn.execute("UPDATE tenders SET project_type = ?, activity_codes = ? WHERE tender_id = ?",
                             (project_type, json.dumps(codes), tender_id))
                record_approval(conn, actor=user(), subject_type="field_completion",
                                subject_id=f"{tender_id}:build_inputs", decision="approved",
                                acting_role=role, tender_id=tender_id)
                tender = conn.execute("SELECT * FROM tenders WHERE tender_id = ?", (tender_id,)).fetchone()
            version = (conn.execute("SELECT max(version) FROM proposal_versions WHERE tender_id = ?",
                                    (tender_id,)).fetchone()[0] or 0) + 1
            work = work_dir(config)
            (work / "tender.json").write_text(json.dumps(tender_document(tender), ensure_ascii=False),
                                              encoding="utf-8")
            (work / "context.json").write_text(json.dumps(_context(config, tender, codes, content),
                                                          ensure_ascii=False), encoding="utf-8")
            run_platform_cli("atpas", "atpas_cli.build", [
                "--tender", str(work / "tender.json"), "--library", str(content),
                "--identity-dir", str(config.identity_dir), "--out-dir", str(work / "out"),
                "--version", str(version), "--requested-by", user().user_id,
                "--context", str(work / "context.json")], cwd=work)
            record = json.loads((work / "out" / "proposal-version.json").read_text(encoding="utf-8"))
            from noor_contracts.validate import validate
            validate(record, "proposal-version")
            docx = work / "out" / f"{tender_id}-v{version}.docx"
            digest = store(config).put_file(docx)
            if digest != record["sha256"]:
                raise RegistryError("hash_mismatch")
            conn.execute(
                "INSERT INTO proposal_versions (tender_id, version, sha256, built_at, requested_by,"
                " activity_codes, rejected_activities, status) VALUES (?, ?, ?, ?, ?, ?, ?, 'built')",
                (tender_id, version, digest, record["built_at"] or utc_now(), user().user_id,
                 json.dumps(record["activity_codes"]), json.dumps(record["rejected_activities"])))
    except AuthzError as exc:
        return refused(exc)
    except RegistryError as exc:
        return conflict(exc)
    except ToolError:
        return message("تعذّر بناء العرض؛ لم يُسجَّل إصدار.", 502)
    flash(f"بُني الإصدار {version} من العرض الفني.")
    return redirect(url_for("tenders.tender_page", tender_id=tender_id))


MAX_PROPOSAL = 30 * 1024 * 1024


@bp.post("/tenders/<tender_id>/proposal-upload")
@state_change
@login_required
def upload_proposal(tender_id):
    """A proposal the team wrote in Word joins the versions, so JoUReady reviews it like a built one."""
    check_tender_id(tender_id)
    upload = request.files.get("proposal")
    if upload is None or not upload.filename or not upload.filename.lower().endswith(".docx"):
        return message("ارفع العرض الفني كملف Word (.docx).", 400)
    data = upload.stream.read(MAX_PROPOSAL + 1)
    if len(data) > MAX_PROPOSAL or not data.startswith(b"PK\x03\x04"):
        return message("الملف لازم يكون Word سليم وأقل من 30 ميجا.", 400)
    conn = db()
    config = current_app.config["NOOR_CONFIG"]
    try:
        with conn:
            authorize(conn, user(), tender_id, "request_build")
            tender = conn.execute("SELECT * FROM tenders WHERE tender_id = ?", (tender_id,)).fetchone()
            if tender["status"] != "accepted":
                raise RegistryError("not_accepted")
            version = (conn.execute("SELECT max(version) FROM proposal_versions WHERE tender_id = ?",
                                    (tender_id,)).fetchone()[0] or 0) + 1
            digest = store(config).put_bytes(data)
            conn.execute(
                "INSERT INTO proposal_versions (tender_id, version, sha256, built_at, requested_by,"
                " activity_codes, rejected_activities, status) VALUES (?, ?, ?, ?, ?, ?, '[]', 'built')",
                (tender_id, version, digest, utc_now(), user().user_id, json.dumps(["uploaded"])))
    except AuthzError as exc:
        return refused(exc)
    except RegistryError as exc:
        return conflict(exc)
    flash(f"اترفع العرض كإصدار {version}، وجاهز للمراجعة وفحص التناسق.", "info")
    return redirect(url_for("tenders.tender_page", tender_id=tender_id) + "#build")


TEAM_NOTE = "ملاحظة للفريق (تُحذف قبل التقديم)"


def without_team_notes(data: bytes) -> bytes:
    """The proposal with every team-note paragraph removed: the copy to submit."""
    import io

    from docx import Document
    doc = Document(io.BytesIO(data))
    for par in list(doc.paragraphs):
        if par.text.startswith(TEAM_NOTE):
            par._p.getparent().remove(par._p)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@bp.get("/tenders/<tender_id>/proposal/<int:version>.docx")
@login_required
def proposal_docx(tender_id, version):
    """A proposal version as Word. ``?clean=1`` drops the team notes, for the copy to submit."""
    from flask import Response

    from .artifacts import StoreError
    check_tender_id(tender_id)
    try:
        authorize(db(), user(), tender_id, "view")
    except AuthzError as exc:
        return refused(exc)
    row = db().execute("SELECT sha256 FROM proposal_versions WHERE tender_id = ? AND version = ?",
                       (tender_id, version)).fetchone()
    if row is None:
        return message("الإصدار ده مش موجود.", 404)
    try:
        data = store(current_app.config["NOOR_CONFIG"]).read_bytes(row["sha256"])
    except (StoreError, OSError):
        return message("ملف الإصدار مش موجود في المخزن.", 404)
    clean = request.args.get("clean") == "1"
    if clean:
        data = without_team_notes(data)
    name = f"{tender_id}-v{version}{'-للتقديم' if clean else ''}.docx"
    from urllib.parse import quote
    return Response(data, mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f"attachment; filename=\"{tender_id}-v{version}"
                                                    f"{'-submit' if clean else ''}.docx\"; filename*=UTF-8''{quote(name)}"})
