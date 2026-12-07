"""Flask application factory and database initialization."""

import os
import secrets
from pathlib import Path
from datetime import timedelta

from flask import Flask, redirect, render_template, session, url_for
from flask_caching import Cache
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()
cache = Cache()


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_urlsafe(48),
        SQLALCHEMY_DATABASE_URI=os.environ.get(
            "DATABASE_URL", f"sqlite:///{Path(app.instance_path) / 'examination.db'}"
        ),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "").lower() == "true",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        CACHE_TYPE=os.environ.get("CACHE_TYPE", "RedisCache"),
        CACHE_REDIS_URL=os.environ.get("CACHE_REDIS_URL", "redis://localhost:6379/2"),
        CACHE_DEFAULT_TIMEOUT=int(os.environ.get("CACHE_DEFAULT_TIMEOUT", "300")),
        CACHE_KEY_PREFIX="examination-portal-v2:",
        RUBRIC_CACHE_TIMEOUT=int(os.environ.get("RUBRIC_CACHE_TIMEOUT", "300")),
        CELERY_BROKER_URL=os.environ.get("CELERY_BROKER_URL", "redis://localhost:6379/0"),
        CELERY_RESULT_BACKEND=os.environ.get("CELERY_RESULT_BACKEND", "redis://localhost:6379/1"),
        CELERY_TIMEZONE=os.environ.get("CELERY_TIMEZONE", "Asia/Kolkata"),
        EXPORTS_DIR=os.environ.get("EXPORTS_DIR"),
        SMTP_HOST=os.environ.get("SMTP_HOST"),
        SMTP_PORT=int(os.environ.get("SMTP_PORT", "587")),
        SMTP_USERNAME=os.environ.get("SMTP_USERNAME"),
        SMTP_PASSWORD=os.environ.get("SMTP_PASSWORD"),
        SMTP_FROM=os.environ.get("SMTP_FROM"),
        SMTP_USE_TLS=os.environ.get("SMTP_USE_TLS", "true").lower() == "true",
        SMTP_USE_SSL=os.environ.get("SMTP_USE_SSL", "false").lower() == "true",
    )
    if test_config:
        app.config.update(test_config)

    db.init_app(app)
    cache.init_app(app)

    # Import models before create_all so SQLAlchemy knows every table.
    from app import models  # noqa: F401

    with app.app_context():
        db.create_all()

    from app.auth import auth_bp
    from app.admin import admin_bp
    from app.examiner import examiner_bp
    from app.student import student_bp
    from app.jobs import jobs_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(examiner_bp)
    app.register_blueprint(student_bp)
    app.register_blueprint(jobs_bp)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/")
    def index():
        user = _current_user()
        if user:
            return redirect(_dashboard_path(user.role))
        return redirect(url_for("auth.login_page"))

    @app.get("/login")
    def login_page():
        if _current_user():
            return redirect(_dashboard_path(_current_user().role))
        return render_template("auth.html", page_mode="login")

    @app.get("/register")
    def register_page():
        if _current_user():
            return redirect(_dashboard_path(_current_user().role))
        return render_template("auth.html", page_mode="register")

    @app.get("/dashboard/<role>")
    def dashboard_page(role):
        user = _current_user()
        if not user:
            return redirect(url_for("auth.login_page"))
        if role != user.role:
            return redirect(_dashboard_path(user.role))
        if user.role == "admin":
            return render_template("admin.html", user=user)
        if user.role == "examiner":
            return render_template("examiner.html", user=user)
        return render_template("student.html", user=user)

    return app


def _current_user():
    """Return the active session user, clearing sessions for disabled accounts."""
    from app.models import User

    user_id = session.get("user_id")
    if user_id is None:
        return None
    user = db.session.get(User, user_id)
    if user is None or not user.is_active:
        session.clear()
        return None
    return user


def _dashboard_path(role):
    return f"/dashboard/{role}"
