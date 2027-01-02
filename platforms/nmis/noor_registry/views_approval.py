"""Accept / reject a candidate tender and complete a missing field (T045, FR-006, FR-007).

Authorization always comes first (approver on this tender, through authz.authorize), then the
state rules. Each decision writes exactly one Approval through authz.record_approval, and the
whole change happens in one transaction.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from flask import Blueprint, flash, redirect, request, url_for

from .authz import AuthzError, authorize, record_approval
from .db import utc_now
from .registry import ACCEPT_REQUIRED_FIELDS, RegistryError, parse_time
from .security import login_required, state_change
from .views_common import check_tender_id, conflict, db, message, refused, user

bp = Blueprint("approval", __name__)

TEMPLATE_PATH = Path(__file__).resolve().parent / "task_template.json"
ACCEPT_DECISIONS = ("approved", "approved_with_reservation")
# One fixed statement per completable field (the keys equal ACCEPT_REQUIRED_FIELDS).
_COMPLETE_SQL = {
    "closing_at": "UPDATE tenders SET closing_at = ?, missing_fields = ? WHERE tender_id = ?",
}


def load_template() -> dict:
    """The single task template; a malformed file is an error, never an empty task list."""
    template = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
    tasks = template.get("tasks")
    if not template.get("template_id") or not isinstance(tasks, list) or not tasks:
        raise ValueError("task template is malformed")
    for task in tasks:
        if not (task.get("key") and task.get("title") and task.get("owner_role")
                and isinstance(task.get("due_offset_days"), int)):
            raise ValueError("task template is malformed")
    return template


def _candidate_row(conn, tender_id: str):
    row = conn.execute("SELECT * FROM tenders WHERE tender_id = ?", (tender_id,)).fetchone()
    if row["status"] != "candidate":
        raise RegistryError("not_candidate")
    return row


def _owner(conn, tender_id: str, role: str, approver_id: str) -> tuple[str, str, bool]:
    """(owner, recorded role, fallback?) — the first account holding ``role`` on this tender,
    else the approving account with its real role ``approver``, marked as a fallback."""
    row = conn.execute(
        "SELECT user_id FROM memberships WHERE tender_id = ? AND role = ? ORDER BY user_id",
        (tender_id, role)).fetchone()
    if row:
        return row["user_id"], role, False
    return approver_id, "approver", role != "approver"


def create_template_tasks(conn, tender, actor_id: str) -> int:
    """Create the template tasks of an accepted tender (caller owns the transaction)."""
    template = load_template()
    closing = parse_time(tender["closing_at"])
    for task in template["tasks"]:
        owner, role, fallback = _owner(conn, tender["tender_id"], task["owner_role"], actor_id)
        origin = f"template:{template['template_id']}:{task['key']}"
        conn.execute(
            "INSERT INTO tasks (task_id, tender_id, title, owner_user_id, owner_role, due_at,"
            " status, origin, synthetic) VALUES (?, ?, ?, ?, ?, ?, 'open', ?, 1)",
            ("TK-" + uuid.uuid4().hex[:16], tender["tender_id"], task["title"], owner, role,
             (closing + timedelta(days=task["due_offset_days"])).isoformat(),
             origin + (":fallback" if fallback else "")))
    return len(template["tasks"])


def _reservations() -> str | None:
    text = (request.form.get("reservations") or "").strip()
    return text or None


@bp.post("/tenders/<tender_id>/accept")
@state_change
@login_required
def accept(tender_id):
    check_tender_id(tender_id)
    decision = request.form.get("decision", "")
    if decision not in ACCEPT_DECISIONS:
        return message("قرار القبول غير صالح.", 400)
    conn = db()
    try:
        with conn:
            role = authorize(conn, user(), tender_id, "accept_tender")
            tender = _candidate_row(conn, tender_id)
            if json.loads(tender["missing_fields"] or "[]"):
                raise RegistryError("missing_fields")
            record_approval(conn, actor=user(), subject_type="tender", subject_id=tender_id,
                            decision=decision, acting_role=role, tender_id=tender_id,
                            reservations=_reservations())
            conn.execute("UPDATE tenders SET status = 'accepted' WHERE tender_id = ?",
                         (tender_id,))
            count = create_template_tasks(conn, tender, user().user_id)
    except AuthzError as exc:
        return refused(exc)
    except RegistryError as exc:
        return conflict(exc)
    flash(f"قُبلت المنافسة {tender_id} وأُنشئت {count} مهام من القالب.")
    return redirect(url_for("tenders.tender_page", tender_id=tender_id))


@bp.post("/tenders/<tender_id>/reject")
@state_change
@login_required
def reject(tender_id):
    check_tender_id(tender_id)
    conn = db()
    try:
        with conn:
            role = authorize(conn, user(), tender_id, "reject_tender")
            _candidate_row(conn, tender_id)
            record_approval(conn, actor=user(), subject_type="tender", subject_id=tender_id,
                            decision="rejected", acting_role=role, tender_id=tender_id,
                            reservations=_reservations())
            conn.execute("UPDATE tenders SET status = 'rejected' WHERE tender_id = ?",
                         (tender_id,))
    except AuthzError as exc:
        return refused(exc)
    except RegistryError as exc:
        return conflict(exc)
    flash(f"رُفضت المنافسة {tender_id}.")
    return redirect(url_for("tenders.tender_page", tender_id=tender_id))


@bp.post("/tenders/<tender_id>/complete-field")
@state_change
@login_required
def complete_field(tender_id):
    check_tender_id(tender_id)
    field = request.form.get("field", "")
    value = (request.form.get("value") or "").strip()
    conn = db()
    try:
        with conn:
            role = authorize(conn, user(), tender_id, "field_completion")
            if field not in ACCEPT_REQUIRED_FIELDS:
                return message("هذا الحقل لا يُستكمل من هنا.", 400)
            try:
                parse_time(value)
            except RegistryError:
                return message("الموعد يجب أن يكون تاريخًا ووقتًا بمنطقة زمنية.", 400)
            tender = conn.execute("SELECT * FROM tenders WHERE tender_id = ?",
                                  (tender_id,)).fetchone()
            missing = json.loads(tender["missing_fields"] or "[]")
            if field not in missing:
                raise RegistryError("not_missing")
            now = utc_now()
            conn.execute(_COMPLETE_SQL[field],
                         (value, json.dumps([f for f in missing if f != field]), tender_id))
            conn.execute(
                'INSERT INTO change_log (tender_id, field, "old", "new", source, actor_user_id,'
                ' "at", synthetic) VALUES (?, ?, ?, ?, \'manual\', ?, ?, 1)',
                (tender_id, field, tender[field], value, user().user_id, now))
            record_approval(conn, actor=user(), subject_type="field_completion",
                            subject_id=f"{tender_id}:{field}", decision="approved",
                            acting_role=role, tender_id=tender_id, reservations=_reservations())
    except AuthzError as exc:
        return refused(exc)
    except RegistryError as exc:
        return conflict(exc)
    flash(f"اكتمل الحقل في المنافسة {tender_id}، وسُجّل من أكمله.")
    return redirect(url_for("tenders.tender_page", tender_id=tender_id))


# --- 001 T088 / 003 FR-304: a JoUReady gap becomes a task only after two recorded decisions ---

GAP_FINDING_DECISIONS = frozenset({"approved", "approved_with_reservation", "rejected"})
GAP_STATE_AR = {"pending": "مقترحة", "finding_approved": "الحكم معتمد", "task_created": "صارت مهمة",
                "rejected": "مرفوضة"}


def _gap_row(conn, tender_id: str, report_id: str, finding_key: str):
    row = conn.execute(
        "SELECT * FROM gap_proposals WHERE tender_id = ? AND report_id = ? AND finding_key = ?",
        (tender_id, report_id, finding_key)).fetchone()
    if row is None:
        raise RegistryError("gap_not_found")
    return row


def approve_gap_finding(conn, actor, tender_id: str, report_id: str, finding_key: str,
                        decision: str, reservations: str | None = None) -> str:
    """First decision (review_approver): ``pending`` ⇒ ``finding_approved`` or ``rejected``."""
    if decision not in GAP_FINDING_DECISIONS:
        raise RegistryError("bad_decision")
    role = authorize(conn, actor, tender_id, "approve_finding")
    gap = _gap_row(conn, tender_id, report_id, finding_key)
    if gap["state"] != "pending":
        raise RegistryError("gap_not_pending")
    approval_id = record_approval(conn, actor=actor, subject_type="finding",
                                  subject_id=f"{report_id}:{finding_key}", decision=decision,
                                  acting_role=role, tender_id=tender_id, reservations=reservations)
    new_state = "rejected" if decision == "rejected" else "finding_approved"
    conn.execute("UPDATE gap_proposals SET state = ? WHERE report_id = ? AND finding_key = ?",
                 (new_state, report_id, finding_key))
    conn.execute("UPDATE findings SET approval_state = ? WHERE report_id = ? AND finding_key = ?",
                 (decision, report_id, finding_key))
    return approval_id


def create_gap_task(conn, actor, tender_id: str, report_id: str, finding_key: str,
                    decision: str = "approved", reservations: str | None = None) -> str | None:
    """Second decision (approver): ``finding_approved`` ⇒ ``task_created``.

    The task carries the finding key (``origin = gap:<key>``), the tender and the proposal
    version. A later review with the same finding key on the same tender links the task
    that already exists instead of creating a second one (001 FR-018/FR-019).
    Returns the task id, or ``None`` when the approver rejects.
    """
    if decision not in GAP_FINDING_DECISIONS:
        raise RegistryError("bad_decision")
    role = authorize(conn, actor, tender_id, "create_gap_task")
    gap = _gap_row(conn, tender_id, report_id, finding_key)
    if gap["state"] != "finding_approved":
        raise RegistryError("gap_finding_not_approved")
    record_approval(conn, actor=actor, subject_type="gap_task",
                    subject_id=f"{report_id}:{finding_key}", decision=decision,
                    acting_role=role, tender_id=tender_id, reservations=reservations)
    if decision == "rejected":
        conn.execute("UPDATE gap_proposals SET state = 'rejected' WHERE report_id = ? AND finding_key = ?",
                     (report_id, finding_key))
        return None
    existing = conn.execute(
        "SELECT task_id FROM tasks WHERE tender_id = ? AND origin = ?",
        (tender_id, f"gap:{finding_key}")).fetchone()
    if existing is not None:
        task_id = existing["task_id"]
    else:
        task_id = "TK-" + uuid.uuid4().hex[:16]
        conn.execute(
            "INSERT INTO tasks (task_id, tender_id, title, owner_user_id, owner_role, due_at, status,"
            " origin, proposal_version, synthetic) VALUES (?, ?, ?, NULL, 'approver', NULL, 'open', ?, ?, 1)",
            (task_id, tender_id, f"سد ثغرة {gap['criterion_id']}: {gap['summary']}"[:300],
             f"gap:{finding_key}", gap["proposal_version"]))
    conn.execute(
        "UPDATE gap_proposals SET state = 'task_created', task_id = ? WHERE report_id = ? AND finding_key = ?",
        (task_id, report_id, finding_key))
    return task_id


def _gap_view(action):
    def view(tender_id, report_id, finding_key):
        check_tender_id(tender_id)
        decision = request.form.get("decision", "approved")
        conn = db()
        try:
            with conn:
                action(conn, user(), tender_id, report_id, finding_key, decision, _reservations())
        except AuthzError as exc:
            return refused(exc)
        except RegistryError as exc:
            return conflict(exc)
        flash("سُجّل القرار على الثغرة.")
        return redirect(url_for("tenders.tender_page", tender_id=tender_id))
    view.__name__ = f"gap_{action.__name__}"
    return view


bp.add_url_rule("/tenders/<tender_id>/gaps/<report_id>/<finding_key>/finding", "gap_finding",
                state_change(login_required(_gap_view(approve_gap_finding))), methods=["POST"])
bp.add_url_rule("/tenders/<tender_id>/gaps/<report_id>/<finding_key>/task", "gap_task",
                state_change(login_required(_gap_view(create_gap_task))), methods=["POST"])


# ---------------------------------------------------------------- team tasks (stage 3)

def task_rights(conn, tender_id: str) -> dict:
    """What the signed-in account may do with this tender's tasks: plan (approver) or tick its own."""
    try:
        authorize(conn, user(), tender_id, "update_tender")
        plan = True
    except AuthzError:
        plan = False
    me = user()
    return {"plan": plan, "me": me.user_id if me else None}


