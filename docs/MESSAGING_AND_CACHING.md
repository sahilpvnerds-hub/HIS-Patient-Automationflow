# Messaging & Caching — RabbitMQ and Valkey

How background message processing (RabbitMQ) and shared caching (Valkey) work in HIS
Patient Flow, why they are built this way, and how to demo them step by step.

Requirements traced to: **SOW V4** (RabbitMQ 3-node cluster, Valkey Multi-AZ, no single point
of failure, EMR event outbox, reminders) and **HIS Functional Requirements v1.4** (LOG-01,
LOG-05, LOG-09, ROL-04, MAP-08, AUD-04, AUD-09, OPS-01, RPT-17, 95% of requests < 2 s).

---

## 1. The idea in one picture

```
  Reception (API request)                        Background (separate processes)
  ───────────────────────                        ───────────────────────────────
  POST /appointments/                            run_outbox_relay          run_event_worker
        │                                              │                          │
        ▼  one PostgreSQL transaction                  │ 2. reads PENDING rows    │
  ┌───────────────────────────────┐                    │    (SKIP LOCKED)         │
  │ Appointment + Visit           │                    ▼                          │
  │ ActivityLog (audit)           │◄──────────── outbox table ──► RabbitMQ ───────┤ 3. consume
  │ OutboxEvent  "appointment.    │   1. commit         publish   exchange        │
  │               booked"         │                     confirm   "his.events"    │
  └───────────────────────────────┘                               (topic)         │
        │                                                           │             ▼
        ▼ 201 Created (fast: no e-mail, no broker call)             ├─► his.notifications  → e-mail patient
                                                                    ├─► his.live_stats     → Valkey counters
  GET /doctor-availability/                                         └─► his.security_alerts→ e-mail security
        │                                                          (each: .retry + .dead queues)
        ▼
  Valkey cache ── HIT ─► answer in ms
        └─ MISS ─► PostgreSQL ─► store in Valkey (invalidated on every booking/leave/schedule change)
```

**Rule of thumb:** the request only writes to PostgreSQL. Everything slow or unreliable
(SMTP, counting, alerts) happens later in a worker, through RabbitMQ.

---

## 2. Step-by-step flow (what happens when reception books an appointment)

| # | Where | What happens |
|---|---|---|
| 1 | API | `POST /api/v1/appointments/` validates the slot with a row lock (no double booking). |
| 2 | API, same DB transaction | Appointment, Visit, ActivityLog **and** an `OutboxEvent` (`appointment.booked`) are written together. If any write fails, all roll back (FRD AUD-04). |
| 3 | API | Availability cache for that doctor is invalidated. Response `201` returns immediately. |
| 4 | `run_outbox_relay` | Polls every second, locks due PENDING rows (`FOR UPDATE SKIP LOCKED`), publishes them to exchange `his.events` with **publisher confirms**, marks them PUBLISHED. |
| 5 | RabbitMQ | Topic routing copies the message to every queue bound to `appointment.booked`: `his.notifications` and `his.live_stats`. Quorum queues, persistent messages. |
| 6 | `run_event_worker` | **notifications** consumer loads the patient by id, e-mails the confirmation, writes an `EmailNotificationLog`. |
| 7 | `run_event_worker` | **live_stats** consumer increments today's counters in Valkey (`GET /messaging/live-stats/`). |
| 8 | Worker | Records `(consumer, event_id)` in the inbox table `ProcessedMessage`, then acks. A redelivered message is skipped: no duplicate e-mail. |

Failures:

| Failure | Behaviour (verified on the local stack) |
|---|---|
| RabbitMQ down | Booking still `201`. Event stays PENDING in the outbox. Relay retries; after restart it publishes and the e-mail arrives. Nothing lost. |
| SMTP down | Worker logs `FAILED`, sends the message to `.retry` (TTL 10 s) and tries again, up to 5 attempts. Then it goes to `.dead`. After SMTP is fixed, `replay_dead_letters notifications` delivers it. |
| Unknown patient / bad message | Straight to `.dead` (retrying cannot help). |
| Worker crash mid-message | RabbitMQ redelivers. The inbox table prevents a second e-mail. A message that crashes the worker 10 times is dead-lettered automatically (`x-delivery-limit`). |
| Valkey down | API keeps working on PostgreSQL (cache misses). Status shows `ping: false`. Recovers automatically. |

