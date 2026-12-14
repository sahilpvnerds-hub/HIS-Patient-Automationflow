# HIS Patient Flow — Hospital Patient Flow Automation & Code Quality Monitoring

A Django REST API for an outpatient hospital journey, with database-backed workflow control,
role-based access, an automated test suite, a GitHub Actions quality gate, de-duplicated QA
alert e-mails and a QA dashboard.

```
Registration → Appointment → Check-in / Queue → Consultation → Diagnosis → Prescription
            → Lab request → Lab results → Billing → Payment → Discharge
```

> All names, numbers and records in this repository (seed data, tests, examples, Postman) are
> fictitious. Never load real patient information into a development or test environment.

---

## Contents

1. [Stack](#stack)
2. [Quick start (Docker)](#quick-start-docker)
3. [Local development](#local-development)
4. [Configuration](#configuration)
5. [Roles & data isolation](#roles--data-isolation)
6. [Patient journey & state machine](#patient-journey--state-machine)
7. [API conventions](#api-conventions)
8. [Endpoint reference](#endpoint-reference)
9. [Request / response examples](#request--response-examples)
10. [Testing](#testing)
11. [CI/CD pipeline](#cicd-pipeline)
12. [QA e-mail alerts](#qa-e-mail-alerts)
13. [QA dashboard](#qa-dashboard)
14. [Postman](#postman)
15. [Project structure](#project-structure)

Further reading: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ·
[docs/MESSAGING_AND_CACHING.md](docs/MESSAGING_AND_CACHING.md) (RabbitMQ + Valkey, demo steps) ·
[docs/TECHNICAL_REVIEW.md](docs/TECHNICAL_REVIEW.md)

---

## Stack

| Concern | Choice |
|---|---|
| Language / framework | Python 3.12+, Django 5.2, Django REST Framework 3.18 |
| Database | PostgreSQL 16 (row locks, partial unique indexes, check constraints) |
| Auth | JWT (SimpleJWT) with refresh rotation + blacklist on logout |
| API docs | drf-spectacular — Swagger UI `/api/docs/`, ReDoc `/api/redoc/`, schema `/api/schema/` |
| Tests | pytest, pytest-django, factory-boy, freezegun, coverage (branch) |
| Quality | Ruff, Black, Bandit, `manage.py check`, `makemigrations --check` |
| CI | GitHub Actions (`.github/workflows/django-ci.yml`) — no automatic deployment |
| E-mail | SMTP (credentials only from environment / GitHub Secrets); Mailpit locally |
| Messaging | RabbitMQ 4 (quorum queues) via transactional outbox; workers for patient e-mails, live stats, security alerts |
| Cache | Valkey 8 (availability, JWT user lookup, login lockout, shared rate limits); fails open to PostgreSQL |
| Runtime | Docker, gunicorn, whitenoise |

---

## Quick start (Docker)

```bash
cp .env.example .env            # set DJANGO_SECRET_KEY, POSTGRES_PASSWORD, RABBITMQ_PASSWORD, VALKEY_PASSWORD
docker compose up --build       # db + web + mailpit + rabbitmq + valkey + relay + worker
```

| URL | What |
|---|---|
| http://localhost:8000/api/docs/ | Swagger UI |
| http://localhost:8000/health/ | Health probe (checks the database) |
| http://localhost:8000/qa/ | QA dashboard (admin / staff login) |
| http://localhost:8025 | Mailpit inbox — every e-mail the stack sends lands here |
| http://localhost:15672 | RabbitMQ management UI (queues, message rates) |

Host ports are configurable: `WEB_PORT=8010 MAILPIT_UI_PORT=8026 MAILPIT_SMTP_PORT=1026 docker compose up`.

Seed fictitious demo accounts and catalogue data (passwords are never hard-coded — supply one or
let the command generate and print a random one):

```bash
docker compose exec -e DEMO_USER_PASSWORD='choose-a-password' web python manage.py seed_demo_data --force
```

Accounts created: `demo.admin`, `demo.reception`, `demo.nurse`, `demo.lab`, `demo.billing`,
`demo.dr.mehta`, `demo.dr.rao`, `demo.patient` (portal account of the first demo patient).
`--force` is required because the container runs production settings (`DEBUG=False`).

---

## Local development

```bash
python -m venv .venv && . .venv/Scripts/activate      # Windows Git Bash; use bin/ on Linux/macOS
pip install -r requirements-dev.txt
cp .env.example .env                                    # point POSTGRES_* at your database
python manage.py migrate
python manage.py seed_demo_data
python manage.py runserver
```

`manage.py` uses `config.settings.dev`; `wsgi`/`asgi` default to `config.settings.prod`.
Set `DB_ENGINE=sqlite` for a quick run without PostgreSQL (tests of row locking/concurrency
need PostgreSQL).

---

## Configuration

All configuration is via environment variables — see [`.env.example`](.env.example) for the
full list. Key ones:

| Variable | Purpose |
|---|---|
| `DJANGO_SECRET_KEY` | Required in production. `JWT_SIGNING_KEY` optional (defaults to it). |
| `POSTGRES_DB/USER/PASSWORD/HOST/PORT` | Database connection |
| `SMTP_HOST/PORT/USERNAME/PASSWORD/USE_TLS/USE_SSL` | Outgoing mail |
| `ALERT_EMAIL_FROM`, `ALERT_EMAIL_TO` | QA alert sender / comma-separated recipients |
| `ALERT_DEDUP_WINDOW_HOURS` (24), `ALERT_SEND_SUCCESS` (false) | Alert behaviour |
| `GITHUB_REPOSITORY`, `GITHUB_TOKEN` | Live build status on the QA dashboard |
| `QA_INGEST_TOKEN` | Shared secret allowing CI to upload results to the dashboard |
| `BILLING_TAX_RATE` (0.00), `MAX_ADVANCE_BOOKING_DAYS` (90), `LAB_REPORT_MAX_UPLOAD_MB` (5) | Business rules |
| `THROTTLE_ANON/USER/LOGIN` | Rate limits (login is throttled separately) |

`.env` is git-ignored. Production settings enforce HTTPS redirect, HSTS, secure cookies,
`X-Frame-Options: DENY` and `nosniff`.

---

## Roles & data isolation

| Role | Can |
|---|---|
| `ADMIN` | Everything, user/doctor management, catalogues, QA dashboard, e-mail logs |
| `RECEPTIONIST` | Register/update patients, book/cancel appointments, check-in, queue |
| `DOCTOR` | Own queue, consultations, diagnoses, notes, prescriptions, lab orders, discharge — **only for patients booked with them** |
| `NURSE` | Read clinical records, check-in, queue, discharge requests |
| `LAB_TECHNICIAN` | Lab worklist: sample → processing → results → report; no patient registry browsing |
| `BILLING_CLERK` | Invoices, payments, final billing validation |
| `PATIENT` | Their **own** record, appointments (self-booking/cancel), lab reports once released, invoices, payments, discharges |

Out-of-scope records return **404** (not 403) so their existence is not disclosed. Role
violations return **403** `permission_denied`.

---

## Patient journey & state machine

Every appointment creates a **Visit**; all modules move the visit through one validated state
machine (`apps/workflow/services.py`) inside a database transaction, writing an `ActivityLog`
row for every step.

```
SCHEDULED ──► CHECKED_IN ──► IN_CONSULTATION ──► CONSULTATION_COMPLETED ──► BILLED ──► PAID ──► DISCHARGED
    │              │                 │                    │                    ▲
    ▼              ▼                 ▼                    ▼                    │
CANCELLED      CANCELLED        LAB_PENDING ◄────────► LAB_COMPLETED ──────────┘
```

`GET /api/v1/workflow/state-machine/` returns the live transition table. Invalid jumps
(e.g. billing before the consultation, or discharge before payment) are rejected with
**409** `invalid_transition` and the list of allowed next stages.

Duplicate prevention is enforced in the service layer **and** by the database:

| Duplicate | Guard |
|---|---|
| Patient | mobile unique; same name + DOB → 409 `duplicate_patient` |
| Appointment | partial unique indexes on (doctor, date, time) and (patient, date, time) for active bookings; doctor row lock |
| Check-in / consultation / invoice / discharge | one-to-one with the visit |
| Payment | required `Idempotency-Key` (unique) + unique transaction reference per method; invoice row lock; DB check `amount_paid ≤ total` |
| Discharge confirmation | status check under row lock → 409 `duplicate_discharge` |

---

## API conventions

* Base path **`/api/v1/`**; JSON in and out; `Authorization: Bearer <access token>`.
* Every response uses one envelope:

  ```json
  { "success": true,  "message": "…", "data": { … } }
  { "success": false, "message": "…", "error_code": "duplicate_payment", "errors": { "field": ["…"] } }
  ```

* List endpoints are paginated (`?page=`, `?page_size=` max 100) and add a `pagination` block;
  most support `?search=`, filters and `?ordering=`.
* Status codes: 200/201 success · 400 validation/business rule · 401 unauthenticated ·
  403 role · 404 not found/out of scope · 405 · 409 conflict/duplicate/invalid transition ·
  415 · 429 throttled · 500 (generic message, details only in server logs).
* Every response carries `X-Request-ID`; request logs never include bodies.

---

## Endpoint reference

111 operations — full detail, schemas and "try it out" in Swagger (`/api/docs/`).

| Area | Endpoints |
|---|---|
| Auth | `POST auth/login/` · `POST auth/refresh/` · `POST auth/logout/` · `GET auth/me/` |
| Accounts | `accounts/users/` (CRUD, admin) · `accounts/doctors/` · `PUT doctors/{id}/schedules/` · `doctors/{id}/leaves/` |
| Patients | `patients/` (create, list, `?search=`) · `patients/{PAT-id}/` (GET/PUT/PATCH) · `patients/search/?q=` · `{PAT-id}/history/` · `POST {PAT-id}/status/` |
| Appointments | `appointments/` · `appointments/{id}/` (PATCH = reschedule) · `POST {id}/cancel/` · `doctor-availability/?doctor=&date=` · `history/?patient=` |
| Check-in & queue | `checkins/` · `{id}/status/` · `{id}/token/` · `POST {id}/call/` · `queue/?doctor=&date=` · `POST queue/call-next/` · `waiting/` |
| Consultations | `consultations/` · `{id}/` (PATCH vitals) · `{id}/diagnoses/` · `{id}/notes/` · `POST {id}/complete/` · `doctors/` · `history/` |
| Prescriptions | `prescriptions/` · `{id}/` (PUT/PATCH) · `history/` · `medicines/` |
| Laboratory | `laboratory/tests/` · `laboratory/requests/` · `{id}/tests/` · `{id}/status/` · `{id}/results/` · `{id}/attachment/` · `{id}/report/` · `{id}/report/file/` |
| Billing | `billing/invoices/` · `{id}/items/` · `{id}/status/` · `billing/payments/` (requires `Idempotency-Key`) |
| Discharge | `discharges/` · `{id}/summary/` (GET/PUT) · `{id}/billing-validation/` (GET report / POST clear) · `POST {id}/confirm/` · `history/` |
| Workflow | `workflow/visits/` · `{id}/timeline/` · `workflow/activities/` · `workflow/state-machine/` |
| QA | `qa/summary/` · `qa/runs/` · `POST qa/runs/ingest/` · `qa/modules/` · `qa/failures/` · `qa/alerts/` · `qa/build-status/` |
| Notifications | `notifications/email-logs/` · `POST notifications/test-email/` |
| Messaging | `messaging/status/` (admin) · `messaging/outbox/` (admin) · `messaging/live-stats/?date=` (staff) |

---

## Request / response examples

Captured from a running instance seeded with demo data (tokens shortened).

### Login — `POST /api/v1/auth/login/`

```json
{ "username": "demo.reception", "password": "<password>" }
```
```json
{
  "success": true,
  "message": "Login successful",
  "data": {
    "refresh": "eyJhbGciOiJIUzI1NiIs...<refresh token>",
    "access": "eyJhbGciOiJIUzI1NiIs...<access token>",
    "user": { "id": 2, "username": "demo.reception", "full_name": "Rita Desk", "role": "RECEPTIONIST", "patient_id": null, "doctor_id": null }
  }
}
```

### Register patient — `POST /api/v1/patients/` → 201

```json
{ "first_name": "Riya", "last_name": "Exampleton", "date_of_birth": "1992-03-14", "gender": "FEMALE",
  "mobile": "7894963731", "email": "riya.exampleton@example.test",
  "address": "12 Sample Street, Demo City", "blood_group": "A+" }
```
```json
{
  "success": true,
  "message": "Patient registered successfully",
  "data": {
    "id": 7, "patient_id": "PAT-1007", "full_name": "Riya Exampleton", "date_of_birth": "1992-03-14",
    "age": 34, "gender": "FEMALE", "mobile": "7894963731", "blood_group": "A+",
    "registration_date": "2026-12-10", "status": "ACTIVE", "has_portal_account": false
  }
}
```

### Validation error → 400

```json
{ "first_name": "<script>", "last_name": "", "date_of_birth": "2999-01-01", "gender": "X", "mobile": "123" }
```
```json
{
  "success": false,
  "message": "Patient registration failed",
  "error_code": "validation_error",
  "errors": {
    "first_name": ["Name must start with a letter and contain only letters, spaces, apostrophes, periods or hyphens."],
    "last_name": ["This field may not be blank."],
    "date_of_birth": ["Date of birth cannot be in the future."],
    "gender": ["\"X\" is not a valid choice."],
    "mobile": ["Enter a valid mobile number with 10-15 digits (optionally prefixed with '+')."]
  }
}
```

### Duplicate patient → 409

```json
{
  "success": false,
  "message": "Patient registration failed: duplicate patient detected.",
  "error_code": "duplicate_patient",
  "errors": {
    "mobile": ["A patient with this mobile number is already registered."],
    "non_field_errors": ["A patient with the same name and date of birth is already registered."]
  }
}
```

### Book appointment — `POST /api/v1/appointments/` → 201

```json
{ "patient": "PAT-1007", "doctor": 2, "appointment_date": "2026-12-10", "start_time": "09:00", "reason": "Headache" }
```
```json
{
  "success": true,
  "message": "Appointment booked successfully",
  "data": {
    "id": 2, "appointment_number": "APT-1002",
    "patient": { "patient_id": "PAT-1007", "full_name": "Riya Exampleton" },
    "doctor": { "id": 2, "doctor_code": "DOC-102", "name": "Dr. Kavya Samplerao", "specialization": "Paediatrics" },
    "appointment_date": "2026-12-10", "start_time": "09:00:00", "end_time": "09:15:00",
    "status": "SCHEDULED", "visit_id": 2, "visit_number": "VIS-1002", "visit_stage": "SCHEDULED"
  }
}
```

Same slot again → **409**:

```json
{ "success": false, "message": "Doctor already has an appointment in this time slot.",
  "error_code": "slot_unavailable", "errors": { "start_time": ["This slot is already booked. Choose another slot."] } }
```

### Check-in — `POST /api/v1/checkins/` → 201

```json
{ "appointment": 2 }
```
```json
{
  "success": true,
  "message": "Patient checked in successfully. Queue token TKN-20261210-DOC-102-001",
  "data": {
    "id": 2, "token_number": "TKN-20261210-DOC-102-001", "queue_number": 1, "queue_date": "2026-12-10",
    "status": "WAITING", "patients_ahead": 0, "appointment_number": "APT-1002",
    "visit_number": "VIS-1002", "visit_stage": "CHECKED_IN", "checked_in_at": "2026-12-10T06:09:12.327974Z"
  }
}
```

### Payment — `POST /api/v1/billing/payments/` with `Idempotency-Key: readme-example-1` → 201

```json
{ "invoice": 2, "amount": "200.00", "method": "CASH" }
```
```json
{
  "success": true,
  "message": "Payment processed successfully",
  "data": { "id": 3, "payment_number": "PAY-1003", "invoice_number": "INV-1002", "patient_id": "PAT-1007",
            "amount": "200.00", "method": "CASH", "status": "SUCCESS", "received_by": "Bina Ledger" }
}
```

Retrying with the same key → **409**, nothing is charged twice:

```json
{ "success": false, "message": "Duplicate payment request: this payment has already been processed.",
  "error_code": "duplicate_payment", "errors": { "idempotency_key": ["Already processed as PAY-1003."] } }
```

### Without a token → 401

```json
{ "success": false, "message": "Authentication credentials were not provided.",
  "error_code": "not_authenticated", "errors": { "detail": ["Authentication credentials were not provided."] } }
```

---

## Testing

```bash
pytest                                   # everything (PostgreSQL from .env, test DB auto-created)
pytest tests/api -m critical             # by folder / marker
python scripts/run_qa.py                 # the full CI gate locally (lint, checks, tests, coverage)
python scripts/run_tests_for_changes.py  # only tests for files changed vs origin/main + all critical tests
```

| Suite | Folder | Covers |
|---|---|---|
| API / functional | `tests/api/` | every endpoint: success, validation, business rules, RBAC, pagination/filters |
| Workflow | `tests/workflow/` | full journey through the API (with and without lab, cancellation) |
| Integration | `tests/integration/` | **transaction rollback** at every multi-step operation, DB constraints, **real concurrent double-booking / double-payment** (threads + row locks) |
| Security | `tests/security/` | missing/invalid/expired/tampered/`alg=none`/blacklisted tokens, role matrix, cross-patient isolation, SQL-injection/XSS input, XML bomb/XXE upload, error leakage, headers, throttling |
| Unit | `tests/unit/` | state machine, money rounding, validators, QA parsing/reporting/dedup, SMTP delivery to an in-process SMTP server, management commands |
| API contract | `tests/api/test_api_contract.py` | every endpoint, field, **required flag** and enum value against `tests/snapshots/api_contract.json`; `{}` to every create endpoint must list exactly the required fields |
| Capacity | `tests/api/test_appointment_capacity.py` + integration | 10 places / 10 patients → 11th refused (409); cancellation frees exactly one; 15 simultaneous requests for 10 places → exactly 10 booked |
| Boundary values | `tests/api/test_boundary_values.py` | min−1 / min / max / max+1, 0, negative, huge (10²⁰), wrong type and empty for names, mobile, DOB, vitals, prescription and invoice quantities, prices, payments, discounts, booking window, pagination, IDs |

**Changing the API on purpose.** If you make a field required, remove a field or an enum value,
or change an endpoint, `test_api_contract_matches_approved_snapshot` fails and lists each change
(breaking ones marked `BREAKING`). If the change is intended, approve it and commit the snapshot
so reviewers see it in the PR:

```bash
python scripts/update_api_contract.py --check   # list contract changes, exit 1 if any
python scripts/update_api_contract.py           # approve: rewrite tests/snapshots/api_contract.json
```

Markers: `unit api functional integration workflow security critical contract boundary`.
Time is frozen at Monday 2030-01-07 08:00 UTC (freezegun) so date rules are deterministic.

---

## CI/CD pipeline

`.github/workflows/django-ci.yml` runs on **every push, pull request, merge-queue build** and
manually. It **never deploys**.

| Job | Steps |
|---|---|
| `quality` | install → `manage.py check` → `makemigrations --check` → Ruff → Black → Bandit (JSON artefact) → OpenAPI validation |
| `tests` (PostgreSQL 16 service) | migrate clean DB → pytest API → workflow + integration → security → unit (JUnit + HTML per group) → coverage XML/HTML with **≥ 85 %** gate → job summary + per-test failure annotations → optional upload to the QA dashboard |
| `docker` | `docker build` (not pushed) |
| `notify` | collects every stage outcome, builds the alert, de-duplicates (cache-backed state), e-mails via SMTP secrets |

All checks inside a job run even if an earlier one failed, so one run reports every problem;
any failure fails the job and therefore the workflow. Failed tests appear as annotations on
the PR diff and in the run summary (module, test id, error).

**Protect `main`** so failing checks block merging and a human must approve:

```bash
./scripts/setup_branch_protection.sh <owner>/<repo> main   # requires `gh auth login` as admin
```

Required checks: *Code quality & Django checks*, *Automated tests (PostgreSQL)*,
*Docker image build*; 1 approving review, stale reviews dismissed, admins included, no force
pushes.

### GitHub Secrets

| Secret | Example |
|---|---|
| `SMTP_HOST` | `smtp.example.com` |
| `SMTP_PORT` | `587` (STARTTLS) or `465` (SSL) |
| `SMTP_USERNAME` / `SMTP_PASSWORD` | app-specific credentials |
| `SMTP_USE_TLS` / `SMTP_USE_SSL` | `true` / `false` (optional; inferred from port) |
| `ALERT_EMAIL_FROM` | `his-qa@example.com` |
| `ALERT_EMAIL_TO` | `qa-team@example.com,dev-lead@example.com` |
| `QA_INGEST_URL` / `QA_INGEST_TOKEN` | optional: `https://his.example.com/api/v1/qa/runs/ingest/` + shared token |

Repository **variable** `ALERT_SEND_SUCCESS=true` additionally e-mails successful runs.
If SMTP secrets are absent the notify job logs a warning instead of failing.

---

## QA e-mail alerts

On any failed stage or test the notify job sends:

```
Subject: [HIS QA ALERT] Automated Testing Failed - Appointment Management Module

Project: HIS Patient Flow
GitHub Repository: example/his-patient-flow
Branch: feature/booking-refactor
Commit ID: abc123def
Developer: Demo Developer
Status: FAILED
Failure Timestamp: 2026-12-10 06:02:57 UTC
GitHub Workflow: https://github.com/example/his-patient-flow/actions/runs/1001
Tests: 18 total, 6 passed, 12 failed, 0 errors, 0 skipped

FAILED PIPELINE STAGES
* API Tests: FAILED
  Action: Reproduce locally with the failing test id shown below (`pytest <id> -vv`).

FAILED TEST CASES (12)
Module: Appointment Management
Test Case: test_past_date_rejected
Test Id: tests/api/test_appointments.py::TestCreateAppointment::test_past_date_rejected
Error: AssertionError: Expected HTTP 400 error, got HTTP 201, 'Appointment booked successfully'
...
Action Required: …
```

(a real message, produced by deliberately breaking booking validation and delivered to Mailpit).
Both a plain-text and an HTML part are sent. The **fingerprint** (repository, branch, failed
stages, failed test ids) suppresses identical alerts for 24 h, so a red branch does not spam
the team; a different failure alerts immediately. A copy of every alert is uploaded as a run
artefact; inside the app every send/skip/failure is stored in `EmailNotificationLog`.

Send a test e-mail: `python manage.py send_test_email --to you@example.com` or
`POST /api/v1/notifications/test-email/` (admin).

---

## QA dashboard

* HTML: **`/qa/`** (staff/admin login) — latest run totals, pass rate, coverage, duration,
  GitHub build status, module-wise results, recent failures, e-mail alert history, trend.
* API: `/api/v1/qa/summary/`, `runs/`, `modules/`, `failures/`, `alerts/`, `build-status/`.
* Results arrive from CI (`POST /api/v1/qa/runs/ingest/` with `X-QA-Token`), from
  `python scripts/run_qa.py --ingest`, or `manage.py ingest_test_results --junit reports/junit-*.xml`.
* Live build status uses the GitHub API when `GITHUB_REPOSITORY` (and for private repos
  `GITHUB_TOKEN`, read-only) is set; otherwise the latest ingested CI run.

---

## Postman

`postman/HIS_Patient_Flow.postman_collection.json` (48 requests, full journey + negative
checks) and `postman/HIS_Local.postman_environment.json`. Seed demo data, then:

```bash
npx newman run postman/HIS_Patient_Flow.postman_collection.json \
  -e postman/HIS_Local.postman_environment.json --env-var demoPassword=<password>
```

Run it during clinic hours (Mon–Sat 09:00–17:00 server time) — check-in is only allowed on the
appointment date. Regenerate after API changes with `python scripts/build_postman_collection.py`.

---

## Project structure

```
apps/
  common/         envelope renderer, exception handler, permissions, sequences, middleware, seed command
  accounts/       users, roles, JWT auth, doctors, schedules, leaves
  patients/       registration, search, history, status, row-level scoping selectors
  workflow/       Visit, ActivityLog, the state machine service
  appointments/   availability, booking, rescheduling, cancellation
  checkins/       check-in, queue tokens, queue management
  consultations/  consultations, vitals, ICD-10 diagnoses, clinical notes
  prescriptions/  medicine catalogue, prescriptions
  laboratory/     test catalogue, lab requests, results, report files
  billing/        invoices, items, payments
  discharges/     discharge request, summary, billing clearance, confirmation
  notifications/  e-mail alert service + log, management commands
  qa_dashboard/   test runs, ingestion, dashboard API + HTML page
qa/               framework-free JUnit/coverage parsing, reports, alert building, SMTP, CLI
config/           settings (base/dev/test/prod), urls, wsgi/asgi
tests/            api / workflow / integration / security / unit + factories, builders, fake SMTP
scripts/          run_qa.py, run_tests_for_changes.py, setup_branch_protection.sh, build_postman_collection.py
postman/          collection + environment
docker/           entrypoint
.github/          django-ci.yml, PR template
```