def _due(closing_at, days_before: int) -> str | None:
    """A due date ``days_before`` the closing, never earlier than tomorrow (a task due yesterday helps no one)."""
    try:
        closing = parse_time(closing_at)
    except (TypeError, ValueError, RegistryError):
        return None
    floor = datetime.now(UTC) + timedelta(days=1)
    return max(closing - timedelta(days=days_before), min(closing, floor)).isoformat()


def tasks_from_pack(conn, tender, board: list[dict], approver_id: str) -> int:
    """Turn the closing board into team tasks (caller owns the transaction).

    Each item becomes one task keyed by its text (``origin = pack:<hash>``), so running it again after
    the board changes adds only the new items. Blocking items (prio 1) go to the approver a week before
    closing; the rest to a member four days before.
    """
    added = 0
    for item in board:
        key = hashlib.sha256(item["what"].encode("utf-8")).hexdigest()[:16]
        origin = f"pack:{key}"
        if conn.execute("SELECT 1 FROM tasks WHERE tender_id = ? AND origin LIKE ?",
                        (tender["tender_id"], origin + "%")).fetchone():
            continue
        role = "approver" if item["prio"] == 1 else "member"
        owner, role, fallback = _owner(conn, tender["tender_id"], role, approver_id)
        conn.execute(
            "INSERT INTO tasks (task_id, tender_id, title, owner_user_id, owner_role, due_at,"
            " status, origin, synthetic) VALUES (?, ?, ?, ?, ?, ?, 'open', ?, 1)",
            ("TK-" + uuid.uuid4().hex[:16], tender["tender_id"],
             f"{item['what']}: {item['next']}"[:300], owner, role,
             _due(tender["closing_at"], 7 if item["prio"] == 1 else 4),
             origin + (":fallback" if fallback else "")))
        added += 1
    return added


