"""Administrator APIs for portal setup, scheduling, and record management."""

import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from flask import Blueprint, jsonify, request
from sqlalchemy import String, cast, func, or_
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash

from app import db
from app.auth import csrf_protected, current_user, roles_required
from app.cache_utils import get_rubric_payload, invalidate_rubric_payload
from app.models import (
    Booking,
    BookingHistory,
    Course,
    Examination,
    ExaminationHistory,
    ExaminationRubric,
    ExaminationSlot,
    ExaminerAssignment,
    ExaminerProfile,
    User,
)

admin_bp = Blueprint("admin", __name__, url_prefix="/api/admin")
admin_only = roles_required("admin")
EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
EXAM_TYPES = {"Viva", "Practical", "Project Demo", "Assessment"}
EXAM_STATUSES = {"draft", "slot_creation", "booking_open", "closed", "completed"}


def _data():
    return request.get_json(silent=True) or {}


def _error(message, status=400):
    return jsonify(error=message), status


def _text(data, key, label, maximum, required=True, default=None):
    value = str(data.get(key, default if default is not None else "")).strip()
    if required and not value:
        raise ValueError(f"{label} is required.")
    if len(value) > maximum:
        raise ValueError(f"{label} must be {maximum} characters or fewer.")
    return value or None


def _integer(value, label, minimum=1, maximum=1000000):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a whole number.") from None
    if parsed < minimum or parsed > maximum:
        raise ValueError(f"{label} must be between {minimum} and {maximum}.")
    return parsed


def _decimal(value, label, minimum=Decimal("0.01"), maximum=Decimal("1000000")):
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{label} must be a number.") from None
    if not parsed.is_finite() or parsed < minimum or parsed > maximum:
        raise ValueError(f"{label} must be between {minimum} and {maximum}.")
    return parsed


def _date(value, label):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{label} must be a valid date and time.") from None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _iso(value):
    return value.isoformat(timespec="minutes") if value else None


def _commit():
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise ValueError("That value conflicts with an existing record.") from None


def _course_dict(course):
    return {
        "id": course.id,
        "code": course.code,
        "name": course.name,
        "description": course.description or "",
        "status": course.status,
        "examination_count": len(course.examinations),
    }


def _exam_dict(exam):
    return {
        "id": exam.id,
        "course_id": exam.course_id,
        "course_code": exam.course.code,
        "course_name": exam.course.name,
        "name": exam.name,
        "exam_type": exam.exam_type,
        "duration_minutes": exam.duration_minutes,
        "maximum_marks": float(exam.maximum_marks),
        "slot_creation_start": _iso(exam.slot_creation_start),
        "slot_creation_end": _iso(exam.slot_creation_end),
        "booking_start": _iso(exam.booking_start),
        "booking_end": _iso(exam.booking_end),
        "status": exam.status,
        "instructions": exam.instructions or "",
        "rubrics": get_rubric_payload(exam.id),
        "assigned_examiners": [_examiner_dict(item.examiner) for item in exam.examiner_assignments],
        "slot_count": len(exam.slots),
        "history": [{
            "action": event.action,
            "from_status": event.from_status,
            "to_status": event.to_status,
            "actor_name": event.actor.full_name if event.actor else "System",
            "details": event.details or "",
            "changed_at": _iso(event.created_at),
        } for event in exam.history],
    }


def _rubric_dict(item):
    return {
        "id": item.id,
        "examination_id": item.examination_id,
        "criterion_name": item.criterion_name,
        "maximum_marks": float(item.maximum_marks),
        "weightage": float(item.weightage),
        "description": item.description or "",
        "position": item.position,
    }


def _examiner_dict(profile):
    user = profile.user
    return {
        "id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "phone": user.phone or "",
        "department": profile.department or "",
        "contact_details": profile.contact_details or "",
        "status": profile.status,
        "is_active": user.is_active,
        "slot_count": len(profile.slots),
    }


def _slot_dict(slot):
    examiner = slot.examiner.user
    booked = sum(booking.status == "booked" for booking in slot.bookings)
    return {
        "id": slot.id,
        "examination_id": slot.examination_id,
        "examination_name": slot.examination.name,
        "course_code": slot.examination.course.code,
        "examiner_id": slot.examiner_id,
        "examiner_name": examiner.full_name,
        "starts_at": _iso(slot.starts_at),
        "ends_at": _iso(slot.ends_at),
        "capacity": slot.capacity,
        "available_seats": max(slot.capacity - booked, 0),
        "status": slot.status,
        "meeting_link": slot.meeting_link or "",
    }


