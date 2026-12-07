"""Student profile, examination discovery, booking, and result APIs."""

from datetime import datetime
from functools import wraps

from flask import Blueprint, jsonify, request
from sqlalchemy import case, func, or_, update

from app import db
from app.auth import csrf_protected, current_user, roles_required
from app.models import (
    Booking,
    BookingHistory,
    Course,
    Evaluation,
    Examination,
    ExaminationSlot,
    User,
)

student_bp = Blueprint("student", __name__, url_prefix="/api/student")
student_role = roles_required("student")


def _active_student(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = current_user()
        if user is None or user.role != "student" or not user.is_active:
            return jsonify(error="An active student account is required."), 403
        return view(user, *args, **kwargs)

    return wrapped


def _error(message, status=400):
    return jsonify(error=message), status


def _data():
    return request.get_json(silent=True) or {}


def _now_local():
    return datetime.now().astimezone().replace(tzinfo=None)


def _iso(value):
    return value.isoformat(timespec="minutes") if value else None


def _booking_window_open(exam, now):
    return bool(
        exam.status == "booking_open"
        and exam.booking_start
        and exam.booking_end
        and exam.booking_start <= now <= exam.booking_end
    )


def _booked_count(slot_id):
    return db.session.scalar(
        db.select(func.count(Booking.id)).where(
            Booking.slot_id == slot_id,
            Booking.status == "booked",
        )
    ) or 0


def _slot_payload(slot):
    booked = _booked_count(slot.id)
    return {
        "id": slot.id,
        "examination_id": slot.examination_id,
        "examiner_name": slot.examiner.user.full_name,
        "starts_at": _iso(slot.starts_at),
        "ends_at": _iso(slot.ends_at),
        "available_seats": max(slot.capacity - booked, 0),
        "capacity": slot.capacity,
        "status": "full" if booked >= slot.capacity else slot.status,
        "meeting_link": slot.meeting_link or "",
    }


def _evaluation_payload(evaluation):
    if evaluation is None or evaluation.status != "published":
        return None
    return {
        "total_marks": float(evaluation.total_marks) if evaluation.total_marks is not None else None,
        "remarks": evaluation.remarks or "",
        "evaluated_at": _iso(evaluation.evaluated_at),
        "scores": [{
            "criterion_name": score.criterion_name,
            "maximum_marks": float(score.maximum_marks),
            "marks": float(score.marks),
            "remarks": score.remarks or "",
        } for score in evaluation.scores],
    }


def _booking_payload(booking):
    slot = booking.slot
    exam = booking.examination
    published = booking.evaluation is not None and booking.evaluation.status == "published"
    return {
        "id": booking.id,
        "student_id": booking.student_id,
        "examination_id": exam.id,
        "examination_name": exam.name,
        "exam_type": exam.exam_type,
        "course_id": exam.course_id,
        "course_code": exam.course.code,
        "course_name": exam.course.name,
        "slot_id": slot.id,
        "starts_at": _iso(slot.starts_at),
        "ends_at": _iso(slot.ends_at),
        "booking_deadline": _iso(exam.booking_end),
        "examiner_name": slot.examiner.user.full_name,
        "meeting_link": slot.meeting_link or "",
        "booked_at": _iso(booking.booked_at),
        "status": booking.status,
        "result_published": published,
        "evaluation": _evaluation_payload(booking.evaluation) if published else None,
        "history": [{
            "action": item.action,
            "from_status": item.from_status,
            "to_status": item.to_status,
            "from_slot_id": item.from_slot_id,
            "to_slot_id": item.to_slot_id,
            "from_slot_starts_at": _iso(item.from_slot.starts_at) if item.from_slot else None,
            "to_slot_starts_at": _iso(item.to_slot.starts_at) if item.to_slot else None,
            "actor_name": item.actor.full_name if item.actor else "System",
            "details": item.details or "",
            "changed_at": _iso(item.created_at),
        } for item in booking.history],
    }


def _profile_payload(student):
    return {
        "id": student.id,
        "full_name": student.full_name,
        "email": student.email,
        "phone": student.phone or "",
    }


def _exam_payload(exam, student_id, now):
    slots = db.session.scalars(
        db.select(ExaminationSlot).where(
            ExaminationSlot.examination_id == exam.id,
            ExaminationSlot.status == "available",
            ExaminationSlot.starts_at > now,
        ).order_by(ExaminationSlot.starts_at)
    ).all()
    available_slots = [slot for slot in slots if slot.capacity - _booked_count(slot.id) > 0]
    existing_booking = db.session.scalar(
        db.select(Booking).where(
            Booking.student_id == student_id,
            Booking.examination_id == exam.id,
        )
    )
    return {
        "id": exam.id,
        "course_id": exam.course_id,
        "course_code": exam.course.code,
        "course_name": exam.course.name,
        "name": exam.name,
        "exam_type": exam.exam_type,
        "duration_minutes": exam.duration_minutes,
        "maximum_marks": float(exam.maximum_marks),
        "instructions": exam.instructions or "",
        "status": exam.status,
        "booking_start": _iso(exam.booking_start),
        "booking_end": _iso(exam.booking_end),
        "booking_window_open": _booking_window_open(exam, now),
        "available_slot_count": len(available_slots),
        "existing_booking_status": existing_booking.status if existing_booking else None,
        "existing_booking_id": existing_booking.id if existing_booking else None,
    }


@student_bp.get("/profile")
@student_role
@_active_student
def get_profile(student):
    return jsonify(profile=_profile_payload(student))


@student_bp.patch("/profile")
@student_role
@_active_student
@csrf_protected
def update_profile(student):
    data = _data()
    if "full_name" in data:
        name = str(data.get("full_name", "")).strip()
        if not name or len(name) > 160:
            return _error("Name is required and must be 160 characters or fewer.")
        student.full_name = name
    if "phone" in data:
        phone = str(data.get("phone", "")).strip()
        if len(phone) > 40:
            return _error("Phone must be 40 characters or fewer.")
        student.phone = phone or None
    db.session.commit()
    return jsonify(profile=_profile_payload(student))


@student_bp.get("/examinations")
@student_role
@_active_student
def list_examinations(student):
    query = db.select(Examination).join(Course).where(
        Examination.status == "booking_open",
        Course.status == "active",
    )
    search = str(request.args.get("q", "")).strip()
    if search:
        pattern = f"%{search}%"
        query = query.where(or_(
            Examination.name.ilike(pattern),
            Examination.exam_type.ilike(pattern),
            Course.code.ilike(pattern),
            Course.name.ilike(pattern),
        ))
    course_id = request.args.get("course_id", type=int)
    if course_id:
        query = query.where(Examination.course_id == course_id)
    exam_type = str(request.args.get("exam_type", "")).strip()
    if exam_type:
        query = query.where(Examination.exam_type == exam_type)
    exams = db.session.scalars(query.order_by(Examination.booking_start, Course.code)).all()
    now = _now_local()
    return jsonify(items=[_exam_payload(exam, student.id, now) for exam in exams])


@student_bp.get("/examinations/<int:exam_id>/slots")
@student_role
@_active_student
def list_available_slots(student, exam_id):
    exam = db.session.get(Examination, exam_id)
    if exam is None or exam.course.status != "active":
        return _error("Examination not found.", 404)
    now = _now_local()
    slots = db.session.scalars(
        db.select(ExaminationSlot).where(
            ExaminationSlot.examination_id == exam.id,
            ExaminationSlot.status == "available",
            ExaminationSlot.starts_at > now,
        ).order_by(ExaminationSlot.starts_at)
    ).all() if _booking_window_open(exam, now) else []
    items = [slot_payload for slot in slots
             if (slot_payload := _slot_payload(slot))["available_seats"] > 0]
    existing = db.session.scalar(
        db.select(Booking).where(
            Booking.student_id == student.id,
            Booking.examination_id == exam.id,
        )
    )
    return jsonify(
        booking_window_open=_booking_window_open(exam, now),
        existing_booking_status=existing.status if existing else None,
        items=items,
    )


@student_bp.post("/bookings")
@student_role
@_active_student
@csrf_protected
def create_booking(student):
    data = _data()
    try:
        slot_id = int(data.get("slot_id"))
    except (TypeError, ValueError):
        return _error("Choose an examination slot.")
    if slot_id < 1:
        return _error("Choose an examination slot.")
    slot = db.session.get(ExaminationSlot, slot_id)
    if slot is None:
        return _error("Examination slot not found.", 404)
    exam = slot.examination
    now = _now_local()
    if exam.course.status != "active" or not _booking_window_open(exam, now):
        return _error("Student booking is not open for this examination.", 409)
    if slot.status != "available" or slot.starts_at <= now:
        return _error("This slot is no longer available.", 409)

    existing = db.session.scalar(
        db.select(Booking).where(
            Booking.student_id == student.id,
            Booking.examination_id == exam.id,
        )
    )
    if existing and existing.status == "booked":
        return _error("You already have a booking for this examination.", 409)
    if existing and existing.status == "completed":
        return _error("This examination is already in your completed history.", 409)

    booked = _booked_count(slot.id)
    remaining = slot.capacity - booked
    if remaining <= 0:
        slot.available_seats = 0
        slot.status = "full"
        db.session.commit()
        return _error("This slot is full. Choose another available slot.", 409)

    claimed = db.session.execute(
        update(ExaminationSlot)
        .where(
            ExaminationSlot.id == slot.id,
            ExaminationSlot.status == "available",
            ExaminationSlot.available_seats > 0,
        )
        .values(
            available_seats=ExaminationSlot.available_seats - 1,
            status=case(
                (ExaminationSlot.available_seats <= 1, "full"),
                else_="available",
            ),
        )
    )
    if claimed.rowcount != 1:
        db.session.rollback()
        return _error("This slot was just taken or is no longer available. Refresh and choose another.", 409)

    if existing is not None:
        prior_status = existing.status
        prior_slot_id = existing.slot_id
        existing.slot_id = slot.id
        existing.status = "booked"
        existing.booked_at = now
        booking = existing
        action = "rebooked"
        from_status = prior_status
        from_slot_id = prior_slot_id
        response_status = 200
    else:
        booking = Booking(
            student_id=student.id,
            slot_id=slot.id,
            examination_id=exam.id,
            booked_at=now,
            status="booked",
        )
        db.session.add(booking)
        action = "booked"
        from_status = None
        from_slot_id = None
        response_status = 201
    db.session.flush()
    db.session.add(BookingHistory(
        booking_id=booking.id,
        actor_user_id=student.id,
        action=action,
        from_status=from_status,
        to_status="booked",
        from_slot_id=from_slot_id,
        to_slot_id=slot.id,
        details="Student selected an available examination slot.",
        created_at=now,
    ))
    db.session.commit()
    return jsonify(item=_booking_payload(booking)), response_status


@student_bp.post("/bookings/<int:booking_id>/cancel")
@student_role
@_active_student
@csrf_protected
def cancel_booking(student, booking_id):
    booking = db.session.get(Booking, booking_id)
    if booking is None or booking.student_id != student.id:
        return _error("Booking not found.", 404)
    if booking.status != "booked":
        return _error("Only active bookings can be cancelled.", 409)
    deadline = booking.examination.booking_end
    now = _now_local()
    if deadline is None or now >= deadline:
        return _error("The cancellation deadline has passed.", 409)

    old_status = booking.status
    old_slot_id = booking.slot_id
    booking.status = "cancelled"
    db.session.flush()
    active_after = _booked_count(booking.slot_id)
    slot = booking.slot
    slot.available_seats = max(slot.capacity - active_after, 0)
    if slot.status not in {"cancelled", "completed"}:
        slot.status = "full" if slot.available_seats == 0 else "available"
    db.session.add(BookingHistory(
        booking_id=booking.id,
        actor_user_id=student.id,
        action="cancelled",
        from_status=old_status,
        to_status="cancelled",
        from_slot_id=old_slot_id,
        to_slot_id=old_slot_id,
        details="Student cancelled before the booking deadline.",
        created_at=now,
    ))
    db.session.commit()
    return jsonify(item=_booking_payload(booking))


@student_bp.get("/bookings")
@student_role
@_active_student
def list_bookings(student):
    bookings = db.session.scalars(
        db.select(Booking).where(Booking.student_id == student.id)
        .order_by(Booking.booked_at.desc())
    ).all()
    return jsonify(items=[_booking_payload(booking) for booking in bookings])


@student_bp.get("/schedule")
@student_role
@_active_student
def upcoming_schedule(student):
    now = _now_local()
    bookings = db.session.scalars(
        db.select(Booking).join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .where(
            Booking.student_id == student.id,
            Booking.status == "booked",
            ExaminationSlot.starts_at >= now,
        ).order_by(ExaminationSlot.starts_at)
    ).all()
    return jsonify(items=[_booking_payload(booking) for booking in bookings])
