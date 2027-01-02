"""Knowledge library, evidence vault, lessons and the AI provider settings.

See :mod:`knowledge` and :mod:`ai_provider`. Reading is open to every signed-in user;
changing the vault or the provider is the owner's (proposal manager), with the password
re-entered for the provider because it decides where booklet text may go.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from werkzeug.security import check_password_hash

from . import ai_provider, knowledge
from .authz import AuthzError, authorize
from .db import utc_now
from .security import login_required, state_change
from .views_common import check_tender_id, db, message, refused, user
from .views_review import resolve_rfp

bp = Blueprint("knowledge", __name__)

MAX_FILE = 20 * 1024 * 1024
SAFE_NAME = re.compile(r"[^\w.\-]+", re.UNICODE)
TEXT_RE = re.compile(r"^[^\x00-\x1f<>]{2,200}$")


EXP_IN_NAME = re.compile(r"EXP[-_ ]?(\d{1,2})[-_.](\d{1,2})[-_.](\d{4})", re.I)


def expiry_from_name(name: str) -> str | None:
    """The company's file names carry the expiry (e.g. GOSI_EXP-17-01-2027.pdf): read it."""
    m = EXP_IN_NAME.search(name or "")
    if not m:
        return None
    day, month, year = (int(g) for g in m.groups())
    if 1 <= day <= 31 and 1 <= month <= 12:
        return f"{year:04d}-{month:02d}-{day:02d}"
    return None


def _config():
    return current_app.config["NOOR_CONFIG"]


def _owner():
    me = user()
    if me is None or me.kind != "proposal_manager" or not me.enabled:
        abort(403)
    return me


@bp.get("/library")
@login_required
def library():
    from .views_tenders import PROJECT_TYPE_AR, PROJECT_TYPES
    plans = {t: knowledge.activity_plan(t) for t in PROJECT_TYPES}
    with knowledge.open_kb(_config().data_dir) as kb:
        evidence = knowledge.evidence_rows(kb)
        clients = [c for c in knowledge.client_profiles(db(), kb) if c["decided"]]
    me = user()
    return render_template(
        "knowledge/library.html", plans=plans, project_types=PROJECT_TYPES,
        project_type_labels=PROJECT_TYPE_AR, standards=knowledge.STANDARDS,
        standards_source=knowledge.STANDARDS_SOURCE, project_map=knowledge.PROJECT_MAP,
        sbc_parts=knowledge.SBC_PARTS, sbc_source=knowledge.SBC_SOURCE, sbc_by_project=knowledge.SBC_BY_PROJECT,
        library_notes=knowledge.LIBRARY_NOTES,
        registry_loaded=bool(knowledge.load_registry()), evidence=evidence, entities=knowledge.ENTITIES,
        clients=clients, identity_user_is_owner=bool(me and me.kind == "proposal_manager"),
        vault={"live": sum(1 for e in evidence if not e["expired"]), "expired": sum(1 for e in evidence if e["expired"]),
               "soon": sum(1 for e in evidence if e["soon"]),
               "missing": sorted(k for k in knowledge.ALWAYS_REQUIRED
                                 if not any(e["kind"] == k and not e["expired"] for e in evidence))},
        kinds=knowledge.EVIDENCE_KINDS, groups=knowledge.EVIDENCE_GROUPS, kind_group=knowledge.KIND_GROUP,
        sectors=knowledge.SECTOR_LABELS, outcomes=_outcomes(),
        lessons=knowledge.lessons(db()), can_edit=bool(me and me.kind == "proposal_manager"))


def _outcomes():
    with knowledge.open_kb(_config().data_dir) as kb:
        return [dict(r) for r in kb.execute("SELECT * FROM outcomes ORDER BY recorded_at DESC LIMIT 50")]


OUTCOME_LABELS = {"won": "كسبناها", "lost": "خسرناها", "withdrawn": "انسحبنا", "cancelled": "اتلغت"}


