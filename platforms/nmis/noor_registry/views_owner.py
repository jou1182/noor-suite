"""Owner setup inside the platform (constitution 3.1.0, clause 5; ratified 2026-12-30).

In the personal edition the owner, signed in as the proposal manager, grants the capabilities
that the hackathon edition left to the offline grant procedure (001 T030): creating tenders,
enabling the review approver under a named operator, and giving that approver a tender.
Every step needs the owner's password again and writes one approval row: a human decision,
never a default. Nothing here can run for a viewer, a member or the review approver.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .authz import record_approval
from .db import utc_now
from .security import login_required, state_change
from .views_common import db, user

bp = Blueprint("owner", __name__)

MIN_LENGTH = 12
OPERATOR_PATTERN = re.compile(r"^[^\x00-\x1f<>]{2,60}$")
TENDER_PATTERN = re.compile(r"^NT-\d{4}-\d{4}$")


def _owner():
    me = user()
    if me is None or me.kind != "proposal_manager" or not me.enabled:
        abort(403)
    return me


def _ref() -> str:
    return "OWNER-UI-" + datetime.now(timezone.utc).strftime("%Y%m%d")


def _password_ok(me) -> bool:
    row = db().execute("SELECT password_hash FROM users WHERE user_id = ?", (me.user_id,)).fetchone()
    supplied = request.form.get("owner_password") or ""
    return bool(row and supplied and check_password_hash(row["password_hash"], supplied))


def _approver():
    return db().execute("SELECT user_id, enabled, operator_label FROM users"
                        " WHERE kind = 'review_approver' ORDER BY user_id LIMIT 1").fetchone()


@bp.get("/owner/setup")
@login_required
def setup():
    me = _owner()
    conn = db()
    has_creation = conn.execute("SELECT 1 FROM creation_grants WHERE user_id = ?",
                                (me.user_id,)).fetchone() is not None
    approver = _approver()
    tenders = conn.execute("SELECT tender_id, title FROM tenders ORDER BY created_at DESC LIMIT 200").fetchall()
    assigned = set()
    if approver is not None:
        assigned = {row["tender_id"] for row in conn.execute(
            "SELECT tender_id FROM memberships WHERE user_id = ? AND role = 'review_approver'",
            (approver["user_id"],))}
    return render_template("owner/setup.html", has_creation=has_creation, approver=approver,
                           tenders=tenders, assigned=assigned, min_length=MIN_LENGTH)


@bp.post("/owner/creation")
@state_change
@login_required
def grant_creation():
    me = _owner()
    if not _password_ok(me):
        flash("كلمة المرور غير صحيحة، ومفيش حاجة اتغيرت", "error")
        return redirect(url_for("owner.setup"))
    conn = db()
    if conn.execute("SELECT 1 FROM creation_grants WHERE user_id = ?", (me.user_id,)).fetchone():
        flash("صلاحية إنشاء المنافسات موجودة بالفعل", "info")
        return redirect(url_for("owner.setup"))
    with conn:
        approval_id = record_approval(conn, actor=me, subject_type="permission_grant",
                                      subject_id=f"creation:{me.user_id}", decision="approved",
                                      acting_role="configuration")
        conn.execute("INSERT INTO creation_grants (user_id, capability, owner_authorization_ref,"
                     " configured_by_user_id, granted_at, grant_approval_id)"
                     " VALUES (?, 'create_synthetic_tender', ?, ?, ?, ?)",
                     (me.user_id, _ref(), me.user_id, utc_now(), approval_id))
    flash("اتفعّلت صلاحية إنشاء المنافسات لحسابك", "info")
    return redirect(url_for("owner.setup"))


@bp.post("/owner/review-approver")
@state_change
@login_required
def enable_review_approver():
    me = _owner()
    approver = _approver()
    operator = (request.form.get("operator_label") or "").strip()
    new = request.form.get("new_password") or ""
    confirm = request.form.get("confirm_password") or ""
    problem = None
    if approver is None:
        problem = "مفيش حساب معتمد مراجعة في المنصة"
    elif not _password_ok(me):
        problem = "كلمة المرور غير صحيحة، ومفيش حاجة اتغيرت"
    elif not OPERATOR_PATTERN.fullmatch(operator):
        problem = "اكتب اسم الشخص اللي هيعتمد المراجعة (من 2 لـ 60 حرف)"
    elif len(new) < MIN_LENGTH or new != confirm:
        problem = f"كلمة مرور المعتمد لازم تكون {MIN_LENGTH} حرف على الأقل ومطابقة للتأكيد"
    if problem:
        flash(problem, "error")
        return redirect(url_for("owner.setup"))
    conn = db()
    with conn:
        record_approval(conn, actor=me, subject_type="permission_grant",
                        subject_id=f"enable:{approver['user_id']}", decision="approved",
                        acting_role="configuration")
        conn.execute("UPDATE users SET operator_label = ?, password_hash = ?, enabled = 1"
                     " WHERE user_id = ?", (operator, generate_password_hash(new), approver["user_id"]))
        conn.execute("UPDATE system_session SET state = 'revoked' WHERE user_id = ? AND state = 'active'",
                     (approver["user_id"],))
    flash(f"اتفعّل حساب معتمد المراجعة ({approver['user_id']}) باسم {operator}", "info")
    return redirect(url_for("owner.setup"))


@bp.post("/owner/review-approver/tender")
@state_change
@login_required
def assign_review_approver():
    me = _owner()
    approver = _approver()
    tender_id = (request.form.get("tender_id") or "").strip()
    conn = db()
    if approver is None or not approver["enabled"]:
        flash("فعّل حساب معتمد المراجعة الأول", "error")
        return redirect(url_for("owner.setup"))
    if not TENDER_PATTERN.fullmatch(tender_id) or not conn.execute(
            "SELECT 1 FROM tenders WHERE tender_id = ?", (tender_id,)).fetchone():
        abort(404)
    if not _password_ok(me):
        flash("كلمة المرور غير صحيحة، ومفيش حاجة اتغيرت", "error")
        return redirect(url_for("owner.setup"))
    if conn.execute("SELECT 1 FROM memberships WHERE user_id = ? AND tender_id = ? AND role = 'review_approver'",
                    (approver["user_id"], tender_id)).fetchone():
        flash("المعتمد معاه المنافسة دي بالفعل", "info")
        return redirect(url_for("owner.setup"))
    with conn:
        approval_id = record_approval(conn, actor=me, subject_type="permission_grant",
                                      subject_id=f"{tender_id}:{approver['user_id']}:review_approver",
                                      decision="approved", acting_role="membership_grant",
                                      tender_id=tender_id)
        conn.execute("INSERT INTO memberships (user_id, tender_id, role, owner_authorization_ref,"
                     " configured_by_user_id, granted_at, grant_approval_id)"
                     " VALUES (?, ?, 'review_approver', ?, ?, ?, ?)",
                     (approver["user_id"], tender_id, _ref(), me.user_id, utc_now(), approval_id))
    flash(f"المعتمد بقى يقدر يعتمد مراجعة {tender_id}", "info")
    return redirect(url_for("owner.setup"))
