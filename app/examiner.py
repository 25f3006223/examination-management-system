"""Examiner dashboard, slot management, and rubric evaluation APIs."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from functools import wraps

from flask import Blueprint, jsonify, request
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from app import db
from app.auth import csrf_protected, current_user, roles_required
from app.models import (
    Booking,
    BookingHistory,
    Evaluation,
    EvaluationScore,
    Examination,
    ExaminationRubric,
    ExaminationSlot,
    ExaminerAssignment,
    ExaminerProfile,
)

examiner_bp = Blueprint("examiner", __name__, url_prefix="/api/examiner")
examiner_role = roles_required("examiner")


def examiner_profile():
    user = current_user()
    if user is None:
        return None
    profile = db.session.get(ExaminerProfile, user.id)
    if profile is None or profile.status != "approved" or not user.is_active:
        return None
    return profile


def active_examiner(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        profile = examiner_profile()
        if profile is None:
            return jsonify(error="An approved examiner account is required."), 403
        return view(profile, *args, **kwargs)

    return wrapped


def _error(message, status=400):
    return jsonify(error=message), status


def _data():
    return request.get_json(silent=True) or {}


def _now_local():
    return datetime.now().astimezone().replace(tzinfo=None)


def _parse_datetime(value, label):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a valid date and time.") from None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


def _iso(value):
    return value.isoformat(timespec="minutes") if value else None


def _integer(value, label, minimum=1, maximum=500):
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a whole number.") from None
    if result < minimum or result > maximum:
        raise ValueError(f"{label} must be between {minimum} and {maximum}.")
    return result


def _marks(value, label, maximum):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{label} must be a number.") from None
    if not result.is_finite() or result < 0 or result > maximum:
        raise ValueError(f"{label} must be between 0 and {maximum}.")
    return result


def _profile_exam_ids(profile):
    return {assignment.examination_id for assignment in profile.exam_assignments}


def _examiner_name(slot):
    return slot.examiner.user.full_name


def _slot_payload(slot):
    booked = sum(booking.status == "booked" for booking in slot.bookings)
    return {
        "id": slot.id,
        "examination_id": slot.examination_id,
        "examination_name": slot.examination.name,
        "course_code": slot.examination.course.code,
        "starts_at": _iso(slot.starts_at),
        "ends_at": _iso(slot.ends_at),
        "capacity": slot.capacity,
        "available_seats": max(slot.capacity - booked, 0),
        "status": slot.status,
        "meeting_link": slot.meeting_link or "",
        "booked_count": booked,
    }


def _evaluation_payload(evaluation):
    if evaluation is None:
        return None
    return {
        "id": evaluation.id,
        "total_marks": float(evaluation.total_marks) if evaluation.total_marks is not None else None,
        "remarks": evaluation.remarks or "",
        "status": evaluation.status,
        "evaluated_at": _iso(evaluation.evaluated_at),
        "scores": [{
            "rubric_id": score.rubric_id,
            "criterion_name": score.criterion_name,
            "maximum_marks": float(score.maximum_marks),
            "marks": float(score.marks),
            "remarks": score.remarks or "",
        } for score in evaluation.scores],
    }


def _booking_payload(booking):
    slot = booking.slot
    return {
        "id": booking.id,
        "student_id": booking.student_id,
        "student_name": booking.student.full_name,
        "student_email": booking.student.email,
        "examination_id": booking.examination_id,
        "examination_name": booking.examination.name,
        "examination_maximum_marks": float(booking.examination.maximum_marks),
        "course_code": booking.examination.course.code,
        "starts_at": _iso(slot.starts_at),
        "ends_at": _iso(slot.ends_at),
        "meeting_link": slot.meeting_link or "",
        "status": booking.status,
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
        "rubric_criteria": [{
            "id": item.id,
            "criterion_name": item.criterion_name,
            "maximum_marks": float(item.maximum_marks),
            "weightage": float(item.weightage),
            "description": item.description or "",
        } for item in booking.examination.rubrics],
        "evaluation": _evaluation_payload(booking.evaluation),
    }


def _slot_window_is_open(exam, now):
    return bool(
        exam.status == "slot_creation"
        and exam.slot_creation_start
        and exam.slot_creation_end
        and exam.slot_creation_start <= now <= exam.slot_creation_end
    )


def _slot_edit_is_open(exam, now):
    if exam.status in {"closed", "completed"}:
        return False
    if exam.booking_start and now >= exam.booking_start:
        return False
    return exam.status in {"draft", "slot_creation", "booking_open"}


def _check_overlap(profile_id, starts_at, ends_at, exclude_slot_id=None):
    query = db.select(ExaminationSlot.id).where(
        ExaminationSlot.examiner_id == profile_id,
        ExaminationSlot.status.notin_(["cancelled", "completed"]),
        ExaminationSlot.starts_at < ends_at,
        ExaminationSlot.ends_at > starts_at,
    )
    if exclude_slot_id is not None:
        query = query.where(ExaminationSlot.id != exclude_slot_id)
    if db.session.scalar(query.limit(1)) is not None:
        raise ValueError("This time overlaps another active slot assigned to you.")


@examiner_bp.get("/overview")
@examiner_role
@active_examiner
def overview(profile):
    exam_ids = _profile_exam_ids(profile)
    slots_total = db.session.scalar(
        db.select(func.count(ExaminationSlot.id)).where(
            ExaminationSlot.examiner_id == profile.id
        )
    ) or 0
    pending = db.session.scalar(
        db.select(func.count(Booking.id))
        .join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .outerjoin(Evaluation, Evaluation.booking_id == Booking.id)
        .where(
            ExaminationSlot.examiner_id == profile.id,
            Booking.status == "booked",
            Evaluation.id.is_(None),
        )
    ) or 0
    booked_count = db.session.scalar(
        db.select(func.count(Booking.id)).join(ExaminationSlot).where(
            ExaminationSlot.examiner_id == profile.id,
            Booking.status == "booked",
        )
    ) or 0
    return jsonify(counts={
        "assigned_examinations": len(exam_ids),
        "created_slots": slots_total,
        "booked_students": booked_count,
        "pending_evaluations": pending,
    })


@examiner_bp.get("/examinations")
@examiner_role
@active_examiner
def examinations(profile):
    assignments = db.session.scalars(
        db.select(ExaminerAssignment)
        .where(ExaminerAssignment.examiner_id == profile.id)
        .order_by(ExaminerAssignment.assigned_at.desc())
    ).all()
    items = []
    for assignment in assignments:
        exam = assignment.examination
        items.append({
            "id": exam.id,
            "name": exam.name,
            "course_code": exam.course.code,
            "course_name": exam.course.name,
            "exam_type": exam.exam_type,
            "duration_minutes": exam.duration_minutes,
            "maximum_marks": float(exam.maximum_marks),
            "status": exam.status,
            "slot_creation_start": _iso(exam.slot_creation_start),
            "slot_creation_end": _iso(exam.slot_creation_end),
            "booking_start": _iso(exam.booking_start),
            "booking_end": _iso(exam.booking_end),
            "instructions": exam.instructions or "",
            "slot_creation_open": _slot_window_is_open(exam, _now_local()),
            "rubrics": len(exam.rubrics),
        })
    return jsonify(items=items)


@examiner_bp.get("/slots")
@examiner_role
@active_examiner
def list_slots(profile):
    slots = db.session.scalars(
        db.select(ExaminationSlot)
        .where(ExaminationSlot.examiner_id == profile.id)
        .order_by(ExaminationSlot.starts_at)
    ).all()
    return jsonify(items=[_slot_payload(slot) for slot in slots])


@examiner_bp.post("/slots")
@examiner_role
@active_examiner
@csrf_protected
def create_slot(profile):
    data = _data()
    try:
        exam_id = _integer(data.get("examination_id"), "Examination")
        exam = db.session.get(Examination, exam_id)
        if exam is None:
            return _error("Examination not found.", 404)
        assigned = db.session.scalar(
            db.select(ExaminerAssignment.id).where(
                ExaminerAssignment.examiner_id == profile.id,
                ExaminerAssignment.examination_id == exam.id,
            )
        )
        if assigned is None:
            return _error("You are not assigned to this examination.", 403)
        now = _now_local()
        if not _slot_window_is_open(exam, now):
            return _error("Slots can only be created during this examination's open slot-creation period.", 409)
        starts_at = _parse_datetime(data.get("starts_at"), "Start time")
        ends_at = _parse_datetime(data.get("ends_at"), "End time")
        if starts_at <= now or ends_at <= starts_at:
            return _error("Choose a future start time and an end time after it.", 400)
        capacity = _integer(data.get("capacity"), "Capacity", 1, 100)
        meeting_link = str(data.get("meeting_link", "")).strip() or None
        if meeting_link and (len(meeting_link) > 500 or not meeting_link.startswith(("https://", "http://"))):
            return _error("Meeting link must be an HTTP or HTTPS URL up to 500 characters.", 400)
        _check_overlap(profile.id, starts_at, ends_at)
        slot = ExaminationSlot(
            examination_id=exam.id,
            examiner_id=profile.id,
            starts_at=starts_at,
            ends_at=ends_at,
            capacity=capacity,
            available_seats=capacity,
            status="available",
            meeting_link=meeting_link,
        )
        db.session.add(slot)
        db.session.commit()
        return jsonify(item=_slot_payload(slot)), 201
    except ValueError as error:
        db.session.rollback()
        return _error(str(error))
    except IntegrityError:
        db.session.rollback()
        return _error("The slot could not be saved because of a data conflict.", 409)


def _owned_slot(profile, slot_id):
    slot = db.session.get(ExaminationSlot, slot_id)
    if slot is None:
        return None, _error("Examination slot not found.", 404)
    if slot.examiner_id != profile.id:
        return None, _error("You can only manage your own examination slots.", 403)
    if not _slot_edit_is_open(slot.examination, _now_local()):
        return None, _error("Slots can only be changed before student booking starts.", 409)
    return slot, None


@examiner_bp.patch("/slots/<int:slot_id>")
@examiner_role
@active_examiner
@csrf_protected
def update_slot(profile, slot_id):
    slot, error = _owned_slot(profile, slot_id)
    if error:
        return error
    if slot.bookings:
        return _error("A slot with booking history cannot be edited.", 409)
    data = _data()
    try:
        starts_at = _parse_datetime(data.get("starts_at", slot.starts_at), "Start time")
        ends_at = _parse_datetime(data.get("ends_at", slot.ends_at), "End time")
        if starts_at <= _now_local() or ends_at <= starts_at:
            return _error("Choose a future start time and an end time after it.", 400)
        capacity = _integer(data.get("capacity", slot.capacity), "Capacity", 1, 100)
        meeting_link = str(data.get("meeting_link", slot.meeting_link or "")).strip() or None
        if meeting_link and (len(meeting_link) > 500 or not meeting_link.startswith(("https://", "http://"))):
            return _error("Meeting link must be an HTTP or HTTPS URL up to 500 characters.", 400)
        _check_overlap(profile.id, starts_at, ends_at, exclude_slot_id=slot.id)
        slot.starts_at = starts_at
        slot.ends_at = ends_at
        slot.capacity = capacity
        slot.available_seats = capacity
        slot.meeting_link = meeting_link
        slot.status = "available"
        db.session.commit()
        return jsonify(item=_slot_payload(slot))
    except ValueError as error:
        db.session.rollback()
        return _error(str(error))


@examiner_bp.delete("/slots/<int:slot_id>")
@examiner_role
@active_examiner
@csrf_protected
def delete_slot(profile, slot_id):
    slot, error = _owned_slot(profile, slot_id)
    if error:
        return error
    if slot.bookings:
        return _error("A slot with booking history cannot be removed.", 409)
    db.session.delete(slot)
    db.session.commit()
    return jsonify(message="Examination slot removed.")


@examiner_bp.get("/bookings")
@examiner_role
@active_examiner
def list_bookings(profile):
    bookings = db.session.scalars(
        db.select(Booking)
        .join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .where(ExaminationSlot.examiner_id == profile.id)
        .order_by(ExaminationSlot.starts_at, Booking.booked_at)
    ).all()
    return jsonify(items=[_booking_payload(booking) for booking in bookings])


@examiner_bp.post("/bookings/<int:booking_id>/evaluation")
@examiner_role
@active_examiner
@csrf_protected
def submit_evaluation(profile, booking_id):
    booking = db.session.get(Booking, booking_id)
    if booking is None:
        return _error("Booking not found.", 404)
    if booking.slot.examiner_id != profile.id:
        return _error("You can only evaluate students booked into your own slots.", 403)
    if booking.slot.status == "cancelled":
        return _error("Students in a cancelled slot cannot be evaluated from that slot.", 409)
    if booking.status not in {"booked", "completed"}:
        return _error("This booking is not eligible for evaluation.", 409)
    if booking.evaluation and booking.evaluation.status in {"submitted", "published"}:
        return _error("An evaluation has already been submitted for this booking.", 409)

    criteria = {item.id: item for item in booking.examination.rubrics}
    if not criteria:
        return _error("This examination has no rubric criteria configured.", 409)
    data = _data()
    submitted = data.get("scores")
    if not isinstance(submitted, list) or len(submitted) != len(criteria):
        return _error("Submit a mark for every rubric criterion.")

    marks_by_id = {}
    total = Decimal("0")
    try:
        for score in submitted:
            if not isinstance(score, dict):
                return _error("Each rubric score must include a criterion and mark.")
            rubric_id = _integer(score.get("rubric_id"), "Rubric criterion")
            rubric = criteria.get(rubric_id)
            if rubric is None or rubric_id in marks_by_id:
                return _error("The submitted rubric criteria do not match this examination.")
            marks = _marks(score.get("marks"), rubric.criterion_name, Decimal(str(rubric.maximum_marks)))
            criterion_remarks = str(score.get("remarks", "")).strip()
            if len(criterion_remarks) > 1000:
                return _error("Criterion remarks must be 1000 characters or fewer.")
            marks_by_id[rubric_id] = (rubric, marks, criterion_remarks or None)
            total += marks
        if total > Decimal(str(booking.examination.maximum_marks)):
            return _error("The total cannot exceed the examination's maximum marks.")
    except ValueError as error:
        return _error(str(error))

    remarks = str(data.get("remarks", "")).strip()
    if len(remarks) > 4000:
        return _error("Overall remarks must be 4000 characters or fewer.")
    evaluation = booking.evaluation
    if evaluation is None:
        evaluation = Evaluation(
            booking=booking,
            student_id=booking.student_id,
            examiner_id=profile.id,
        )
        db.session.add(evaluation)
    evaluation.examiner_id = profile.id
    evaluation.total_marks = total
    evaluation.remarks = remarks or None
    evaluation.evaluated_at = datetime.now().astimezone()
    evaluation.status = "submitted"
    previous_status = booking.status
    evaluation.scores.clear()
    for rubric, marks, criterion_remarks in marks_by_id.values():
        evaluation.scores.append(EvaluationScore(
            rubric_id=rubric.id,
            criterion_name=rubric.criterion_name,
            maximum_marks=rubric.maximum_marks,
            marks=marks,
            remarks=criterion_remarks,
        ))
    booking.status = "completed"
    db.session.add(BookingHistory(
        booking_id=booking.id,
        actor_user_id=profile.id,
        action="evaluated",
        from_status=previous_status,
        to_status="completed",
        from_slot_id=booking.slot_id,
        to_slot_id=booking.slot_id,
        details="Examiner submitted a rubric-based evaluation.",
    ))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return _error("Evaluation could not be saved. Refresh and try again.", 409)
    return jsonify(item=_booking_payload(booking))