@bp.post("/tenders/<tender_id>/outcome")
@state_change
@login_required
def record_outcome(tender_id):
    check_tender_id(tender_id)
    me = _owner()
    if db().execute("SELECT 1 FROM tenders WHERE tender_id = ?", (tender_id,)).fetchone() is None:
        return message("المنافسة غير موجودة.", 404)
    result = request.form.get("result", "")
    winner = (request.form.get("winner") or "").strip() or None
    lesson = (request.form.get("lesson") or "").strip()[:2000] or None
    rank = (request.form.get("our_rank") or "").strip()
    if result not in OUTCOME_LABELS or (winner and not TEXT_RE.match(winner)):
        return message("اختار النتيجة، واسم الفائز من غير رموز.", 400)
    if rank and not rank.isdigit():
        return message("ترتيبنا لازم يكون رقم.", 400)
    with knowledge.open_kb(_config().data_dir) as kb:
        kb.execute("INSERT OR REPLACE INTO outcomes (tender_id, result, winner, our_rank, lesson, recorded_by,"
                   " recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (tender_id, result, winner, int(rank) if rank else None, lesson, me.user_id, utc_now()))
    flash(f"اتسجلت نتيجة الترسية: {OUTCOME_LABELS[result]}.", "info")
    return redirect(url_for("tenders.tender_page", tender_id=tender_id) + "#outcome")


@bp.post("/library/evidence")
@state_change
@login_required
def add_evidence():
    me = _owner()
    form = request.form
    kind, title = form.get("kind", ""), (form.get("title") or "").strip()
    issuer = (form.get("issuer") or "").strip() or None
    sector = form.get("sector") or None
    valid_until = (form.get("valid_until") or "").strip() or None
    data_class = form.get("data_class", "real")
    if kind not in knowledge.EVIDENCE_KINDS or not TEXT_RE.match(title):
        return message("اكتب عنوان المستند واختار نوعه.", 400)
    if issuer and not TEXT_RE.match(issuer):
        return message("اسم الجهة المصدرة فيه رموز مش مسموحة.", 400)
    if sector and sector not in knowledge.SECTOR_LABELS:
        return message("القطاع مش معروف.", 400)
    if valid_until and not knowledge.DATE_RE.match(valid_until):
        return message("تاريخ الصلاحية بالشكل 2027-06-30.", 400)
    if data_class not in ("real", "synthetic"):
        return message("نوع البيانات مش معروف.", 400)
    entity = form.get("entity", "self")
    if entity not in knowledge.ENTITIES:
        return message("الكيان المالك مش معروف.", 400)
    file_name = digest = None
    upload = request.files.get("file")
    if upload is not None and upload.filename and not valid_until:
        valid_until = expiry_from_name(upload.filename)
    if upload is not None and upload.filename:
        data = upload.stream.read(MAX_FILE + 1)
        lower = upload.filename.lower()
        ok = (lower.endswith(".pdf") and data.startswith(b"%PDF")) or (
            lower.endswith(".docx") and data.startswith(b"PK\x03\x04"))
        if len(data) > MAX_FILE or not ok:
            return message("الملف لازم يكون PDF أو Word سليم، وأقل من 20 ميجا.", 400)
        import hashlib
        digest = hashlib.sha256(data).hexdigest()
        with knowledge.open_kb(_config().data_dir) as kb:
            same = kb.execute("SELECT title FROM evidence WHERE sha256 = ?", (digest,)).fetchone()
        if same is not None:   # the owner's D-13: the same file under a new name is still the same file
            return message(f"الملف ده مرفوع قبل كده باسم «{same['title']}».", 409)
        folder = Path(_config().data_dir) / "evidence"
        folder.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        file_name = f"{stamp}-{SAFE_NAME.sub('_', Path(upload.filename).name)[-80:]}"
        (folder / file_name).write_bytes(data)
    with knowledge.open_kb(_config().data_dir) as kb:
        kb.execute("INSERT INTO evidence (kind, title, issuer, sector, valid_until, file_name, data_class,"
                   " added_by, added_at, entity, sha256) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (kind, title, issuer, sector, valid_until, file_name, data_class, me.user_id, utc_now(),
                    entity, digest))
    flash(f"اتضاف «{title}» لخزنة الأدلة.", "info")
    return redirect(url_for("knowledge.library") + "#evidence")


