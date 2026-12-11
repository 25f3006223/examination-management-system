"""Prepare the existing Portal Project Viva for a student booking demo.

This is safe to rerun: it preserves existing records and only adds enough
future slots to provide three available examples. No accounts or passwords are
created by this script.
"""

from datetime import datetime, timedelta

from sqlalchemy import func

from app import create_app, db
from app.models import (
    Booking,
    Examination,
    ExaminationHistory,
    ExaminationSlot,
    ExaminerAssignment,
    User,
)


DEMO_EXAM_NAME = "Portal Project Viva"
TARGET_AVAILABLE_SLOTS = 3


def _available_future_slots(exam_id, now):
    slots = db.session.scalars(
        db.select(ExaminationSlot).where(
            ExaminationSlot.examination_id == exam_id,
            ExaminationSlot.status == "available",
            ExaminationSlot.starts_at > now,
        )
    ).all()
    return [
        slot for slot in slots
        if slot.capacity > (db.session.scalar(
            db.select(func.count(Booking.id)).where(
                Booking.slot_id == slot.id,
                Booking.status == "booked",
            )
        ) or 0)
    ]


def _examiner_for(exam):
    existing_slot = db.session.scalar(
        db.select(ExaminationSlot)
        .where(ExaminationSlot.examination_id == exam.id)
        .order_by(ExaminationSlot.starts_at)
    )
    if existing_slot:
        return existing_slot.examiner_id
    assignment = db.session.scalar(
        db.select(ExaminerAssignment)
        .where(ExaminerAssignment.examination_id == exam.id)
        .order_by(ExaminerAssignment.assigned_at)
    )
    return assignment.examiner_id if assignment else None


def _has_overlap(examiner_id, starts_at, ends_at):
    return db.session.scalar(
        db.select(ExaminationSlot.id).where(
            ExaminationSlot.examiner_id == examiner_id,
            ExaminationSlot.status.notin_(["cancelled", "completed"]),
            ExaminationSlot.starts_at < ends_at,
            ExaminationSlot.ends_at > starts_at,
        ).limit(1)
    ) is not None


def main():
    app = create_app()
    with app.app_context():
        exam = db.session.scalar(
            db.select(Examination).where(Examination.name == DEMO_EXAM_NAME)
        )
        if exam is None:
            raise SystemExit(
                f"Could not find '{DEMO_EXAM_NAME}'. Create the demo examination first."
            )
        examiner_id = _examiner_for(exam)
        if examiner_id is None:
            raise SystemExit(
                "Assign an examiner to the demo examination before preparing slots."
            )

        now = datetime.now().astimezone().replace(tzinfo=None, second=0, microsecond=0)
        slots = _available_future_slots(exam.id, now)
        added = 0
        for day_offset in range(1, 15):
            if len(slots) >= TARGET_AVAILABLE_SLOTS:
                break
            starts_at = (now + timedelta(days=day_offset)).replace(
                hour=14, minute=0, second=0, microsecond=0
            )
            ends_at = starts_at + timedelta(minutes=30)
            if _has_overlap(examiner_id, starts_at, ends_at):
                continue
            slot = ExaminationSlot(
                examination_id=exam.id,
                examiner_id=examiner_id,
                starts_at=starts_at,
                ends_at=ends_at,
                capacity=5,
                available_seats=5,
                status="available",
            )
            db.session.add(slot)
            db.session.flush()
            slots.append(slot)
            added += 1

        if len(slots) < TARGET_AVAILABLE_SLOTS:
            raise SystemExit(
                "Could not prepare three future slots without overlapping the examiner's schedule."
            )

        previous_status = exam.status
        exam.slot_creation_start = now - timedelta(days=7)
        exam.slot_creation_end = now - timedelta(minutes=2)
        exam.booking_start = now - timedelta(minutes=1)
        exam.booking_end = now + timedelta(days=14)
        exam.status = "booking_open"
        if previous_status != exam.status:
            admin = db.session.scalar(
                db.select(User).where(User.role == "admin").order_by(User.id)
            )
            db.session.add(ExaminationHistory(
                examination_id=exam.id,
                actor_user_id=admin.id if admin else None,
                action="status_changed",
                from_status=previous_status,
                to_status=exam.status,
                details="Opened booking for the local video demonstration.",
            ))
        db.session.commit()

        print(f"Prepared '{exam.name}' for the student booking demonstration.")
        print(f"Available future demo slots: {len(_available_future_slots(exam.id, now))}")
        print(f"New demo slots added: {added}")
        print(f"Booking closes: {exam.booking_end:%d %b %Y, %H:%M}")


if __name__ == "__main__":
    main()