def _booking_dict(booking):
    slot = booking.slot
    evaluation = booking.evaluation
    examiner = evaluation.examiner.user if evaluation else slot.examiner.user
    return {
        "id": booking.id,
        "student_id": booking.student_id,
        "student_name": booking.student.full_name,
        "student_email": booking.student.email,
        "examination_id": booking.examination_id,
        "examination_name": booking.examination.name,
        "course_code": booking.examination.course.code,
        "slot_id": booking.slot_id,
        "slot_starts_at": _iso(slot.starts_at),
        "examiner_id": evaluation.examiner_id if evaluation else slot.examiner_id,
        "examiner_name": examiner.full_name,
        "booked_at": _iso(booking.booked_at),
        "status": booking.status,
        "total_marks": float(evaluation.total_marks) if evaluation and evaluation.total_marks is not None else None,
        "remarks": evaluation.remarks if evaluation else "",
        "evaluation_status": evaluation.status if evaluation else "pending",
        "evaluation_scores": [{
            "criterion_name": score.criterion_name,
            "maximum_marks": float(score.maximum_marks),
            "marks": float(score.marks),
            "remarks": score.remarks or "",
        } for score in evaluation.scores] if evaluation else [],
        "history": [{
            "action": event.action,
            "from_status": event.from_status,
            "to_status": event.to_status,
            "from_slot_id": event.from_slot_id,
            "to_slot_id": event.to_slot_id,
            "from_slot_starts_at": _iso(event.from_slot.starts_at) if event.from_slot else None,
            "to_slot_starts_at": _iso(event.to_slot.starts_at) if event.to_slot else None,
            "actor_name": event.actor.full_name if event.actor else "System",
            "details": event.details or "",
            "changed_at": _iso(event.created_at),
        } for event in booking.history],
    }


def _timeline(data, exam):
    fields = (
        ("slot_creation_start", "Slot creation start"),
        ("slot_creation_end", "Slot creation end"),
        ("booking_start", "Booking start"),
        ("booking_end", "Booking end"),
    )
    values = {}
    for attr, label in fields:
        if attr in data:
            values[attr] = _date(data.get(attr), label)
        else:
            values[attr] = getattr(exam, attr) if exam else None
    pairs = (
        ("slot_creation_start", "slot_creation_end", "Slot creation end must be after its start."),
        ("booking_start", "booking_end", "Booking end must be after its start."),
    )
    for start, end, message in pairs:
        if values[start] and values[end] and values[end] <= values[start]:
            raise ValueError(message)
    if (values["slot_creation_end"] and values["booking_start"]
            and values["booking_start"] < values["slot_creation_end"]):
        raise ValueError("Student booking cannot start before slot creation ends.")
    return values


@admin_bp.get("/overview")
@admin_only
def overview():
    counts = {
        "courses": db.session.scalar(db.select(func.count(Course.id))) or 0,
        "examinations": db.session.scalar(db.select(func.count(Examination.id))) or 0,
        "examiners": db.session.scalar(
            db.select(func.count(User.id)).where(User.role == "examiner")
        ) or 0,
        "students": db.session.scalar(
            db.select(func.count(User.id)).where(User.role == "student")
        ) or 0,
        "slots": db.session.scalar(db.select(func.count(ExaminationSlot.id))) or 0,
        "bookings": db.session.scalar(db.select(func.count(Booking.id))) or 0,
        "pending_examiners": db.session.scalar(
            db.select(func.count(ExaminerProfile.id)).where(ExaminerProfile.status == "pending")
        ) or 0,
    }
    return jsonify(counts=counts)


@admin_bp.get("/courses")
@admin_only
def list_courses():
    courses = db.session.scalars(db.select(Course).order_by(Course.code)).all()
    return jsonify(items=[_course_dict(course) for course in courses])


