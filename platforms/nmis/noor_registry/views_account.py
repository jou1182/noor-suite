"""The signed-in user changes their own password (owner request, 2026-12-30).

The current password is required, the new one must be at least MIN_LENGTH characters and
differ from it, and every other open session of that user is ended. The generated
first-run passwords stay valid only until the owner replaces them here.
"""

from __future__ import annotations

from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from . import sso
from .security import login_required, state_change
from .views_common import db, user

bp = Blueprint("account", __name__)

MIN_LENGTH = 12
MAX_LENGTH = 256


def _problem(current: str, new: str, confirm: str, stored_hash: str) -> str | None:
    if not current or not check_password_hash(stored_hash, current):
        return "كلمة المرور الحالية غير صحيحة"
    if len(new) < MIN_LENGTH:
        return f"كلمة المرور الجديدة لازم تكون {MIN_LENGTH} حرف على الأقل"
    if len(new) > MAX_LENGTH:
        return "كلمة المرور الجديدة أطول من المسموح"
    if new != confirm:
        return "تأكيد كلمة المرور مش مطابق"
    if new == current:
        return "كلمة المرور الجديدة لازم تختلف عن الحالية"
    return None


@bp.get("/account/password")
@login_required
def password_form():
    return render_template("account/password.html", min_length=MIN_LENGTH)


@bp.post("/account/password")
@state_change
@login_required
def change_password():
    me = user()
    conn = db()
    row = conn.execute("SELECT password_hash FROM users WHERE user_id = ?", (me.user_id,)).fetchone()
    problem = _problem(request.form.get("current_password") or "",
                       request.form.get("new_password") or "",
                       request.form.get("confirm_password") or "",
                       row["password_hash"] if row else "")
    if problem:
        flash(problem, "error")
        return redirect(url_for("account.password_form"))
    current_sid = g.system_session["sid_hash"]
    with conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE user_id = ?",
                     (generate_password_hash(request.form["new_password"]), me.user_id))
        others = [r["sid_hash"] for r in conn.execute(
            "SELECT sid_hash FROM system_session WHERE user_id = ? AND state = 'active' AND sid_hash != ?",
            (me.user_id, current_sid))]
    for sid_hash in others:
        sso.revoke(conn, sid_hash, "revoked")
    flash("اتغيرت كلمة المرور، وأي جلسة تانية مفتوحة بحسابك اتقفلت", "info")
    return redirect(url_for("home"))