@bp.post("/library/sample")
@state_change
@login_required
def library_sample():
    """Fill an empty vault with invented, clearly marked company assets so every page can be tried."""
    from datetime import date
    me = _owner()
    with knowledge.open_kb(_config().data_dir) as kb:
        if kb.execute("SELECT COUNT(*) FROM evidence").fetchone()[0]:
            return message("الخزنة فيها مستندات بالفعل؛ العينة بتتحط في خزنة فاضية بس.", 409)
        for kind, title, sector, valid in knowledge.sample_vault(date.today()):
            kb.execute("INSERT INTO evidence (kind, title, issuer, sector, valid_until, file_name, data_class,"
                       " added_by, added_at, entity, sha256) VALUES (?, ?, NULL, ?, ?, NULL, 'synthetic', ?, ?,"
                       " 'self', NULL)", (kind, title, sector, valid, me.user_id, utc_now()))
    flash("اتحطت مستندات عينة في الخزنة، وكلها متعلّم عليها «تجريبي». تقدر تمسحها وتحط الحقيقي بعدين.", "info")
    return redirect(url_for("knowledge.library") + "#evidence")


@bp.get("/settings/ai")
@login_required
def ai_settings():
    _owner()
    settings = ai_provider.public_view(ai_provider.load(_config().data_dir))
    return render_template("knowledge/ai.html", settings=settings, modes=ai_provider.MODE_LABELS,
                           presets=ai_provider.PRESETS)


@bp.post("/settings/ai")
@state_change
@login_required
def save_ai_settings():
    me = _owner()
    row = db().execute("SELECT password_hash FROM users WHERE user_id = ?", (me.user_id,)).fetchone()
    supplied = request.form.get("owner_password") or ""
    if not (row and supplied and check_password_hash(row["password_hash"], supplied)):
        flash("كلمة المرور غير صحيحة، ومفيش حاجة اتغيرت.", "error")
        return redirect(url_for("knowledge.ai_settings"))
    mode = request.form.get("mode", "none")
    base_url = (request.form.get("base_url") or "").strip()
    model = (request.form.get("model") or "").strip()
    problem = ai_provider.validate(mode, base_url, model)
    if problem:
        flash(problem, "error")
        return redirect(url_for("knowledge.ai_settings"))
    current = ai_provider.load(_config().data_dir)
    key = (request.form.get("api_key") or "").strip()
    if mode != "cloud":
        key = ""
    elif not key and current.get("mode") == "cloud":
        key = current.get("api_key", "")  # keep the stored key when the field is left empty
    if mode == "cloud" and not key:
        flash("المزود السحابي محتاج مفتاح API.", "error")
        return redirect(url_for("knowledge.ai_settings"))
    ai_provider.save(_config().data_dir, {"mode": mode, "base_url": base_url if mode != "none" else "",
                                          "model": model if mode != "none" else "", "api_key": key,
                                          **ai_provider.parse_prices(request.form),
                                          "set_by": me.user_id, "set_at": utc_now()})
    flash("اتحفظ اختيار مزود الذكاء الاصطناعي.", "info")
    return redirect(url_for("knowledge.ai_settings"))


@bp.post("/settings/ai/test")
@state_change
@login_required
def test_ai():
    _owner()
    try:
        flash(ai_provider.test(ai_provider.load(_config().data_dir)), "info")
    except ai_provider.ProviderError as exc:
        flash(str(exc), "error")
    return redirect(url_for("knowledge.ai_settings"))


BOOKLET_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.(docx|pdf)$")


def _booklet(name: str) -> Path | None:
    exchange = Path(_config().exchange_dir).resolve()
    if not BOOKLET_NAME.match(name or "") or ".." in name:
        return None
    candidate = exchange / name
    if candidate.is_symlink() or not candidate.is_file() or candidate.resolve().parent != exchange:
        return None
    return candidate.resolve()


def booklet_files() -> list[str]:
    exchange = Path(_config().exchange_dir)
    return sorted(p.name for p in exchange.iterdir()
                  if p.is_file() and not p.is_symlink() and BOOKLET_NAME.match(p.name)) if exchange.is_dir() else []


def saved_registers(tender_id: str) -> dict | None:
    import json
    path = Path(_config().data_dir) / "registers" / f"{tender_id}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