@admin_bp.post("/courses")
@admin_only
@csrf_protected
def create_course():
    data = _data()
    try:
        code = _text(data, "code", "Course code", 30).upper()
        name = _text(data, "name", "Course name", 160)
        description = _text(data, "description", "Description", 4000, required=False)
        course = Course(code=code, name=name, description=description, status="active")
        db.session.add(course)
        _commit()
        return jsonify(item=_course_dict(course)), 201
    except ValueError as error:
        return _error(str(error), 409 if "conflicts" in str(error) else 400)


@admin_bp.patch("/courses/<int:course_id>")
@admin_only
@csrf_protected
def update_course(course_id):
    course = db.session.get(Course, course_id)
    if course is None:
        return _error("Course not found.", 404)
    data = _data()
    try:
        if "code" in data:
            course.code = _text(data, "code", "Course code", 30).upper()
        if "name" in data:
            course.name = _text(data, "name", "Course name", 160)
        if "description" in data:
            course.description = _text(data, "description", "Description", 4000, required=False)
        if "status" in data:
            status = _text(data, "status", "Course status", 20).lower()
            if status not in {"active", "inactive"}:
                raise ValueError("Course status must be active or inactive.")
            course.status = status
        _commit()
        return jsonify(item=_course_dict(course))
    except ValueError as error:
        return _error(str(error), 409 if "conflicts" in str(error) else 400)


@admin_bp.delete("/courses/<int:course_id>")
@admin_only
@csrf_protected
def remove_course(course_id):
    course = db.session.get(Course, course_id)
    if course is None:
        return _error("Course not found.", 404)
    if course.examinations:
        return _error("This course has examinations. Mark it inactive to preserve its history.", 409)
    db.session.delete(course)
    db.session.commit()
    return jsonify(message="Course removed.")


@admin_bp.get("/examinations")
@admin_only
def list_examinations():
    exams = db.session.scalars(
        db.select(Examination).join(Course).order_by(Examination.created_at.desc())
    ).all()
    return jsonify(items=[_exam_dict(exam) for exam in exams])


def _set_exam_fields(exam, data, creating=False):
    if creating or "course_id" in data:
        course_id = _integer(data.get("course_id"), "Course", 1)
        if db.session.get(Course, course_id) is None:
            raise ValueError("Select an existing course.")
        exam.course_id = course_id
    if creating or "name" in data:
        exam.name = _text(data, "name", "Examination name", 180)
    if creating or "exam_type" in data:
        exam_type = _text(data, "exam_type", "Examination type", 40)
        if exam_type not in EXAM_TYPES:
            raise ValueError("Choose a valid examination type.")
        exam.exam_type = exam_type
    if creating or "duration_minutes" in data:
        exam.duration_minutes = _integer(data.get("duration_minutes"), "Duration", 1, 1440)
    if creating or "maximum_marks" in data:
        exam.maximum_marks = _decimal(data.get("maximum_marks"), "Maximum marks")
    if "instructions" in data or creating:
        exam.instructions = _text(data, "instructions", "Instructions", 5000, required=False)
    if "status" in data:
        status = _text(data, "status", "Status", 30).lower()
        if status not in EXAM_STATUSES:
            raise ValueError("Choose a valid examination status.")
        exam.status = status
    for name, value in _timeline(data, exam).items():
        setattr(exam, name, value)


@admin_bp.post("/examinations")
@admin_only
@csrf_protected
def create_examination():
    data = _data()
    exam = Examination()
    try:
        _set_exam_fields(exam, data, creating=True)
        db.session.add(exam)
        db.session.flush()
        db.session.add(ExaminationHistory(
            examination_id=exam.id,
            actor_user_id=current_user().id,
            action="created",
            to_status=exam.status,
            details="Administrator created the examination.",
        ))
        _commit()
        return jsonify(item=_exam_dict(exam)), 201
    except ValueError as error:
        db.session.rollback()
        return _error(str(error), 400)


@admin_bp.patch("/examinations/<int:exam_id>")
@admin_only
@csrf_protected
def update_examination(exam_id):
    exam = db.session.get(Examination, exam_id)
    if exam is None:
        return _error("Examination not found.", 404)
    try:
        previous_status = exam.status
        _set_exam_fields(exam, _data())
        if exam.status != previous_status:
            db.session.add(ExaminationHistory(
                examination_id=exam.id,
                actor_user_id=current_user().id,
                action="status_changed",
                from_status=previous_status,
                to_status=exam.status,
                details="Administrator changed the examination lifecycle status.",
            ))
        _commit()
        return jsonify(item=_exam_dict(exam))
    except ValueError as error:
        db.session.rollback()
        return _error(str(error), 400)


