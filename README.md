# Examination Management Portal

The Examination Management Portal helps administrators manage courses and
examinations, examiners manage assessment slots and evaluations, and students
book examinations and view results. The project uses Flask, SQLite, Vue, and
Bootstrap and is being built milestone by milestone. The current foundation
includes the database schema, administrator initializer, session authentication,
student registration, and role-specific workspaces for administrators and
examiners.

## Project report

- [View the project report (PDF)](Examination_Management_Portal_Project_Report.pdf)
- [Download the editable report (DOCX)](Examination_Management_Portal_Project_Report.docx)

## Requirements

- Python 3.10 or newer
- pip

## Initialize the database

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

export ADMIN_EMAIL="admin@example.com"
export ADMIN_PASSWORD="use-a-unique-password-of-at-least-12-characters"
export SECRET_KEY="generate-a-long-random-value-for-this-installation"
python -m scripts.init_db
```

The database is created at `instance/examination.db`. The initializer is safe to
run more than once: it creates the administrator only if one does not exist.
The password is stored as a hash. Keep `.env` files, database files, and real
credentials out of version control.

## Schema in this milestone

- `User` holds the shared Admin, Examiner, and Student identity fields.
- `Course` has many `Examination` records.
- Each `Examination` has rubric criteria and examiner-created time slots.
- `ExaminerProfile` extends an examiner's `User` record and owns their slots.
- `ExaminerAssignment` connects an approved examiner to examinations they may
  schedule and evaluate.
- `Booking` joins a student, examination, and slot; a database constraint limits
  each student to one booking per examination.
- `BookingHistory` records booking, cancellation, rescheduling, examiner
  reassignment, evaluation, and result publication events.
- `ExaminationHistory` records creation and lifecycle status transitions.
- `Evaluation` stores the result for a booking, including marks and remarks;
  `EvaluationScore` preserves each rubric criterion's submitted score.

The tables are created from SQLAlchemy models when the Flask app starts; no
manual database setup is required.

## Background jobs: Celery and Redis

Install the Python dependencies and start Redis. Celery uses Redis database 0
as the broker and database 1 as the task result backend by default. Override
`CELERY_BROKER_URL` or `CELERY_RESULT_BACKEND` when Redis runs elsewhere.

Run these in separate terminals after Redis is available:

```bash
celery -A app.celery_app:celery_app worker --loglevel=INFO
celery -A app.celery_app:celery_app beat --loglevel=INFO
```

Keep a single Celery Beat process running for this schedule. The daily reminder
job runs at 08:00 and emails students with a booked examination in the next 24
hours. The monthly report job runs on the first day of each month at 08:15 and
creates an HTML report for the previous month. Both use `CELERY_TIMEZONE`,
which defaults to `Asia/Kolkata`.

Configure SMTP to send reminders:

```bash
export SMTP_HOST="smtp.example.com"
export SMTP_PORT="587"
export SMTP_USERNAME="your-smtp-username"
export SMTP_PASSWORD="your-smtp-password"
export SMTP_FROM="Examination Portal <noreply@example.com>"
export SMTP_USE_TLS="true"
export SMTP_USE_SSL="false"
```

If SMTP is not configured, the reminder task reports that it skipped delivery.
CSV exports and monthly report files are saved under `instance/exports` by
default. Admins, examiners, and students can request CSV exports from their
dashboards; exports are scoped to the signed-in user's role and a notification
with a download link appears when the job finishes. Monthly report links also
appear in the Admin dashboard.

## Redis API caching

Flask-Caching stores ordered examination rubric payloads in Redis database 2 by
default (`CACHE_REDIS_URL=redis://localhost:6379/2`). Cache entries expire after
five minutes. Creating, editing, or removing a rubric invalidates its
examination's entry immediately. Set `RUBRIC_CACHE_TIMEOUT` to change the
expiry, or `CACHE_REDIS_URL` to use a different Redis connection. Cache errors
are logged and the request falls back to the database so the portal remains
usable while Redis is unavailable.

## Start the Flask app

```bash
flask --app 'app:create_app' run --debug
```

The Flask app generates an in-memory secret key if `SECRET_KEY` is not set. Set
your own long random value to keep sessions valid across restarts. For HTTPS
deployment, set `COOKIE_SECURE=true`; leave it unset for local HTTP development.

## Authentication and roles

