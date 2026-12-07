"""Background jobs for reminders, monthly reports, and CSV exports."""

import csv
import html
import json
import os
import smtplib
import uuid
from datetime import date, datetime, time, timedelta
from email.message import EmailMessage

from sqlalchemy import distinct, func

from app import db
from app.celery_app import celery_app, exports_directory, flask_app
from app.models import (
    Booking,
    Evaluation,
    Examination,
    ExaminationSlot,
    ExamReminder,
    User,
    UserNotification,
)


def _now_local():
    return datetime.now().astimezone().replace(tzinfo=None)


def _deliver_email(recipient, subject, body):
    host = flask_app.config.get("SMTP_HOST")
    sender = flask_app.config.get("SMTP_FROM")
    if not host or not sender:
        return False
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)
    port = flask_app.config["SMTP_PORT"]
    if flask_app.config["SMTP_USE_SSL"]:
        with smtplib.SMTP_SSL(host, port, timeout=20) as server:
            username = flask_app.config.get("SMTP_USERNAME")
            if username:
                server.login(username, flask_app.config.get("SMTP_PASSWORD", ""))
            server.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=20) as server:
            server.ehlo()
            if flask_app.config["SMTP_USE_TLS"]:
                server.starttls()
                server.ehlo()
            username = flask_app.config.get("SMTP_USERNAME")
            if username:
                server.login(username, flask_app.config.get("SMTP_PASSWORD", ""))
            server.send_message(message)
    return True


@celery_app.task(name="app.tasks.send_exam_reminders")
def send_exam_reminders():
    """Email active students about booked examinations in the next 24 hours."""
    if not flask_app.config.get("SMTP_HOST") or not flask_app.config.get("SMTP_FROM"):
        return {"sent": 0, "skipped": "SMTP is not configured."}

    now = _now_local()
    tomorrow = now + timedelta(hours=24)
    bookings = db.session.scalars(
        db.select(Booking)
        .join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .join(User, Booking.student_id == User.id)
        .where(
            Booking.status == "booked",
            User.is_active.is_(True),
            ExaminationSlot.starts_at > now,
            ExaminationSlot.starts_at <= tomorrow,
        )
        .order_by(ExaminationSlot.starts_at)
    ).all()
    sent = 0
    failed = 0
    today = now.date()
    for booking in bookings:
        already_sent = db.session.scalar(
            db.select(ExamReminder.id).where(
                ExamReminder.booking_id == booking.id,
                ExamReminder.reminder_date == today,
            )
        )
        if already_sent:
            continue
        slot = booking.slot
        exam = booking.examination
        body = (
            f"Hello {booking.student.full_name},\n\n"
            f"Reminder: {exam.name} ({exam.course.code}) is scheduled for "
            f"{slot.starts_at.astimezone().strftime('%A, %d %B %Y at %I:%M %p')}.\n"
            f"Examiner: {slot.examiner.user.full_name}\n"
            f"Booking reference: {booking.id}\n"
            + (f"Meeting link: {slot.meeting_link}\n" if slot.meeting_link else "")
            + "\nSign in to the Examination Portal for your schedule."
        )
        try:
            if _deliver_email(booking.student.email, f"Exam reminder: {exam.name}", body):
                db.session.add(ExamReminder(booking_id=booking.id, reminder_date=today))
                db.session.commit()
                sent += 1
        except Exception:
            db.session.rollback()
            failed += 1
    return {"sent": sent, "failed": failed}


def _notify(user_id, kind, title, message, artifact_path=None, artifact_name=None):
    db.session.add(UserNotification(
        user_id=user_id,
        kind=kind,
        title=title,
        message=message,
        artifact_path=artifact_path,
        artifact_name=artifact_name,
    ))
    db.session.commit()


def _bookings_for_export(user_id, role):
    query = db.select(Booking).order_by(Booking.booked_at, Booking.id)
    if role == "student":
        query = query.where(Booking.student_id == user_id)
    elif role == "examiner":
        query = query.join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id).where(
            ExaminationSlot.examiner_id == user_id
        )
    return db.session.scalars(query).all()