@admin_bp.delete("/examinations/<int:exam_id>")
@admin_only
@csrf_protected
def remove_examination(exam_id):
    exam = db.session.get(Examination, exam_id)
    if exam is None:
        return _error("Examination not found.", 404)
    if exam.bookings:
        return _error("This examination has bookings. Mark it completed or closed to preserve its history.", 409)
    db.session.delete(exam)
    db.session.commit()
    return jsonify(message="Examination removed.")


@admin_bp.patch("/examinations/<int:exam_id>/lifecycle")
@admin_only
@csrf_protected
def set_exam_lifecycle(exam_id):
    exam = db.session.get(Examination, exam_id)
    if exam is None:
        return _error("Examination not found.", 404)
    status = str(_data().get("status", "")).strip().lower()
    if status not in EXAM_STATUSES:
        return _error("Choose a valid examination status.")
    if status == "slot_creation" and not (exam.slot_creation_start and exam.slot_creation_end):
        return _error("Set both slot creation dates before opening examiner slot creation.", 409)
    if status == "booking_open":
        if not (exam.booking_start and exam.booking_end):
            return _error("Set both booking dates before opening student booking.", 409)
        slot_count = db.session.scalar(
            db.select(func.count(ExaminationSlot.id)).where(
                ExaminationSlot.examination_id == exam.id,
                ExaminationSlot.status.notin_(["cancelled", "completed"]),
            )
        ) or 0
        if slot_count == 0:
            return _error("Create at least one available slot before opening student booking.", 409)
    previous_status = exam.status
    exam.status = status
    if status != previous_status:
        db.session.add(ExaminationHistory(
            examination_id=exam.id,
            actor_user_id=current_user().id,
            action="status_changed",
            from_status=previous_status,
            to_status=status,
            details="Administrator changed the examination lifecycle status.",
        ))
    db.session.commit()
    return jsonify(item=_exam_dict(exam))


@admin_bp.get("/examinations/<int:exam_id>/rubrics")
@admin_only
def list_rubrics(exam_id):
    if db.session.get(Examination, exam_id) is None:
        return _error("Examination not found.", 404)
    return jsonify(items=get_rubric_payload(exam_id))


@admin_bp.post("/examinations/<int:exam_id>/rubrics")
@admin_only
@csrf_protected
def create_rubric(exam_id):
    if db.session.get(Examination, exam_id) is None:
        return _error("Examination not found.", 404)
    data = _data()
    try:
        item = ExaminationRubric(
            examination_id=exam_id,
            criterion_name=_text(data, "criterion_name", "Criterion", 160),
            maximum_marks=_decimal(data.get("maximum_marks"), "Maximum marks"),
            weightage=_decimal(data.get("weightage", 0), "Weightage", Decimal("0"), Decimal("100")),
            description=_text(data, "description", "Description", 2000, required=False),
            position=_integer(data.get("position", 0), "Position", 0, 10000),
        )
        db.session.add(item)
        db.session.commit()
        invalidate_rubric_payload(exam_id)
        return jsonify(item=_rubric_dict(item)), 201
    except ValueError as error:
        db.session.rollback()
        return _error(str(error))


@admin_bp.patch("/rubrics/<int:rubric_id>")
@admin_only
@csrf_protected
def update_rubric(rubric_id):
    item = db.session.get(ExaminationRubric, rubric_id)
    if item is None:
        return _error("Rubric criterion not found.", 404)
    data = _data()
    try:
        if "criterion_name" in data:
            item.criterion_name = _text(data, "criterion_name", "Criterion", 160)
        if "maximum_marks" in data:
            item.maximum_marks = _decimal(data["maximum_marks"], "Maximum marks")
        if "weightage" in data:
            item.weightage = _decimal(data["weightage"], "Weightage", Decimal("0"), Decimal("100"))
        if "description" in data:
            item.description = _text(data, "description", "Description", 2000, required=False)
        if "position" in data:
            item.position = _integer(data["position"], "Position", 0, 10000)
        exam_id = item.examination_id
        db.session.commit()
        invalidate_rubric_payload(exam_id)
        return jsonify(item=_rubric_dict(item))
    except ValueError as error:
        db.session.rollback()
        return _error(str(error))


