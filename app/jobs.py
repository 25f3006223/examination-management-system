"""Authenticated API for asynchronous exports and job notifications."""

import os
from pathlib import Path

from flask import Blueprint, current_app, jsonify, send_file

from app.auth import csrf_protected, current_user, login_required
from app.models import UserNotification


jobs_bp = Blueprint("jobs", __name__, url_prefix="/api/jobs")


def _exports_directory():
    path = current_app.config.get("EXPORTS_DIR") or os.path.join(current_app.instance_path, "exports")
    os.makedirs(path, exist_ok=True)
    return path


@jobs_bp.get("/notifications")
@login_required
def list_notifications():
    user = current_user()
    notifications = UserNotification.query.filter_by(user_id=user.id).order_by(
        UserNotification.created_at.desc(), UserNotification.id.desc()
    ).limit(50).all()
    return jsonify(items=[{
        "id": item.id,
        "kind": item.kind,
        "title": item.title,
        "message": item.message,
        "created_at": item.created_at.isoformat(timespec="minutes"),
        "read": item.read_at is not None,
        "download_url": f"/api/jobs/notifications/{item.id}/download" if item.artifact_path else None,
    } for item in notifications])


@jobs_bp.post("/exports")
@login_required
@csrf_protected
def request_export():
    from flask import request

    data = request.get_json(silent=True) or {}
    export_kind = str(data.get("kind", "exam_history")).strip()
    if export_kind not in {"exam_history", "results"}:
        return jsonify(error="Choose an exam history or results export."), 400
    user = current_user()
    try:
        from app.tasks import export_exam_history

        task = export_exam_history.delay(user.id, user.role, export_kind)
    except Exception:
        return jsonify(error="The background worker is unavailable. Start Redis and a Celery worker, then try again."), 503
    return jsonify(message="Your CSV export has been queued.", task_id=task.id), 202


@jobs_bp.get("/notifications/<int:notification_id>/download")
@login_required
def download_notification_artifact(notification_id):
    user = current_user()
    item = UserNotification.query.filter_by(id=notification_id, user_id=user.id).first()
    if item is None or not item.artifact_path or not item.artifact_name:
        return jsonify(error="That file is not available."), 404
    root = Path(_exports_directory()).resolve()
    path = Path(item.artifact_path).resolve()
    if root not in path.parents or not path.is_file():
        return jsonify(error="That file is not available."), 404
    mimetype = "text/html" if path.suffix.lower() == ".html" else "text/csv"
    return send_file(path, as_attachment=True, download_name=item.artifact_name,
                     mimetype=mimetype, conditional=True)
