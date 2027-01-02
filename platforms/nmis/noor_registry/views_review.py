"""W4 (001 T087): run the JoUReady deterministic review on the latest built version.

The RFP comes from the exchange folder (chosen by name, like an import). The report,
seal and gap proposals are validated against their contracts — quotes are checked
against the stored files — before anything is written. Verdicts stay ``proposed``.
"""

from __future__ import annotations

import json
import re  # noqa: E402
import shutil
from pathlib import Path

from flask import Blueprint, current_app, flash, redirect, request, url_for

from .authz import AuthzError, authorize
from .registry import RegistryError
from .runners import ToolError
from .security import login_required, state_change
from .thread_tools import docx_text, run_platform_cli, store, work_dir
from .views_build import tender_document
from .views_common import check_tender_id, conflict, db, message, refused, user

_DOCX_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.docx$")
MAX_RFP_BYTES = 20 * 1024 * 1024


def resolve_rfp(exchange_dir: Path, name: str) -> Path:
    """A bare .docx name directly inside the exchange folder: no paths, links or oversize files."""
    if not isinstance(name, str) or ".." in name or not _DOCX_NAME.match(name):
        raise RegistryError("not_configured", "bad rfp name")
    candidate = exchange_dir / name
    if candidate.is_symlink():
        raise RegistryError("not_configured", "symbolic link")
    resolved = candidate.resolve()
    if resolved.parent != exchange_dir or not resolved.is_file() or resolved.stat().st_size > MAX_RFP_BYTES:
        raise RegistryError("not_configured", "rfp not found in the exchange folder")
    return resolved

bp = Blueprint("review", __name__)


def review_document(tender, version) -> dict:
    """The tender record JoUReady reviews against.

    A proposal the team wrote and uploaded has no ATPAS activity sections, so the activity check is
    left out for it (no codes); a tender whose project type was never chosen reviews as ``unspecified``.
    """
    doc = tender_document(tender)
    if json.loads(version["activity_codes"] or "[]") == ["uploaded"]:
        doc["activity_codes"] = []
    doc["project_type"] = doc.get("project_type") or "unspecified"
    return doc


@bp.post("/tenders/<tender_id>/review")
@state_change
@login_required
def run_review(tender_id):
    check_tender_id(tender_id)
    config = current_app.config["NOOR_CONFIG"]
    conn = db()
    try:
        with conn:
            authorize(conn, user(), tender_id, "run_review")
            tender = conn.execute("SELECT * FROM tenders WHERE tender_id = ?", (tender_id,)).fetchone()
            if tender["status"] != "accepted":
                raise RegistryError("not_accepted")
            version = conn.execute(
                "SELECT * FROM proposal_versions WHERE tender_id = ? AND status = 'built'"
                " ORDER BY version DESC LIMIT 1", (tender_id,)).fetchone()
            if version is None:
                raise RegistryError("no_version")
            rfp_src = resolve_rfp(Path(config.exchange_dir).resolve(), request.form.get("rfp_name", ""))
            work = work_dir(config)
            shutil.copyfile(rfp_src, work / "rfp.docx")
            artifacts = store(config)
            (work / "proposal.docx").write_bytes(artifacts.read_bytes(version["sha256"]))
            (work / "tender.json").write_text(json.dumps(review_document(tender, version), ensure_ascii=False),
                                              encoding="utf-8")
            run_platform_cli("jouready", "jr_cli.review", [
                "--root", str(work), "--rfp", str(work / "rfp.docx"),
                "--proposal", str(work / "proposal.docx"), "--tender", str(work / "tender.json"),
                "--version", str(version["version"]), "--out-dir", str(work / "out")], cwd=work)
            report_bytes = (work / "out" / "report.json").read_bytes()
            report = json.loads(report_bytes)
            seal = json.loads((work / "out" / "seal.json").read_text(encoding="utf-8"))
            gaps = json.loads((work / "out" / "gaps.json").read_text(encoding="utf-8"))
            rfp_bytes = (work / "rfp.docx").read_bytes()
            rfp_id = artifacts.put_bytes(rfp_bytes)
            texts = {rfp_id: docx_text(rfp_bytes), version["sha256"]: docx_text(artifacts.read_bytes(version["sha256"]))}
            from noor_contracts.validate import ContractError, validate
            try:
                validate(report, "review-report", quote_resolver=texts.get)
                validate(seal, "seal")
                for gap in gaps:
                    validate(gap, "gap-proposal")
            except ContractError as exc:
                raise RegistryError("bad_report") from exc
            if report["tender_id"] != tender_id or report["proposal_sha256"] != version["sha256"]:
                raise RegistryError("bad_report")
            report_id = report["report_id"]
            conn.execute(
                "INSERT OR IGNORE INTO review_reports (report_id, tender_id, proposal_version, proposal_sha256,"
                " rfp_sha256, report_sha256, artifact_id, seal_artifact_id, checks_run, limitations)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (report_id, tender_id, version["version"], version["sha256"], report["rfp_sha256"],
                 artifacts.put_bytes(report_bytes), artifacts.put_bytes(report_bytes),
                 artifacts.put_bytes(json.dumps(seal, ensure_ascii=False).encode("utf-8")),
                 json.dumps(report["checks_run"]), json.dumps(report["limitations"], ensure_ascii=False)))
            for finding in report["findings"]:
                conn.execute(
                    "INSERT OR IGNORE INTO findings (finding_key, report_id, criterion_id, result, sources, message)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (finding["finding_key"], report_id, finding["criterion_id"], finding["result"],
                     json.dumps(finding["sources"], ensure_ascii=False), finding["message"]))
            for gap in gaps:
                conn.execute(
                    "INSERT OR IGNORE INTO gap_proposals (finding_key, tender_id, report_id, proposal_version,"
                    " criterion_id, summary) VALUES (?, ?, ?, ?, ?, ?)",
                    (gap["finding_key"], tender_id, report_id, gap["proposal_version"], gap["criterion_id"],
                     gap["summary"]))
    except AuthzError as exc:
        return refused(exc)
    except RegistryError as exc:
        return conflict(exc)
    except ToolError:
        return message("تعذّر تشغيل المراجعة؛ لم يُسجَّل تقرير.", 502)
    flash(f"اكتملت المراجعة: {len(gaps)} ثغرة مقترحة، وكل الأحكام «مقترحة» حتى الاعتماد.")
    return redirect(url_for("tenders.tender_page", tender_id=tender_id))