@admin_bp.delete("/rubrics/<int:rubric_id>")
@admin_only
@csrf_protected
def remove_rubric(rubric_id):
    item = db.session.get(ExaminationRubric, rubric_id)
    if item is None:
        return _error("Rubric criterion not found.", 404)
    if item.evaluation_scores:
        return _error("This criterion is part of a submitted evaluation and must be retained for history.", 409)
    exam_id = item.examination_id
    db.session.delete(item)
    db.session.commit()
    invalidate_rubric_payload(exam_id)
    return jsonify(message="Rubric criterion removed.")


@admin_bp.get("/examinations/<int:exam_id>/assignments")
@admin_only
def list_examiner_assignments(exam_id):
    if db.session.get(Examination, exam_id) is None:
        return _error("Examination not found.", 404)
    assignments = db.session.scalars(
        db.select(ExaminerAssignment)
        .where(ExaminerAssignment.examination_id == exam_id)
        .order_by(ExaminerAssignment.assigned_at)
    ).all()
    return jsonify(items=[_examiner_dict(item.examiner) for item in assignments])


@admin_bp.post("/examinations/<int:exam_id>/assignments")
@admin_only
@csrf_protected
def assign_examiner(exam_id):
    if db.session.get(Examination, exam_id) is None:
        return _error("Examination not found.", 404)
    try:
        examiner_id = _integer(_data().get("examiner_id"), "Examiner", 1)
    except ValueError as error:
        return _error(str(error))
    profile = db.session.get(ExaminerProfile, examiner_id)
    if profile is None or profile.status != "approved" or not profile.user.is_active:
        return _error("Only active, approved examiners can be assigned.", 400)
    existing = db.session.scalar(
        db.select(ExaminerAssignment.id).where(
            ExaminerAssignment.examiner_id == examiner_id,
            ExaminerAssignment.examination_id == exam_id,
        )
    )
    if existing:
        return _error("This examiner is already assigned to the examination.", 409)
    assignment = ExaminerAssignment(examiner_id=examiner_id, examination_id=exam_id)
    db.session.add(assignment)
    db.session.commit()
    return jsonify(item=_examiner_dict(profile)), 201


@admin_bp.delete("/examinations/<int:exam_id>/assignments/<int:examiner_id>")
@admin_only
@csrf_protected
def remove_examiner_assignment(exam_id, examiner_id):
    assignment = db.session.scalar(
        db.select(ExaminerAssignment).where(
            ExaminerAssignment.examination_id == exam_id,
            ExaminerAssignment.examiner_id == examiner_id,
        )
    )
    if assignment is None:
        return _error("Examiner assignment not found.", 404)
    existing_slots = db.session.scalar(
        db.select(func.count(ExaminationSlot.id)).where(
            ExaminationSlot.examination_id == exam_id,
            ExaminationSlot.examiner_id == examiner_id,
        )
    ) or 0
    if existing_slots:
        return _error("Reassign or remove this examiner's slots before removing the examination assignment.", 409)
    db.session.delete(assignment)
    db.session.commit()
    return jsonify(message="Examiner assignment removed.")


@admin_bp.get("/examiners")
@admin_only
def list_examiners():
    profiles = db.session.scalars(
        db.select(ExaminerProfile).join(User).order_by(User.full_name)
    ).all()
    return jsonify(items=[_examiner_dict(profile) for profile in profiles])


@admin_bp.post("/examiners")
@admin_only
@csrf_protected
def create_examiner():
    data = _data()
    try:
        email = _text(data, "email", "Email", 255).lower()
        if not EMAIL_PATTERN.fullmatch(email):
            raise ValueError("Enter a valid email address.")
        password = str(data.get("password", ""))
        if len(password) < 12:
            raise ValueError("Initial password must be at least 12 characters.")
        user = User(
            email=email,
            password_hash=generate_password_hash(password),
            role="examiner",
            full_name=_text(data, "full_name", "Name", 160),
            phone=_text(data, "phone", "Phone", 40, required=False),
            is_active=False,
        )
        profile = ExaminerProfile(
            user=user,
            department=_text(data, "department", "Department", 120, required=False),
            contact_details=_text(data, "contact_details", "Contact details", 500, required=False),
            status="pending",
        )
        db.session.add_all([user, profile])
        _commit()
        return jsonify(item=_examiner_dict(profile)), 201
    except ValueError as error:
        db.session.rollback()
        return _error(str(error), 409 if "conflicts" in str(error) else 400)