- Students can register from `/register`; the registration endpoint always
  assigns the `student` role and does not accept a caller-supplied role.
- Admins and examiners sign in at `/login`. Admin accounts are created by the
  database initializer; examiner accounts are provisioned by an administrator.
- Successful login redirects to `/dashboard/admin`, `/dashboard/examiner`, or
  `/dashboard/student` according to the account role.
- Dashboard pages and `/api/dashboard/<role>` endpoints enforce the signed-in
  account's role. Sessions use HTTP-only, SameSite cookies, with CSRF tokens on
  state-changing authentication requests.
- Sign out from a dashboard to clear the session.

## Administrator dashboard

Sign in with the pre-created Admin account and open `/dashboard/admin`. The
dashboard provides:

- Overview counts for courses, examinations, examiners, students, slots, and
  bookings, plus pending examiner approvals.
- Course create, edit, deactivate, and safe removal operations.
- Examination setup and editing, including course, type, duration, marks,
  instructions, slot-creation dates, booking dates, and lifecycle status.
- Rubric criterion create, edit, and remove operations.
- Examiner account creation, approval, deactivation, and reactivation. New
  examiner accounts start inactive and pending approval.
- Student account listing and activation controls.
- Slot listing and examiner reassignment, plus booking rescheduling to an
  available slot for the same examination.
- Result publication controls for submitted evaluations.
- A combined search over students, examiners, examinations, and bookings;
  booking history includes status and any recorded evaluation result.

Admin JSON resources are under `/api/admin`. They require an active Admin
session; state-changing calls require the session CSRF token in the
`X-CSRF-Token` header. Role-specific summary endpoints are
`/api/dashboard/admin`, `/api/dashboard/examiner`, and
`/api/dashboard/student`.

Courses with examinations cannot be deleted, and examinations with bookings
cannot be deleted, so their associated history remains available. Deactivate a
course or close an examination to retire it instead. Slot creation and student
booking are controlled through examination lifecycle phases; their date ranges
must be configured first, and booking cannot open until an examination slot
exists.

## Examiner dashboard and slot management

An Admin assigns examinations to approved examiners from the examination setup
panel. An examiner signs in at `/login` and is redirected to
`/dashboard/examiner`. The dashboard shows assigned examinations, slot and
booking totals, pending evaluations, and the examiner's booked students.

Examiners can create slots only for an assigned examination while its slot
creation phase and configured date window are open. They can edit or remove
their own slots only before student booking starts and before the slot has
booking history. Overlapping active slots for the same examiner are rejected.
Evaluation is limited to students booked into slots assigned to that examiner.
Every rubric criterion must receive a mark within its configured maximum; the
calculated total cannot exceed the examination's maximum marks. Submitted
criterion scores and remarks are retained with the evaluation record.

Examiner JSON resources are under `/api/examiner` and require an active,
approved Examiner session. Mutating requests require the session CSRF token in
the `X-CSRF-Token` header.

## Student dashboard and slot booking

Students sign in at `/login` and are redirected to `/dashboard/student`. Their
dashboard supports profile updates, examination search and filters, available
slot viewing, booking, cancellation before the configured booking deadline,
upcoming schedules, booking activity history, and published evaluation results.

Booking checks run on the server: the examination booking window must be open,
the slot must be in the future and have capacity, and a student cannot hold two
bookings for the same examination. Cancelling releases the seat and records the
activity; a cancelled booking can be rebooked, with both actions retained in
its history. Results and rubric feedback remain hidden until an Admin publishes
them from the Bookings & history panel.

Student JSON resources are under `/api/student`. They require the signed-in
student's own session; state-changing requests also require the session CSRF
token in the `X-CSRF-Token` header.

### Prepare local video demo slots

After creating the `Portal Project Viva` examination and assigning an
examiner, run `python -m scripts.prepare_video_demo`. The helper preserves
existing records, ensures three future slots with seats available, and opens
the booking window for 14 days. It creates no accounts and does not add
bookings.

## Examination booking history and evaluation tracking

Booking activity records include status transitions, the affected slot, the
actor, and a timestamp. Admins can inspect all booking history and examination
lifecycle changes; examiners can inspect activity for bookings in their slots;
students can inspect only their own history. Slot examiner changes and booking
reschedules are recorded without discarding prior booking events. Evaluation
records retain criterion marks and remarks, and students see them only after
an administrator publishes the result.