@bp.post("/tenders/<tender_id>/registers")
@state_change
@login_required
def build_registers(tender_id):
    """Booklet registers by Python only (no model, no cost)."""
    import json

    from . import booklet
    check_tender_id(tender_id)
    try:
        authorize(db(), user(), tender_id, "run_review")
    except AuthzError as exc:
        return refused(exc)
    path = _booklet(request.form.get("booklet", ""))
    if path is None:
        return message("اختار ملف كراسة أو معايير موجود.", 409)
    try:
        result = booklet.registers(path)
    except Exception:  # noqa: BLE001 - a broken file must not break the page
        return message("مقدرتش أقرا الملف ده. لو PDF ممسوح ضوئيًا محتاج OCR الأول.", 422)
    result["source"] = path.name
    result["built_at"] = utc_now()
    folder = Path(_config().data_dir) / "registers"
    folder.mkdir(exist_ok=True)
    (folder / f"{tender_id}.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    flash(f"اتبنت السجلات من {path.name}: {result['count_line']}", "info")
    return redirect(url_for("tenders.tender_page", tender_id=tender_id) + "#matrix")


@bp.post("/tenders/<tender_id>/marks")
@state_change
@login_required
def save_marks(tender_id):
    """The people's scores and statuses per criterion; the weighted score is computed by code."""
    from . import booklet
    check_tender_id(tender_id)
    me = user()
    try:
        authorize(db(), me, tender_id, "run_review")
    except AuthzError as exc:
        return refused(exc)
    regs = saved_registers(tender_id)
    if regs is None:
        return message("ابنِ السجلات الأول.", 409)
    ids = ([c["id"] for c in regs["criteria"]] + [g["id"] for g in regs["gates"]]
           + [q["id"] for q in regs.get("requirements", [])[:120]])
    rows = []
    for item_id in ids:
        raw = (request.form.get(f"score-{item_id}") or "").strip()
        status = request.form.get(f"status-{item_id}") or None
        if raw and (not raw.isdigit() or int(raw) > 100):
            return message("الدرجة من 0 لـ 100.", 400)
        if status and status not in booklet.STATUS:
            return message("الحالة مش معروفة.", 400)
        if raw or status:
            rows.append((tender_id, item_id, int(raw) if raw else None, status, me.user_id, utc_now()))
    with knowledge.open_kb(_config().data_dir) as kb:
        kb.executemany("INSERT OR REPLACE INTO marks (tender_id, item_id, score, status, marked_by, marked_at)"
                       " VALUES (?, ?, ?, ?, ?, ?)", rows)
    flash(f"اتحفظت {len(rows)} درجة/حالة، والدرجة الموزونة اتحسبت.", "info")
    return redirect(url_for("tenders.tender_page", tender_id=tender_id) + "#matrix")


def _docx_text(path: Path) -> str:
    from docx import Document
    doc = Document(str(path))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for r in table.rows:
            parts.append(" | ".join(c.text.strip() for c in r.cells))
    return "\n".join(parts)


@bp.post("/tenders/<tender_id>/ai-summary")
@state_change
@login_required
def ai_summary(tender_id):
    check_tender_id(tender_id)
    me = user()
    config = _config()
    try:
        authorize(db(), me, tender_id, "run_review")
    except AuthzError as exc:
        return refused(exc)
    settings = ai_provider.load(config.data_dir)
    try:
        rfp = resolve_rfp(Path(config.exchange_dir).resolve(), request.form.get("rfp_name", ""))
    except Exception:  # noqa: BLE001 - the resolver raises several kinds; all mean "not usable"
        return message("اختار ملف كراسة موجود.", 409)
    try:
        text, run = ai_provider.summarize_requirements(settings, _docx_text(rfp))
    except ai_provider.ProviderError as exc:
        flash(str(exc), "error")
        return redirect(url_for("tenders.tender_page", tender_id=tender_id) + "#analysis")
    with knowledge.open_kb(config.data_dir) as kb:
        kb.execute("INSERT INTO ai_notes (tender_id, rfp_name, provider, model, text, created_by, created_at)"
                   " VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (tender_id, rfp.name, settings["mode"], settings["model"], text, me.user_id, utc_now()))
        kb.execute("INSERT INTO ai_runs (tender_id, task, provider, model, tokens_in, tokens_out, usd, measured,"
                   " ran_by, ran_at) VALUES (?, 'requirements_summary', ?, ?, ?, ?, ?, ?, ?, ?)",
                   (tender_id, settings["mode"], settings["model"], run["tokens_in"], run["tokens_out"], run["usd"],
                    1 if run["measured"] else 0, me.user_id, utc_now()))
    flash(f"اتعمل ملخص المتطلبات ({run['tokens_in'] + run['tokens_out']:,} رمز، {run['usd']:.3f}$)."
          " راجعه قبل ما تعتمد عليه.", "info")
    return redirect(url_for("tenders.tender_page", tender_id=tender_id) + "#analysis")


def saved_consistency(tender_id: str) -> dict | None:
    import json
    path = Path(_config().data_dir) / "consistency" / f"{tender_id}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


@bp.post("/tenders/<tender_id>/consistency")
@state_change
@login_required
def run_consistency(tender_id):
    """Booklet against the latest proposal version: durations, copied cities, template leftovers."""
    import json

    from . import consistency
    from .thread_tools import docx_text, store
    check_tender_id(tender_id)
    me = user()
    config = _config()
    try:
        authorize(db(), me, tender_id, "run_review")
    except AuthzError as exc:
        return refused(exc)
    version = db().execute("SELECT * FROM proposal_versions WHERE tender_id = ? ORDER BY version DESC LIMIT 1",
                           (tender_id,)).fetchone()
    if version is None:
        return message("مفيش إصدار للعرض لسه. ابني العرض الأول.", 409)
    try:
        rfp = resolve_rfp(Path(config.exchange_dir).resolve(), request.form.get("rfp_name", ""))
    except Exception:  # noqa: BLE001 - the resolver raises several kinds; all mean "not usable"
        return message("اختار ملف كراسة موجود.", 409)
    proposal = docx_text(store(config).read_bytes(version["sha256"])) or ""
    findings = consistency.check(_docx_text(rfp), proposal)
    out = Path(config.data_dir) / "consistency"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{tender_id}.json").write_text(json.dumps(
        {"version": version["version"], "rfp": rfp.name, "findings": findings, "at": utc_now(), "by": me.user_id},
        ensure_ascii=False), encoding="utf-8")
    flash(f"فحص التناسق خلص: {len(findings)} ملاحظة." if findings else "فحص التناسق خلص ومفيش تعارض.", "info")
    return redirect(url_for("tenders.tender_page", tender_id=tender_id) + "#review")


