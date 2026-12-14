# Technical Review — HIS Patient Flow

Review date: 2026-12-10. Every result below was produced by an actual run on this date; anything
not executed is listed under **Not yet verified**.

## 1. Scope delivered

| Requirement | Status | Evidence |
|---|---|---|
| 8 domain modules + accounts, workflow, notifications, QA dashboard | Done | `apps/*`, 107 API operations in the OpenAPI schema |
| Central workflow engine (validated transitions, history, transactions, duplicate prevention) | Done | `apps/workflow/services.py`; state-machine, rollback and concurrency tests |
| Consistent JSON envelope, versioned `/api/v1/`, auth, RBAC, pagination/filter/search, logging | Done | `apps/common/*`; security + API suites |
| Swagger / ReDoc / OpenAPI | Done | `manage.py spectacular --validate --fail-on-warn` → 0 warnings |
| Test suite (API, functional, workflow, integration, security, unit, regression, contract, boundary, capacity) | Done | 731 tests, 96 % branch coverage |
| GitHub Actions CI (quality, migrations, lint, format, security, tests, coverage, report, docker) | Written & linted | `actionlint` + shellcheck clean; **not yet run on GitHub** |
| QA e-mail alerts with de-duplication, history, secrets-only credentials | Done | Delivered to Mailpit over SMTP; dedup verified |
| QA dashboard (HTML + API) | Done | `/qa/`, `/api/v1/qa/*`; populated from real runs in Docker |
| Docker / Compose | Done | Image builds; stack healthy; `check --deploy` clean with production defaults |
| Postman collection | Done | 48 requests replayed against the Docker stack: 48/48 |
| README with examples, architecture doc, this review | Done | examples captured from the running stack |

## 2. Verification results

| Check | Result |
|---|---|
| `scripts/run_qa.py` test stages (PostgreSQL 16) | **731 passed**, 0 failed, ~5 min |
| Coverage (`apps`, `qa`, branch) | **96 %** (4 472 statements, 125 missed); CI gate set at 85 % |
| `manage.py check` / `makemigrations --check` | clean / no changes |
| Ruff · Black · Bandit | all clean (Bandit: 0 issues; 3 justified `nosec` annotations) |
| OpenAPI validation | 0 errors, 0 warnings |
| `actionlint` (incl. shellcheck) on `django-ci.yml`; shellcheck on shell scripts | clean |
| `scripts/run_qa.py` (local replica of CI) | all stages passed |
| Docker: build, migrate, health, seed, prod-mode static files, Swagger | passed |
| `check --deploy` with production defaults | no issues |
| Real SMTP delivery | test e-mail (API + command) and failure alerts delivered to Mailpit and verified through its API |
| Failure detection → alert | a deliberately injected regression (booking validation removed) produced 12 failing tests; one alert e-mail with module, test id, error, branch, commit, developer and workflow link; the identical repeat was suppressed as a duplicate |
| Postman journey (registration → discharge + 9 negative checks) | 48/48 status/envelope checks passed against Docker |

Test distribution by CI stage: API/functional 476 (incl. contract 33, boundary 168,
capacity 21) · workflow + integration 22 · security 135 · unit 98.

Added after the first review:
* **API contract guard** — every endpoint, field, required flag and enum value is compared with
  `tests/snapshots/api_contract.json`; a silent change (e.g. a developer making `email`
  required) fails with a readable `BREAKING` list. Verified by making that exact change: 10
  tests failed with the explanation, then the change was reverted.
* **Capacity** — 10 places / 10 patients: the 11th is refused with 409 for every slot, a
  cancellation frees exactly one place, and 15 simultaneous requests for 10 places on real
  PostgreSQL book exactly 10.
* **Boundary values** — min−1 / min / max / max+1, 0, negative, 10²⁰, wrong type and empty
  input for every numeric and length rule; all return a clean 400/404, never a 500.

## 3. Defects found and fixed during this work