---

## 3. Events and queues

Routing keys are `<module>.<event>`. Every patient-journey action has one
(27 actions, see `apps/messaging/events.py`), plus `security.login_locked`.

| Consumer (queue) | Binding | Does |
|---|---|---|
| `his.notifications` | `appointment.booked`, `.rescheduled`, `.cancelled`, `lab.completed`, `billing.invoice_generated`, `discharge.completed` | E-mails the patient (FRD RPT-17 reminders/notifications) |
| `his.live_stats` | `#` (everything) | Per-day event counters in Valkey |
| `his.security_alerts` | `security.#` | E-mails `ALERT_EMAIL_TO` when an account is locked (FRD AUD-09) |

Each queue has `<queue>.retry` (TTL, then back to the main queue) and `<queue>.dead`.

**Payloads carry ids only** (patient id, visit number, activity id). No name, phone or e-mail
goes through the broker. The worker reads the current record from PostgreSQL.

---

## 4. What Valkey caches

| Key | Holds | Invalidated when | Why |
|---|---|---|---|
| `availability:<doctor>:<version>:<date>` | Free slots of a future day (5 min) | Booking, reschedule, cancel, leave, schedule, doctor profile/account change (version token rotated) | Most-read booking screen. Today is never cached. A stale entry can never double-book (booking re-checks under a row lock → `409`). |
| `auth-user:<id>` | The user row behind a JWT (60 s) | Any change to the user (deactivate, role change, delete) | Saves one query per API call. Access removal takes effect on the **next** request (FRD MAP-08 / urgent access removal). |
| `login-failures:<hash>` | Failed sign-ins per login name (15 min) | Successful login | FRD LOG-05: 5 failures → 15 min lockout, shared by all app servers. Same generic message as a wrong password (LOG-01). |
| `live-stats:<day>:<event>` | Event counters (2 days) | Expire | Live dashboard without counting SQL rows. |
| DRF throttle keys | Request rates | Expire | Rate limits are now shared across all gunicorn workers and servers. |

Response header `X-Cache: HIT | MISS` on `GET /appointments/doctor-availability/` shows the cache
at work.

---

## 5. Run the demo (step by step)

### 5.1 Start the stack

Add to `.env` (local values only; never commit real ones):

```bash
RABBITMQ_PASSWORD=choose-a-local-password
VALKEY_PASSWORD=choose-another-local-password
```

```bash
docker compose up -d --build
# db, web, mailpit, rabbitmq, valkey, relay, worker
docker compose ps
```

| URL | What |
|---|---|
| http://localhost:8000/api/docs/ | Swagger (new "Messaging" section) |
| http://localhost:8025 | Mailpit: every e-mail lands here, nothing leaves your machine |
| http://localhost:15672 | RabbitMQ UI (user `his` / your `RABBITMQ_PASSWORD`) → Queues tab |

### 5.2 Seed fictitious demo data

```bash
docker compose exec -e DEMO_USER_PASSWORD='choose-a-password' web python manage.py seed_demo_data --force
```

### 5.3 Run the guided demo script

```bash
DEMO_USER_PASSWORD='choose-a-password' python scripts/demo_messaging_flow.py \
    --api http://localhost:8000 --mailpit http://localhost:8025
```

It prints each step. A real run on the local stack printed:

```
[2] Health of outbox, RabbitMQ and Valkey   RabbitMQ reachable: True, Cache: ResilientValkeyCache
[3] Doctor availability twice               call 1: X-Cache=MISS 110 ms / call 2: X-Cache=HIT 49 ms
[4] Book PAT-1007 at 09:00                  201 Created APT-1003 in 254 ms
[5] Availability again                      X-Cache=MISS  free slots=31   (invalidated)
[6] Outbox event                            appointment.booked ... status=PUBLISHED (ids only)
[7] Worker e-mails the patient              'Appointment confirmed: APT-1003' -> riya.exampleton@example.test
[8] Live statistics                         total=1 by_event={'appointment.booked': 1}
[9] Five wrong passwords                    [401, 401, 401, 401, 401] -> "[HIS SECURITY] Account locked ..."
[10] Final queue depths                     all 0, one consumer per main queue
```