@admin_bp.patch("/examiners/<int:user_id>/status")
@admin_only
@csrf_protected
def set_examiner_status(user_id):
    profile = db.session.get(ExaminerProfile, user_id)
    if profile is None:
        return _error("Examiner not found.", 404)
    status = str(_data().get("status", "")).strip().lower()
    if status not in {"pending", "approved", "deactivated"}:
        return _error("Status must be pending, approved, or deactivated.")
    profile.status = status
    profile.user.is_active = status == "approved"
    db.session.commit()
    return jsonify(item=_examiner_dict(profile))


@admin_bp.get("/students")
@admin_only
def list_students():
    students = db.session.scalars(
        db.select(User).where(User.role == "student").order_by(User.full_name)
    ).all()
    return jsonify(items=[{
        "id": student.id,
        "full_name": student.full_name,
        "email": student.email,
        "phone": student.phone or "",
        "is_active": student.is_active,
        "booking_count": len(student.student_bookings),
    } for student in students])


@admin_bp.patch("/students/<int:user_id>/status")
@admin_only
@csrf_protected
def set_student_status(user_id):
    student = db.session.get(User, user_id)
    if student is None or student.role != "student":
        return _error("Student not found.", 404)
    active = _data().get("is_active")
    if not isinstance(active, bool):
        return _error("is_active must be true or false.")
    student.is_active = active
    db.session.commit()
    return jsonify(id=student.id, is_active=student.is_active)


@admin_bp.get("/slots")
@admin_only
def list_slots():
    slots = db.session.scalars(
        db.select(ExaminationSlot).order_by(ExaminationSlot.starts_at.desc())
    ).all()
    return jsonify(items=[_slot_dict(slot) for slot in slots])


@admin_bp.patch("/slots/<int:slot_id>/examiner")
@admin_only
@csrf_protected
def reassign_slot_examiner(slot_id):
    slot = db.session.get(ExaminationSlot, slot_id)
    if slot is None:
        return _error("Examination slot not found.", 404)
    if slot.status in {"cancelled", "completed"}:
        return _error("Only active slots can be reassigned.", 409)
    try:
        examiner_id = _integer(_data().get("examiner_id"), "Examiner", 1)
    except ValueError as error:
        return _error(str(error))
    examiner = db.session.get(ExaminerProfile, examiner_id)
    if examiner is None or examiner.status != "approved" or not examiner.user.is_active:
        return _error("Choose an active, approved examiner.", 400)
    previous_examiner = slot.examiner.user
    if slot.examiner_id == examiner_id:
        return jsonify(item=_slot_dict(slot))
    slot.examiner_id = examiner_id
    assignment = db.session.scalar(
        db.select(ExaminerAssignment.id).where(
            ExaminerAssignment.examiner_id == examiner_id,
            ExaminerAssignment.examination_id == slot.examination_id,
        )
    )
    if assignment is None:
        db.session.add(ExaminerAssignment(
            examiner_id=examiner_id,
            examination_id=slot.examination_id,
        ))
    for booking in slot.bookings:
        db.session.add(BookingHistory(
            booking_id=booking.id,
            actor_user_id=current_user().id,
            action="examiner_reassigned",
            from_status=booking.status,
            to_status=booking.status,
            from_slot_id=slot.id,
            to_slot_id=slot.id,
            details=f"Administrator changed the slot examiner from {previous_examiner.full_name} to {examiner.user.full_name}.",
        ))
    db.session.commit()
    return jsonify(item=_slot_dict(slot))


@admin_bp.get("/bookings")
@admin_only
def list_bookings():
    bookings = db.session.scalars(
        db.select(Booking).order_by(Booking.booked_at.desc())
    ).all()
    return jsonify(items=[_booking_dict(booking) for booking in bookings])


