"""Session authentication and role-based access for the portal."""

import re
import secrets
from functools import wraps

from flask import Blueprint, current_app, jsonify, request, session
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from app import db
from app.models import User

auth_bp = Blueprint("auth", __name__)
EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
ALLOWED_ROLES = {"admin", "examiner", "student"}


def dashboard_for(role):
    if role not in ALLOWED_ROLES:
        return "/login"
    return f"/dashboard/{role}"


def current_user():
    user_id = session.get("user_id")
    if user_id is None:
        return None
    user = db.session.get(User, user_id)
    if user is None or not user.is_active:
        session.clear()
        return None
    return user


def user_payload(user):
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
    }


def csrf_protected(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        expected = session.get("csrf_token")
        supplied = request.headers.get("X-CSRF-Token", "")
        if not expected or not supplied or not secrets.compare_digest(expected, supplied):
            return jsonify(error="Your session expired. Refresh the page and try again."), 400
        return view(*args, **kwargs)

    return wrapped


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if current_user() is None:
            return jsonify(error="Authentication is required."), 401
        return view(*args, **kwargs)

    return wrapped


def roles_required(*roles):
    def decorate(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user = current_user()
            if user is None:
                return jsonify(error="Authentication is required."), 401
            if user.role not in roles:
                return jsonify(error="You do not have permission to access this resource."), 403
            return view(*args, **kwargs)

        return wrapped

    return decorate


@auth_bp.get("/api/auth/csrf")
def csrf_token():
    token = session.get("csrf_token")
    if token is None:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return jsonify(csrf_token=token)


@auth_bp.post("/api/auth/register")
@csrf_protected
def register():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email", "")).strip().lower()
    full_name = str(data.get("full_name", "")).strip()
    password = str(data.get("password", ""))

    if not EMAIL_PATTERN.fullmatch(email) or len(email) > 255:
        return jsonify(error="Enter a valid email address."), 400
    if not full_name or len(full_name) > 160:
        return jsonify(error="Name is required and must be 160 characters or fewer."), 400
    if len(password) < 12:
        return jsonify(error="Password must be at least 12 characters."), 400

    # Role is deliberately fixed: only students may self-register.
    student = User(
        email=email,
        password_hash=generate_password_hash(password),
        role="student",
        full_name=full_name,
    )
    db.session.add(student)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify(error="An account with this email already exists."), 409

    current_app.logger.info("Student account registered: user_id=%s", student.id)
    return jsonify(
        message="Account created. You can now sign in.",
        redirect_url="/login?registered=1",
    ), 201


@auth_bp.post("/api/auth/login")
@csrf_protected
def login():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    user = db.session.scalar(db.select(User).where(User.email == email)) if email else None

    if (user is None or not user.is_active
            or not check_password_hash(user.password_hash, password)):
        return jsonify(error="Email or password is incorrect."), 401

    session.clear()
    session.permanent = True
    session["user_id"] = user.id
    session["csrf_token"] = secrets.token_urlsafe(32)
    return jsonify(
        user=user_payload(user),
        csrf_token=session["csrf_token"],
        redirect_url=dashboard_for(user.role),
    )


@auth_bp.get("/api/auth/me")
@login_required
def me():
    user = current_user()
    return jsonify(user=user_payload(user), dashboard_url=dashboard_for(user.role))


@auth_bp.post("/api/auth/logout")
@csrf_protected
@login_required
def logout():
    session.clear()
    return jsonify(message="You have signed out.", redirect_url="/login")


@auth_bp.get("/api/dashboard/admin")
@roles_required("admin")
def admin_dashboard():
    return jsonify(message="Admin dashboard", user=user_payload(current_user()))


@auth_bp.get("/api/dashboard/examiner")
@roles_required("examiner")
def examiner_dashboard():
    return jsonify(message="Examiner dashboard", user=user_payload(current_user()))


@auth_bp.get("/api/dashboard/student")
@roles_required("student")
def student_dashboard():
    return jsonify(message="Student dashboard", user=user_payload(current_user()))