### 5.4 Failure drills (try them in front of the client)

```bash
# A. Broker outage: booking still works, delivery resumes after restart
docker compose stop rabbitmq
#   book an appointment in Swagger -> 201; GET /api/v1/messaging/status/ -> outbox.pending = 1
docker compose start rabbitmq
#   within ~10 s: outbox.pending = 0, e-mail in Mailpit

# B. SMTP outage: retry -> dead-letter -> replay
docker compose stop mailpit
#   book an appointment; docker compose logs -f worker  -> "attempt 1/5 failed" ... "dead-lettered"
docker compose start mailpit
docker compose exec web python manage.py replay_dead_letters notifications
#   e-mail arrives in Mailpit

# C. Cache outage: API keeps working, only slower
docker compose stop valkey
#   availability -> X-Cache=MISS, booking -> 201; status cache.ping = false
docker compose start valkey

# Scale workers horizontally (RabbitMQ shares the queue between them)
docker compose up -d --scale worker=3
```

### 5.5 Operations commands

| Command | Purpose |
|---|---|
| `manage.py run_outbox_relay [--once]` | Outbox → RabbitMQ (run 2+ for high availability) |
| `manage.py run_event_worker [--consumer notifications]` | Consume queues (scale out freely) |
| `manage.py messaging_status [--setup]` | Outbox backlog, queue depths, cache health as JSON (`--setup` declares queues) |
| `manage.py replay_dead_letters <consumer> [--limit N]` | Move dead letters back after fixing the cause |
| `GET /api/v1/messaging/status/` (admin) | Same health report over the API |
| `GET /api/v1/messaging/outbox/?status=PENDING` (admin) | Events not yet published, with `last_error` |
| `GET /api/v1/messaging/live-stats/?date=` (staff) | Today's events per type |

---

## 6. Configuration

| Variable | Default | Meaning |
|---|---|---|
| `RABBITMQ_URL` | empty | `amqp://user:pass@host:5672/vhost`. Empty = events wait in the outbox. |
| `VALKEY_URL` | empty | `redis://:pass@host:6379/0`. Empty = per-process memory cache (dev only). |
| `MESSAGING_MAX_ATTEMPTS` | 5 | Worker attempts before dead-letter |
| `MESSAGING_RETRY_DELAY_SECONDS` | 10 | Wait in the `.retry` queue |
| `MESSAGING_PREFETCH` | 10 | Unacked messages per worker |
| `OUTBOX_RELAY_BATCH_SIZE` / `OUTBOX_RELAY_POLL_SECONDS` | 100 / 1.0 | Relay batch and idle poll |
| `AVAILABILITY_CACHE_SECONDS` | 300 | 0 disables the availability cache |
| `AUTH_USER_CACHE_SECONDS` | 60 | 0 disables the user cache |
| `LOGIN_LOCKOUT_THRESHOLD` / `LOGIN_LOCKOUT_MINUTES` | 5 / 15 | FRD LOG-05 |
| `VALKEY_CONNECT_TIMEOUT` / `VALKEY_SOCKET_TIMEOUT` | 0.5 / 0.5 | Seconds before a cache call gives up |

Production (SOW): point `RABBITMQ_URL` at the 3-node cluster (quorum queues replicate across
nodes automatically) and `VALKEY_URL` at the Multi-AZ primary endpoint. Use `amqps://` and
`rediss://` (TLS) and keep both passwords in the secrets manager / GitHub Secrets.

---

## 7. Requirements traceability

