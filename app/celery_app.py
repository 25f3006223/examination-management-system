"""Celery application and scheduled job configuration."""

import os

from celery import Celery
from celery.schedules import crontab

from app import create_app


flask_app = create_app()
celery_app = Celery(
    flask_app.import_name,
    broker=flask_app.config["CELERY_BROKER_URL"],
    backend=flask_app.config["CELERY_RESULT_BACKEND"],
    include=["app.tasks"],
)
celery_app.conf.update(
    timezone=flask_app.config["CELERY_TIMEZONE"],
    enable_utc=True,
    beat_schedule={
        "daily-examination-reminders": {
            "task": "app.tasks.send_exam_reminders",
            "schedule": crontab(hour=8, minute=0),
        },
        "monthly-examination-report": {
            "task": "app.tasks.generate_monthly_report",
            "schedule": crontab(day_of_month=1, hour=8, minute=15),
        },
    },
)


class FlaskContextTask(celery_app.Task):
    abstract = True

    def __call__(self, *args, **kwargs):
        with flask_app.app_context():
            return self.run(*args, **kwargs)


celery_app.Task = FlaskContextTask


def exports_directory():
    configured = os.environ.get("EXPORTS_DIR")
    path = configured or os.path.join(flask_app.instance_path, "exports")
    os.makedirs(path, exist_ok=True)
    return path