@bp.post("/tenders/<tender_id>/tasks/from-pack")
@state_change
@login_required
def tasks_from_pack_view(tender_id):
    from .views_knowledge import pack_for
    check_tender_id(tender_id)
    conn = db()
    try:
        authorize(conn, user(), tender_id, "update_tender")
        tender = conn.execute("SELECT * FROM tenders WHERE tender_id = ?", (tender_id,)).fetchone()
        board = pack_for(tender_id, tender)["board"]
        with conn:
            added = tasks_from_pack(conn, tender, board, user().user_id)
    except AuthzError as exc:
        return refused(exc)
    flash(f"اتضافت {added} مهمة من حزمة الإغلاق." if added else "كل بنود حزمة الإغلاق عندها مهام بالفعل.")
    return redirect(url_for("tenders.tender_page", tender_id=tender_id) + "#tasks-h")


@bp.post("/tenders/<tender_id>/tasks/<task_id>/status")
@state_change
@login_required
def task_status(tender_id, task_id):
    """Tick a task done or open it again: its owner, or the tender's approver."""
    check_tender_id(tender_id)
    status = request.form.get("status", "")
    if status not in ("open", "done"):
        return message("حالة المهمة غير صالحة.", 400)
    conn = db()
    try:
        try:
            authorize(conn, user(), tender_id, "update_tender")
        except AuthzError:
            authorize(conn, user(), tender_id, "update_own_task", task_id=task_id)
        with conn:
            done = conn.execute("UPDATE tasks SET status = ? WHERE task_id = ? AND tender_id = ?",
                                (status, task_id, tender_id)).rowcount
    except AuthzError as exc:
        return refused(exc)
    if not done:
        return message("المهمة مش موجودة في المنافسة دي.", 404)
    return redirect(url_for("tenders.tender_page", tender_id=tender_id) + "#tasks-h")


@bp.post("/tenders/<tender_id>/tasks/<task_id>/assign")
@state_change
@login_required
def task_assign(tender_id, task_id):
    """The approver hands a task to one of the tender's members."""
    check_tender_id(tender_id)
    owner = request.form.get("owner_user_id", "")
    conn = db()
    try:
        authorize(conn, user(), tender_id, "update_tender")
        member = conn.execute(
            "SELECT role FROM memberships WHERE tender_id = ? AND user_id = ? AND role != 'viewer'"
            " ORDER BY role LIMIT 1", (tender_id, owner)).fetchone()
        if member is None:
            return message("الشخص ده مش عضو في فريق المنافسة.", 400)
        with conn:
            done = conn.execute(
                "UPDATE tasks SET owner_user_id = ?, owner_role = ?, origin = replace(origin, ':fallback', '')"
                " WHERE task_id = ? AND tender_id = ?", (owner, member["role"], task_id, tender_id)).rowcount
    except AuthzError as exc:
        return refused(exc)
    if not done:
        return message("المهمة مش موجودة في المنافسة دي.", 404)
    flash("اتسلّمت المهمة.")
    return redirect(url_for("tenders.tender_page", tender_id=tender_id) + "#tasks-h")