| Source | Requirement | Implementation | Test |
|---|---|---|---|
| SOW | RabbitMQ 3-node cluster, no single point of failure | Quorum queues, persistent messages, publisher confirms, relay with `SKIP LOCKED` (run several) | `test_messaging_live.py` |
| SOW | Valkey Multi-AZ | `VALKEY_URL`; resilient backend fails open | `test_cache_backend.py`, live tests |
| SOW | EMR event outbox | `OutboxEvent` in the same transaction as the change | `test_outbox.py` |
| FRD AUD-04 | Audit and change commit together | `log_activity` writes ActivityLog + OutboxEvent atomically | `test_event_and_change_commit_together` |
| FRD OPS-01 / USR-14 | Safe retries, idempotent | Inbox `ProcessedMessage`, e-mail fingerprint per event | `test_success_is_recorded_and_redelivery_is_a_no_op` |
| FRD RPT-17 | Reminders / notifications | `notifications` consumer | `test_booking_e_mails_the_patient_once` |
| FRD LOG-01 | Generic sign-in failure | Locked = same message as wrong password | `test_account_locks_after_threshold_with_generic_message` |
| FRD LOG-05 | 5 failures → 15 min lock | `apps/accounts/lockout.py` (Valkey) | `test_login_lockout.py` |
| FRD LOG-09 | No secrets in logs/alerts | Alert has no password/token; counter keys are hashed | `test_lockout_event_e_mails_security_team_without_secrets` |
| FRD AUD-09 | Alert on repeated failed logins | `security.login_locked` → `security_alerts` consumer | same |
| FRD ROL-04 / MAP-08 | Access removal effective on next request | `auth-user` cache deleted on user change | `test_deactivation_takes_effect_on_the_next_request` |
| FRD perf | 95% of requests < 2 s | Slow work moved off the request; availability cached | demo step 3 (MISS 110 ms → HIT 49 ms) |

---

## 8. Design decisions (and their trade-offs)

1. **At-least-once delivery + idempotent consumers** instead of "exactly once". A duplicate is
   harmless (inbox table). A lost message is not possible (outbox + confirms + quorum queues).
2. **Transactional outbox** instead of publishing inside the request: no event for a rolled-back
   booking, and bookings work while RabbitMQ is down.
3. **IDs, not PHI, in messages**: the broker never holds patient contact or clinical data.
4. **Cache fails open**: if Valkey is down, requests use PostgreSQL. Consequence: lockout
   counters and rate limits are not enforced during a Valkey outage (staff can still sign in).
   Monitor `cache.ping` in `/messaging/status/`.
5. **Circuit breaker (30 s)**: during an outage each process pays at most one slow cache probe
   per 30 s; after recovery the cache is back within 30 s.
6. **Version-token invalidation** for availability: one key write drops every cached day of a
   doctor; stale data can at worst show a free slot that then returns `409` on submit.

---

## 9. Tests

| File | Covers |
|---|---|
| `tests/unit/test_messaging_events.py` | Every action has a routing key; bindings match real events |
| `tests/integration/test_outbox.py` | Outbox atomicity, no PHI, order, retry/back-off, relay command |
| `tests/unit/test_messaging_consumers.py` | Retry/dead/duplicate rules, e-mails, live stats, worker, APIs |
| `tests/api/test_caching.py` | HIT/MISS, every invalidation path, no double booking, access removal |
| `tests/security/test_login_lockout.py` | LOG-01/05/09, AUD-09 |
| `tests/unit/test_cache_backend.py` | Valkey outage = cache miss; circuit breaker |
| `tests/integration/test_messaging_live.py` | **Real RabbitMQ + Valkey**: relay → queue → worker → e-mail, retry → dead → replay, commands |

The live tests run when `RABBITMQ_URL` and `VALKEY_URL` are set (always in CI, where
`HIS_REQUIRE_BROKER=1` makes a missing server a failure, not a skip). Each run uses its own
exchange, queues and key prefix and deletes them afterwards.

```bash
docker compose up -d rabbitmq valkey
RABBITMQ_URL=amqp://his:<RABBITMQ_PASSWORD>@127.0.0.1:5672/his \
VALKEY_URL=redis://:<VALKEY_PASSWORD>@127.0.0.1:6379/0 \
HIS_REQUIRE_BROKER=1 pytest tests/integration/test_messaging_live.py
```