@celery_app.task(name="app.tasks.export_exam_history")
def export_exam_history(user_id, role, export_kind="exam_history"):
    """Create a role-scoped CSV and notify its requester when it is ready."""
    user = db.session.get(User, user_id)
    if user is None or not user.is_active or user.role != role:
        return {"status": "skipped", "reason": "The requesting account is unavailable."}
    bookings = _bookings_for_export(user_id, role)
    filename = f"{export_kind}-{user_id}-{uuid.uuid4().hex}.csv"
    path = os.path.join(exports_directory(), filename)
    row_count = 0
    with open(path, "w", encoding="utf-8-sig", newline="") as output:
        writer = csv.writer(output)
        writer.writerow([
            "record_type", "booking_id", "student_name", "student_email",
            "course_code", "examination", "slot_starts_at", "examiner",
            "booking_status", "evaluation_status", "total_marks", "remarks",
            "rubric_scores", "event_action", "from_status", "to_status",
            "event_actor", "event_details", "event_date", "event_from_slot_id",
            "event_to_slot_id",
        ])
        for booking in bookings:
            evaluation = booking.evaluation
            can_view_result = role != "student" or (
                evaluation is not None and evaluation.status == "published"
            )
            result_status = evaluation.status if evaluation else "pending"
            marks = evaluation.total_marks if evaluation and can_view_result else ""
            remarks = evaluation.remarks if evaluation and can_view_result else ""
            rubric_scores = json.dumps([{
                "criterion": score.criterion_name,
                "maximum_marks": float(score.maximum_marks),
                "marks": float(score.marks) if can_view_result else None,
                "remarks": score.remarks if can_view_result else "",
            } for score in evaluation.scores] if evaluation and can_view_result else [],
                ensure_ascii=False, separators=(",", ":"))
            events = booking.history
            common = [
                booking.id,
                booking.student.full_name,
                booking.student.email,
                booking.examination.course.code,
                booking.examination.name,
                booking.slot.starts_at.isoformat(timespec="minutes"),
                booking.slot.examiner.user.full_name,
                booking.status,
                result_status,
                marks,
                remarks or "",
                rubric_scores,
            ]
            if events:
                for event in events:
                    writer.writerow([
                        "activity", *common,
                        event.action,
                        event.from_status or "",
                        event.to_status or "",
                        event.actor.full_name if event.actor else "System",
                        event.details or "",
                        event.created_at.isoformat(timespec="minutes"),
                        event.from_slot_id or "",
                        event.to_slot_id or "",
                    ])
                    row_count += 1
            else:
                writer.writerow(["booking", *common, "", "", "", "", "", "", "", ""])
                row_count += 1
    _notify(
        user.id,
        "export",
        "CSV export is ready",
        f"Your {export_kind.replace('_', ' ')} export is ready ({row_count} rows).",
        artifact_path=path,
        artifact_name=filename,
    )
    return {"status": "ready", "rows": row_count, "filename": filename}


@celery_app.task(name="app.tasks.generate_monthly_report")
def generate_monthly_report():
    """Generate and notify admins of an HTML report for the previous month."""
    now = _now_local()
    current_month = date(now.year, now.month, 1)
    previous_month_end = current_month
    previous_month_start = date(
        current_month.year - (1 if current_month.month == 1 else 0),
        12 if current_month.month == 1 else current_month.month - 1,
        1,
    )
    start_at = datetime.combine(previous_month_start, time.min)
    end_at = datetime.combine(previous_month_end, time.min)
    conducted = db.session.scalar(
        db.select(func.count(distinct(Booking.examination_id)))
        .join(Evaluation, Evaluation.booking_id == Booking.id)
        .where(Evaluation.evaluated_at >= start_at, Evaluation.evaluated_at < end_at)
    ) or 0
    participants = db.session.scalar(
        db.select(func.count(distinct(Booking.student_id)))
        .join(Evaluation, Evaluation.booking_id == Booking.id)
        .where(Evaluation.evaluated_at >= start_at, Evaluation.evaluated_at < end_at)
    ) or 0
    examiner_count = db.session.scalar(
        db.select(func.count(distinct(Evaluation.examiner_id)))
        .where(Evaluation.evaluated_at >= start_at, Evaluation.evaluated_at < end_at)
    ) or 0
    rows = db.session.execute(
        db.select(
            Examination.name,
            func.count(distinct(Booking.student_id)).label("participants"),
            func.count(distinct(Evaluation.examiner_id)).label("examiners"),
        )
        .join(Booking, Booking.examination_id == Examination.id)
        .join(Evaluation, Evaluation.booking_id == Booking.id)
        .where(Evaluation.evaluated_at >= start_at, Evaluation.evaluated_at < end_at)
        .group_by(Examination.id)
        .order_by(Examination.name)
    ).all()
    month_label = previous_month_start.strftime("%B %Y")
    report_rows = "".join(
        "<tr><td>" + html.escape(row.name) + "</td><td>" + str(row.participants)
        + "</td><td>" + str(row.examiners) + "</td></tr>"
        for row in rows
    ) or '<tr><td colspan="3">No examinations were completed in this period.</td></tr>'
    report = f"""<!doctype html><html lang="en"><meta charset="utf-8"><title>Monthly exam report · {html.escape(month_label)}</title>
<style>body{{font:16px system-ui,sans-serif;max-width:900px;margin:40px auto;padding:0 20px;color:#19243a}}table{{border-collapse:collapse;width:100%}}th,td{{text-align:left;padding:10px;border-bottom:1px solid #dce3ee}}th{{background:#f2f5fa}}.metrics{{display:flex;gap:24px;flex-wrap:wrap}}.metric{{padding:16px 20px;background:#f2f5fa;border-radius:12px}}</style>
<h1>Monthly Examination Report</h1><p>Reporting period: {html.escape(month_label)}</p><div class="metrics"><div class="metric"><b>{conducted}</b><br>Exams conducted</div><div class="metric"><b>{participants}</b><br>Participants</div><div class="metric"><b>{examiner_count}</b><br>Examiners involved</div></div>
<h2>Examination details</h2><table><thead><tr><th>Examination</th><th>Participants</th><th>Examiners</th></tr></thead><tbody>{report_rows}</tbody></table></html>"""
    filename = f"monthly-examination-report-{previous_month_start:%Y-%m}-{uuid.uuid4().hex}.html"
    path = os.path.join(exports_directory(), filename)
    with open(path, "w", encoding="utf-8") as output:
        output.write(report)
    admins = db.session.scalars(
        db.select(User).where(User.role == "admin", User.is_active.is_(True))
    ).all()
    for admin in admins:
        _notify(
            admin.id,
            "monthly_report",
            f"Monthly report is ready: {month_label}",
            f"The report includes {conducted} completed examinations, {participants} participants, and {examiner_count} examiners.",
            artifact_path=path,
            artifact_name=filename,
        )
    return {"status": "ready", "period": month_label, "admins_notified": len(admins)}