def _csv_cell(value) -> str:
    """Spreadsheet-safe text: a cell that starts like a formula is kept as text."""
    text = str(value if value is not None else "")
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@bp.get("/insights")
@login_required
def insights():
    """Win/loss insights across the platform's tenders (owner's D-52 extended to the whole portfolio)."""
    from .views_tenders import PROJECT_TYPE_AR
    with knowledge.open_kb(_config().data_dir) as kb:
        data = knowledge.portfolio(db(), kb, _config().data_dir)
    return render_template("knowledge/insights.html", p=data, type_labels=PROJECT_TYPE_AR)


@bp.get("/tenders/<tender_id>/rfi.csv")
@login_required
def rfi_csv(tender_id):
    """The clarification questions as a CSV that opens in Excel with Arabic intact (UTF-8 BOM)."""
    import csv
    import io

    from flask import Response

    from .views_tenders import _latest_analysis, _matrix
    check_tender_id(tender_id)
    try:
        authorize(db(), user(), tender_id, "view")
    except AuthzError as exc:
        return refused(exc)
    row = db().execute("SELECT * FROM tenders WHERE tender_id = ?", (tender_id,)).fetchone()
    if row is None:
        abort(404)
    questions = knowledge.clarification_questions(db(), tender_id, _latest_analysis(tender_id),
                                                  (_matrix(tender_id) or {}).get("regs"))
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["م", "المنافسة", "السؤال", "الحالة"])
    for n, q in enumerate(questions, start=1):
        writer.writerow([n, _csv_cell(row["title"]), _csv_cell(q), "مسودة"])
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=RFI_{tender_id}.csv"})


def _ics_text(value: str) -> str:
    """RFC 5545 TEXT escaping; line breaks and control characters never reach the calendar."""
    value = "".join(ch if ch >= " " else " " for ch in str(value))
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")[:240]


def _ics_time(value: str | None) -> str | None:
    from datetime import UTC, datetime
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        return None
    return moment.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


