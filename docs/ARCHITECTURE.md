# Architecture

## Layers

```
HTTP ─► View (DRF ViewSet)            thin: authentication, role check, (de)serialisation
         │  role_permissions = {action: roles}          → apps/common/permissions.RolePermission
         │  get_queryset() → selectors.scope_to_user()  → row-level isolation (404 when out of scope)
         ▼
        Service (apps/<app>/services.py)  business rules, @transaction.atomic, select_for_update
         │
         ├─► apps/workflow/services.transition()   single state machine + ActivityLog
         ├─► apps/common/sequences.next_number()   row-locked human-readable numbers
         ▼
        Models + DB constraints                 last line of defence for duplicates/integrity
```

* **Views never contain business rules.** They validate input with serializers and call one
  service function. Error/success messages per action live in `success_messages` /
  `failure_messages` on the view and are rendered by `EnvelopeJSONRenderer`.
* **Services own transactions.** Each multi-step operation (booking + visit, check-in + queue
  token + stage change, consultation completion + check-in + appointment + stage, invoice +
  stage, final payment + invoice + stage, discharge confirmation + stage) runs in one
  `transaction.atomic()` block. `tests/integration/test_transaction_rollback.py` injects a
  failure into the last step of each and asserts nothing was persisted.
* **Concurrency.** Rows that gate a decision are locked with `select_for_update(of=("self",))`:
  the doctor row while booking, the visit row on every transition, the invoice on payment,
  the discharge on confirmation, the sequence row when numbering. Two threads booking the same
  slot, or paying the same invoice, are tested against real PostgreSQL.
* **Database constraints back every rule that matters**: partial unique indexes on active
  appointments, one-to-one visit relations, unique idempotency keys, `amount_paid <= total`,
  positive payment amounts, schedule `end > start`.

## Workflow engine

`apps/workflow/services.py` holds `ALLOWED_TRANSITIONS` (one dict — the single source of truth,
also served at `/api/v1/workflow/state-machine/`). `transition()` locks the visit, validates
the move, updates `stage` (and `closed_at` for terminal stages) and writes an `ActivityLog`
row with actor, from/to stage, message and metadata. Module services also log non-stage events
(diagnosis added, payment received, prescription updated, …) so a visit timeline is a complete
audit trail.

Stage groups used by modules:

| Group | Stages | Used by |
|---|---|---|
| `ORDERABLE_STAGES` | IN_CONSULTATION, CONSULTATION_COMPLETED, LAB_PENDING, LAB_COMPLETED | prescriptions, lab orders |
| `BILLABLE_STAGES` | CONSULTATION_COMPLETED, LAB_COMPLETED | invoice generation |
| discharge request | CONSULTATION_COMPLETED … PAID | discharge |

Lab orders after a consultation is complete move the visit back to `LAB_PENDING`; when the
last open lab request reaches `REPORT_AVAILABLE` or `CANCELLED` the visit moves to
`LAB_COMPLETED`.

## Error model

`apps/common/exceptions.py` defines `BusinessRuleError` (400), `ConflictError` (409) and
`InvalidTransitionError` (409, `invalid_transition`, includes `allowed_next_stages`). The DRF
exception handler maps every exception — including Django 404/405/415/429, JWT errors, parse
errors and unhandled exceptions — to the `{success:false, message, error_code, errors}`
envelope. Unhandled errors are logged with the request id and returned as a generic 500.
Non-DRF 404/500 on `/api/` paths use the same envelope (`handler404`/`handler500`).

## QA pipeline

```
pytest ──► reports/junit-*.xml, coverage.xml
             │
             ▼
qa/ (pure Python, no Django)                       ┌──► GitHub job summary + ::error annotations
  junit.parse_junit (defusedxml) ──► report.RunSummary ┤
  modules.module_for(nodeid)                       └──► alerts.build_alert ──► DedupStore ──► SMTP
             │
             ▼ (optional)
Django: notifications.send_qa_alert (DB dedup + EmailNotificationLog)
        qa_dashboard.ingest_summary  ──► TestRun / TestCaseRecord ──► /qa/ and /api/v1/qa/
```

The `qa` package runs in the CI notify job without installing Django or touching a database.
The same code is reused by the Django management commands and the ingest API, so CI, local
runs and the dashboard agree on totals, module mapping and alert content.

## Security controls

| Control | Where |
|---|---|
| JWT access 30 min / refresh 1 day, rotation, blacklist on logout | `SIMPLE_JWT`, `LogoutView` |
| Login throttling separate from general throttles | `apps/common/throttling.LoginThrottle` |
| Role checks per action, default deny | `RolePermission` |
| Row-level scoping (doctor ↔ own patients, patient ↔ self) | `apps/patients/selectors.scope_to_user` |
| Input validation (names, mobile, ICD-10, dates, vitals ranges, file magic bytes + size) | serializers, `apps/common/validators.py`, lab services |
| Uploaded XML parsed with defusedxml (no entity expansion / XXE) | `qa/junit.py` |
| QA ingest token compared in constant time | `hmac.compare_digest` |
| No secrets in code; prod refuses to start without `DJANGO_SECRET_KEY` | `config/settings/prod.py` |
| HTTPS redirect, HSTS, secure cookies, nosniff, X-Frame DENY | `config/settings/prod.py` |
| Request logging without bodies, request ids | `RequestLogMiddleware` |
| Non-root container user | `Dockerfile` |
