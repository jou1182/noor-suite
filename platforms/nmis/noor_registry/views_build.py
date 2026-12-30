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
            run_platform_cli("atpas", "atpas_cli.build", [
                "--tender", str(work / "tender.json"), "--library", str(content),
                "--identity-dir", str(config.identity_dir), "--out-dir", str(work / "out"),
                "--version", str(version), "--requested-by", user().user_id], cwd=work)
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