@bp.get("/tenders/<tender_id>/calendar.ics")
@login_required
def tender_calendar(tender_id):
    """The tender's closing and its open team tasks as a calendar file (Outlook, Google, Apple)."""
    from flask import Response
    check_tender_id(tender_id)
    try:
        authorize(db(), user(), tender_id, "view")
    except AuthzError as exc:
        return refused(exc)
    row = db().execute("SELECT * FROM tenders WHERE tender_id = ?", (tender_id,)).fetchone()
    if row is None:
        abort(404)
    stamp = _ics_time(utc_now())
    events = []
    closing = _ics_time(row["closing_at"])
    if closing:
        events.append((f"{tender_id}-closing", closing, f"إغلاق المنافسة: {row['title']}",
                       f"{row['issuing_entity'] or ''} {row['etimad_ref'] or ''}".strip()))
    inquiry = (saved_registers(tender_id) or {}).get("inquiry_deadline")
    if inquiry:
        events.append((f"{tender_id}-inquiry", _ics_time(f"{inquiry}T09:00:00+03:00"),
                       f"آخر موعد للاستفسارات: {row['title']}", "ابعت أسئلة الاستيضاح على اعتماد قبل الموعد ده."))
    for t in db().execute("SELECT t.*, u.display_name AS owner_name FROM tasks t"
                          " LEFT JOIN users u ON u.user_id = t.owner_user_id"
                          " WHERE t.tender_id = ? AND t.status = 'open'", (tender_id,)):
        due = _ics_time(t["due_at"])
        if due:
            events.append((t["task_id"], due, t["title"], f"المسؤول: {t['owner_name'] or 'لسه'}"))
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Noor//Tender calendar//AR", "CALSCALE:GREGORIAN"]
    for uid, when, summary, desc in events:
        lines += ["BEGIN:VEVENT", f"UID:{uid}@noor", f"DTSTAMP:{stamp}", f"DTSTART:{when}", f"DTEND:{when}",
                  f"SUMMARY:{_ics_text(summary)}", f"DESCRIPTION:{_ics_text(desc)}",
                  "BEGIN:VALARM", "TRIGGER:-P1D", "ACTION:DISPLAY", f"DESCRIPTION:{_ics_text(summary)}",
                  "END:VALARM", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return Response("\r\n".join(lines) + "\r\n", mimetype="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=Noor_{tender_id}.ics"})


@bp.get("/tenders/<tender_id>/fix-pack")
@login_required
def fix_pack(tender_id):
    """The closing pack: what is left before submission, CV alternatives, compliance matrix, plan skeletons."""
    check_tender_id(tender_id)
    try:
        authorize(db(), user(), tender_id, "view")
    except AuthzError as exc:
        return refused(exc)
    row = db().execute("SELECT * FROM tenders WHERE tender_id = ?", (tender_id,)).fetchone()
    if row is None:
        abort(404)
    pack = pack_for(tender_id, row)
    from .views_approval import task_rights
    return render_template("knowledge/fixpack.html", tender=row, pack=pack, utc_now=utc_now(),
                           can_plan=task_rights(db(), tender_id)["plan"])


def pack_for(tender_id: str, row) -> dict:
    """The D-51 closing pack of one tender, from its registers, vault, saved checks and latest review."""
    from .views_tenders import _matrix
    m = _matrix(tender_id) or {}
    with knowledge.open_kb(_config().data_dir) as kb:
        cvs = [dict(r) for r in kb.execute("SELECT * FROM evidence WHERE kind = 'cv'")]
        assets = knowledge.asset_check(kb, row["closing_at"], row["project_type"])
    findings = [dict(r) for r in db().execute(
        "SELECT f.* FROM findings f JOIN review_reports r ON r.report_id = f.report_id WHERE r.tender_id = ?"
        " AND r.proposal_version = (SELECT MAX(proposal_version) FROM review_reports WHERE tender_id = ?)",
        (tender_id, tender_id))]
    return knowledge.fix_pack(m.get("sheet"), m.get("regs"), m.get("staffing", []), cvs,
                              saved_consistency(tender_id), assets, findings, m.get("outline"), m.get("coverage"),
                              m.get("claims"))


