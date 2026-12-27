"""Admin interface for club mismatch resolution."""

from functools import wraps
from flask import Blueprint, abort, current_app, request, render_template, jsonify
from flask_babel import _

from app.extensions import db
from app.models import Registration, Event, Club

club_mismatch_bp = Blueprint("club_mismatch_admin", __name__)


def _require_admin_key(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        expected = current_app.config.get("ADMIN_KEY")
        provided = request.args.get("key") or request.headers.get("X-Admin-Key")
        if not expected or provided != expected:
            abort(403)
        return func(*args, **kwargs)
    return wrapper


@club_mismatch_bp.get("/admin/club-mismatch")
@_require_admin_key
def admin_club_mismatch_list():
    """List all registrations with unacknowledged club mismatches."""
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", 25, type=int)
    status_filter = request.args.get("status", "unacknowledged")  # "unacknowledged" or "all"

    query = db.select(Registration).filter(
        Registration.club_mismatch_acknowledged == False
    )

    if status_filter == "all":
        query = db.select(Registration)

    total = db.session.execute(
        db.select(db.func.count()).select_from(Registration).filter(
            Registration.club_mismatch_acknowledged == False
        )
    ).scalar()

    paginated = db.session.execute(
        query.order_by(Registration.created_at.desc()).limit(per_page).offset((page - 1) * per_page)
    ).scalars().all()

    return render_template(
        "admin/club_mismatch_list.html",
        registrations=paginated,
        page=page,
        per_page=per_page,
        total=total,
        pages=(total + per_page - 1) // per_page,
        status_filter=status_filter,
    )


@club_mismatch_bp.post("/admin/club-mismatch/<int:reg_id>/acknowledge")
@_require_admin_key
def admin_acknowledge_mismatch(reg_id):
    """Mark a club mismatch as acknowledged."""
    reg = db.session.get(Registration, reg_id)
    if not reg:
        return jsonify({"error": "Registration not found"}), 404

    reg.club_mismatch_acknowledged = True
    db.session.commit()

    return jsonify({"ok": True, "message": "Mismatch acknowledged"})