@admin_bp.patch("/bookings/<int:booking_id>/reschedule")
@admin_only
@csrf_protected
def reschedule_booking(booking_id):
    booking = db.session.get(Booking, booking_id)
    if booking is None:
        return _error("Booking not found.", 404)
    if booking.status != "booked":
        return _error("Only active bookings can be rescheduled.", 409)
    try:
        target_id = _integer(_data().get("slot_id"), "Examination slot", 1)
    except ValueError as error:
        return _error(str(error))
    target = db.session.get(ExaminationSlot, target_id)
    if target is None or target.examination_id != booking.examination_id:
        return _error("Choose a slot for the same examination.", 400)
    if target.status in {"cancelled", "completed"}:
        return _error("That slot is not available for rescheduling.", 409)
    if target.id != booking.slot_id:
        old_slot_id = booking.slot_id
        active_count = db.session.scalar(
            db.select(func.count(Booking.id)).where(
                Booking.slot_id == target.id, Booking.status == "booked"
            )
        ) or 0
        if active_count >= target.capacity:
            return _error("That slot is full.", 409)
        old = booking.slot
        booking.slot_id = target.id
        target.available_seats = max(target.capacity - active_count - 1, 0)
        target.status = "full" if target.available_seats == 0 else "available"
        old_count = db.session.scalar(
            db.select(func.count(Booking.id)).where(
                Booking.slot_id == old.id, Booking.status == "booked", Booking.id != booking.id
            )
        ) or 0
        old.available_seats = max(old.capacity - old_count, 0)
        if old.status not in {"cancelled", "completed"}:
            old.status = "full" if old.available_seats == 0 else "available"
        db.session.add(BookingHistory(
            booking_id=booking.id,
            actor_user_id=current_user().id,
            action="rescheduled",
            from_status=booking.status,
            to_status=booking.status,
            from_slot_id=old_slot_id,
            to_slot_id=target.id,
            details="Administrator rescheduled this booking.",
        ))
    db.session.commit()
    return jsonify(item=_booking_dict(booking))


@admin_bp.patch("/bookings/<int:booking_id>/publication")
@admin_only
@csrf_protected
def set_result_publication(booking_id):
    booking = db.session.get(Booking, booking_id)
    if booking is None:
        return _error("Booking not found.", 404)
    evaluation = booking.evaluation
    if evaluation is None or evaluation.status not in {"submitted", "published"}:
        return _error("A submitted evaluation is required before publishing a result.", 409)
    published = _data().get("published")
    if not isinstance(published, bool):
        return _error("published must be true or false.")
    old_status = evaluation.status
    evaluation.status = "published" if published else "submitted"
    db.session.add(BookingHistory(
        booking_id=booking.id,
        actor_user_id=current_user().id,
        action="result_published" if published else "result_unpublished",
        from_status=old_status,
        to_status=evaluation.status,
        details="Administrator changed result visibility.",
    ))
    db.session.commit()
    return jsonify(item=_booking_dict(booking))


@admin_bp.get("/search")
@admin_only
def search_records():
    query = str(request.args.get("q", "")).strip()
    if not query:
        return jsonify(query="", students=[], examiners=[], examinations=[], bookings=[])
    pattern = f"%{query}%"
    students_query = db.select(User).where(
        User.role == "student",
        or_(User.full_name.ilike(pattern), User.email.ilike(pattern), cast(User.id, String).ilike(pattern)),
    ).limit(20)
    examiners_query = db.select(ExaminerProfile).join(User).where(
        or_(User.full_name.ilike(pattern), User.email.ilike(pattern), cast(User.id, String).ilike(pattern))
    ).limit(20)
    exams_query = db.select(Examination).join(Course).where(
        or_(Examination.name.ilike(pattern), cast(Examination.id, String).ilike(pattern),
            Course.code.ilike(pattern), Course.name.ilike(pattern))
    ).limit(20)
    bookings_query = db.select(Booking).join(User, Booking.student_id == User.id).join(
        Examination, Booking.examination_id == Examination.id
    ).where(
        or_(cast(Booking.id, String).ilike(pattern), User.full_name.ilike(pattern),
            User.email.ilike(pattern), Examination.name.ilike(pattern))
    ).limit(20)
    return jsonify(
        query=query,
        students=[{"id": x.id, "name": x.full_name, "email": x.email} for x in db.session.scalars(students_query)],
        examiners=[_examiner_dict(x) for x in db.session.scalars(examiners_query)],
        examinations=[_exam_dict(x) for x in db.session.scalars(exams_query)],
        bookings=[_booking_dict(x) for x in db.session.scalars(bookings_query)],
    )