def _report_inputs(tender_id: str):
    from . import report
    from .views_tenders import _matrix
    row = db().execute("SELECT * FROM tenders WHERE tender_id = ?", (tender_id,)).fetchone()
    if row is None:
        abort(404)
    m = _matrix(tender_id) or {}
    if not m.get("regs"):
        return row, None
    with knowledge.open_kb(_config().data_dir) as kb:
        cvs = [dict(r) for r in kb.execute("SELECT * FROM evidence WHERE kind = 'cv'")]
        assets = knowledge.asset_check(kb, row["closing_at"], row["project_type"])
    findings = [dict(r) for r in db().execute(
        "SELECT f.* FROM findings f JOIN review_reports r ON r.report_id = f.report_id WHERE r.tender_id = ?"
        " AND r.proposal_version = (SELECT MAX(proposal_version) FROM review_reports WHERE tender_id = ?)",
        (tender_id, tender_id))]
    cons = saved_consistency(tender_id)
    pack = knowledge.fix_pack(m.get("sheet"), m["regs"], m.get("staffing", []), cvs, cons, assets, findings,
                              m.get("outline"), m.get("coverage"), m.get("claims"))
    return row, report.build(dict(row), m["regs"], m.get("marks", {}), m.get("sheet", {}), cons, pack, findings,
                             m.get("coverage"))


@bp.get("/tenders/<tender_id>/staffing.docx")
@login_required
def staffing_docx(tender_id):
    """The proposed-staff file: each role the booklet asks for, the CV that fills it, and what to tailor."""
    from flask import Response

    from . import staffing_doc
    from .views_tenders import _matrix
    check_tender_id(tender_id)
    try:
        authorize(db(), user(), tender_id, "view")
    except AuthzError as exc:
        return refused(exc)
    row = db().execute("SELECT * FROM tenders WHERE tender_id = ?", (tender_id,)).fetchone()
    if row is None:
        abort(404)
    staffing = (_matrix(tender_id) or {}).get("staffing")
    if not staffing:
        return message("الكراسة مفيهاش كوادر مطلوبة، أو سجلاتها لسه ما اتبنتش من مرحلة التحليل.", 409)
    return Response(staffing_doc.to_docx(dict(row), staffing),
                    mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f"attachment; filename=Staffing_{tender_id}.docx"})


@bp.get("/tenders/<tender_id>/report")
@login_required
def final_report(tender_id):
    """The final review report in the review constitution's structure, from the earlier stages."""
    check_tender_id(tender_id)
    try:
        authorize(db(), user(), tender_id, "view")
    except AuthzError as exc:
        return refused(exc)
    row, rep = _report_inputs(tender_id)
    if rep is None:
        return message("ابنِ سجلات الكراسة الأول من مرحلة التحليل.", 409)
    return render_template("knowledge/report.html", tender=row, rep=rep, status_ar=_status_ar())


@bp.get("/tenders/<tender_id>/report.json")
@login_required
def final_report_json(tender_id):
    """The same report as JSON in the constitution's section 8 schema, for the JoUReady report template."""
    import json

    from flask import Response
    check_tender_id(tender_id)
    try:
        authorize(db(), user(), tender_id, "view")
    except AuthzError as exc:
        return refused(exc)
    _row, rep = _report_inputs(tender_id)
    if rep is None:
        return message("ابنِ سجلات الكراسة الأول من مرحلة التحليل.", 409)
    rep.pop("unjudged", None)
    return Response(json.dumps(rep, ensure_ascii=False, indent=2), mimetype="application/json; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=JoUReady_{tender_id}.json"})


def _status_ar():
    from . import booklet
    return booklet.STATUS


@bp.get("/tenders/<tender_id>/report.docx")
@login_required
def final_report_docx(tender_id):
    """The final report as a Word file in the house style (Tajawal, fern green, cream)."""
    from flask import Response

    from . import report
    check_tender_id(tender_id)
    try:
        authorize(db(), user(), tender_id, "view")
    except AuthzError as exc:
        return refused(exc)
    _row, rep = _report_inputs(tender_id)
    if rep is None:
        return message("ابنِ سجلات الكراسة الأول من مرحلة التحليل.", 409)
    return Response(report.to_docx(rep),
                    mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f"attachment; filename=JoUReady_{tender_id}.docx"})