| # | Defect | Impact | Fix / regression test |
|---|---|---|---|
| 1 | Lower-case codes were normalised **after** field validation, so `g43.9` ICD codes were rejected and a duplicate lower-case medicine/lab code bypassed the unique check (500 IntegrityError) | wrong 400s; 500 on duplicate | `UppercaseCodeMixin` runs before validation; `test_duplicate_code_case_insensitive_is_400_not_500` |
| 2 | Unrouted HTTP methods (e.g. `DELETE /patients/{id}/`) returned 403 instead of 405 | misleading clients | `RolePermission` defers to DRF for unrouted methods; `test_method_not_allowed_is_enveloped` |
| 3 | Unmatched `/api/` URLs returned Django's HTML 404 | broke the JSON contract | `handler404`/`handler500` return the envelope on API paths |
| 4 | Uploaded JUnit/coverage XML parsed with `xml.etree` (comment claimed "trusted") | XML bomb / XXE via the ingest API | `defusedxml`; coverage upload size limit; billion-laughs + XXE tests |
| 5 | Test assertion messages contained full response bodies | alert e-mails and CI annotations carried whole (fake) patient records | concise helper messages (status, message, error code, field names) |
| 6 | QA CLI crashed with `UnicodeEncodeError` on Windows (cp1252) consoles | local `run_qa.py` summary failed | output streams use `errors="replace"`; cp1252 subprocess test |
| 7 | Postman collection URLs lost their trailing slash | every request would hit a redirect/404 | generator keeps the trailing segment; every route resolved against Django's URLconf |
| 8 | `run_tests_for_changes.py` crashed in a repository without commits | unusable on fresh clone/init | falls back to the index |
| 9 | Production settings forced secure cookies with no override | admin/dashboard login impossible on the local HTTP stack | `DJANGO_SECURE_COOKIES` (default true) |
| 10 | Several test-infrastructure issues (freezegun vs throttle timer, `select_for_update` + `select_related` on PostgreSQL, enum name collisions in the schema) | test/schema failures | fixed at source (see git history once committed) |
| 11 | Found by the first GitHub run: the CI notify job ran `python -m qa.cli` without installing anything, so the `defusedxml` import (fix #4) crashed it and no alert e-mail was sent | alerting silently broken in CI | `requirements-qa.txt` installed by the notify job (and included by `requirements.txt`); `tests/unit/test_qa_dependencies.py` checks every third-party import in `qa/` and the install step |

Observation from the regression drill: with service-level slot validation removed, the
database partial unique index still rejected the double booking (409) — the defence-in-depth
works as intended.

## 3a. Addendum 2026-12-14 — Messaging & Caching (RabbitMQ + Valkey)

Scope, flow and demo steps: [MESSAGING_AND_CACHING.md](MESSAGING_AND_CACHING.md).

| Check | Result |
|---|---|
| Full suite incl. live RabbitMQ 4 + Valkey 8 tests | 813 passed, 95 % branch coverage (+1 test added afterwards; messaging/caching/security subset re-run: 218 passed) |
| Lint / format / Bandit / `check` / `makemigrations --check` / OpenAPI `--fail-on-warn` | Clean; 111 API operations; contract snapshot updated (additive only) |
| Demo script against the Docker stack | Booking → outbox → RabbitMQ → worker → patient e-mail in Mailpit; availability MISS → HIT; lockout → security e-mail |
| RabbitMQ stopped | Booking 201, event kept PENDING; published and e-mailed after restart |
| SMTP stopped | 5 attempts via retry queue → dead-letter → `replay_dead_letters` delivered it |
| Valkey stopped | API kept working on PostgreSQL; status `ping: false`; recovered on restart |

Defects found during this work and fixed: status endpoint reported the cache proxy instead of
the backend; pika logged a traceback per reconnect; live statistics could lose a count during a
Valkey outage (now retried); demo script failed on a second run (one appointment per patient,
doctor and day).

Not verified: a real 3-node RabbitMQ cluster and Valkey Multi-AZ failover (single nodes locally),
and the CI job with the new service containers (not yet run on GitHub).

## 4. Not yet verified (needs your action)

1. **GitHub Actions has not run on GitHub.** The repository is initialised locally but nothing is
   committed or pushed, and `gh` is not authenticated. After `gh auth login`, push to a new
   repository, add the secrets listed in the README, and run
   `scripts/setup_branch_protection.sh`. Then push a branch with a deliberately failing test to
   confirm that the run goes red, annotations appear, the merge is blocked and the e-mail arrives.
2. **Delivery through a real SMTP provider** (Gmail/SES/SendGrid…) has not been tested. Mailpit
   and an in-process SMTP server prove the protocol path, including AUTH, but not provider
   TLS/auth specifics. Use `python manage.py send_test_email --to <you>` with test credentials
   in `.env`, or trigger the CI notify job.
3. **The Postman collection's JavaScript assertions** have not been executed by newman/Postman.
   Fetching `newman` through `npx` was not approved in this session. The collection's requests,
   variable chaining and expected status codes were replayed by a Python runner (48/48).
4. **Python 3.12.** Local runs used Python 3.14; CI pins 3.12. The pinned dependencies support
   3.12, but the first CI run is the real confirmation.

## 5. Risks and recommendations (production readiness)

| Area | Finding | Recommendation |
|---|---|---|
| Throttling | **Resolved 2026-12-14:** Valkey is the default cache when `VALKEY_URL` is set, so rate limits and lockout counters are shared by all workers. They fail open during a Valkey outage (by design). | Monitor `cache.ping` in `/api/v1/messaging/status/`; Valkey Multi-AZ in production (SOW) |
| PHI protection | No field-level encryption; read access is not audit-logged (only writes go into `ActivityLog`) | Add read-access audit logging for clinical records; encrypt the DB volume / sensitive fields; define a retention policy |
| Lab report files | Stored on a local media volume, validated by magic bytes and size only | Object storage with private ACLs, signed URLs and malware scanning |
| Authentication | Password + JWT; **lockout after 5 failures for 15 min with a security e-mail alert added 2026-12-14** (FRD LOG-05, AUD-09) | MFA for staff; shorter refresh lifetime for privileged roles |
| Supply chain | Actions pinned to major tags (`@v4`); Mailpit image `latest` | Pin actions to commit SHAs (Dependabot); pin image digests |
| Alert dedup in CI | Based on `actions/cache` — best-effort (entries expire after 7 days unused; concurrent runs can race) | Acceptable for alert noise control; use the dashboard's DB dedup if strict guarantees are needed |
| Time zone | `TIME_ZONE` defaults to UTC, and check-in/availability use the server date | Set `TIME_ZONE` to the hospital's zone |
| Scope | Outpatient visit flow only: no admissions/beds/wards, insurance claims or pharmacy dispensing | Extend through the same workflow engine (new stages + transitions) |
| E-mail | QA alerts synchronous; **patient and security e-mails now sent by RabbitMQ workers** (retry, dead-letter, replay) | Real SMTP provider credentials for patient mail; reminder scheduling (RPT-17) on top of the same queues |

## 6. Conclusion

The codebase meets the functional, quality and security requirements that could be checked
locally. All 731 tests pass at 96 % branch coverage, all static checks are clean, and the
Docker stack runs the complete journey end to end. The alerting pipeline detected an injected
regression and e-mailed it exactly once. The items in section 4 need GitHub access and real SMTP
credentials and remain open until they are done. Section 5 lists what should be addressed
before production use with real patient data.
