"""Small, fail-open caches for frequently read portal data."""

from flask import current_app

from app import cache, db
from app.models import ExaminationRubric


def _rubric_cache_key(examination_id):
    return f"rubric-payload:v1:{examination_id}"


def get_rubric_payload(examination_id):
    """Return ordered rubric JSON data, using Redis when it is available."""
    key = _rubric_cache_key(examination_id)
    try:
        cached = cache.get(key)
        if cached is not None:
            return cached
    except Exception as error:
        current_app.logger.warning("Rubric cache read failed; querying the database: %s", error)

    rows = db.session.scalars(
        db.select(ExaminationRubric)
        .where(ExaminationRubric.examination_id == examination_id)
        .order_by(ExaminationRubric.position, ExaminationRubric.id)
    ).all()
    payload = [{
        "id": item.id,
        "examination_id": item.examination_id,
        "criterion_name": item.criterion_name,
        "maximum_marks": float(item.maximum_marks),
        "weightage": float(item.weightage),
        "description": item.description or "",
        "position": item.position,
    } for item in rows]
    try:
        cache.set(key, payload, timeout=current_app.config["RUBRIC_CACHE_TIMEOUT"])
    except Exception as error:
        current_app.logger.warning("Rubric cache write failed; serving database data: %s", error)
    return payload


def invalidate_rubric_payload(examination_id):
    """Remove a rubric entry after an administrator changes its criteria."""
    try:
        cache.delete(_rubric_cache_key(examination_id))
    except Exception as error:
        current_app.logger.warning("Rubric cache invalidation failed: %s", error)
