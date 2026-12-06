# Examination Management Portal

The Examination Management Portal helps administrators manage courses and
examinations, examiners manage assessment slots and evaluations, and students
book examinations and view results. The project uses Flask, SQLite, Vue, and
Bootstrap and is being built milestone by milestone. The current foundation
includes the database schema, administrator initializer, session authentication,
student registration, and role-specific workspaces.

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
- `Booking` joins a student, examination, and slot; a database constraint limits
  each student to one booking per examination.
- `Evaluation` stores the result for a booking, including marks and remarks.

The tables are created from SQLAlchemy models when the Flask app starts; no
manual database setup is required.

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

The current dashboards are role-specific landing pages. Examination management
workflows are added in later milestones.
