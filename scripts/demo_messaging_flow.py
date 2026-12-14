"""Walk through the RabbitMQ + Valkey flow against a running stack, step by step.

Prerequisites (see docs/MESSAGING_AND_CACHING.md):
    docker compose up -d --build
    docker compose exec -e DEMO_USER_PASSWORD=... web python manage.py seed_demo_data --force

Run (same password as the seed; it is read from the environment and never printed):
    DEMO_USER_PASSWORD=... python scripts/demo_messaging_flow.py \
        --api http://localhost:8000 --mailpit http://localhost:8025

Only the fictitious demo accounts and patients created by seed_demo_data are used.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date, timedelta


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.token = ""

    def call(self, method: str, path: str, body: dict | None = None, query: dict | None = None):
        url = f"{self.base}{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, method=method)  # noqa: S310
        request.add_header("Content-Type", "application/json")
        if self.token:
            request.add_header("Authorization", f"Bearer {self.token}")
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 # nosec B310
                payload = json.loads(response.read() or b"{}")
                status, headers = response.status, response.headers
        except urllib.error.HTTPError as exc:
            payload = json.loads(exc.read() or b"{}")
            status, headers = exc.code, exc.headers
        elapsed_ms = (time.perf_counter() - started) * 1000
        return status, payload, headers, elapsed_ms

    def login(self, username: str, password: str) -> None:
        status, body, _, _ = self.call(
            "POST", "/api/v1/auth/login/", {"username": username, "password": password}
        )
        if status != 200:
            sys.exit(f"Login failed for {username} ({status}): {body.get('message')}")
        self.token = body["data"]["access"]


def mailpit_wait(base: str, match, timeout: float = 30.0) -> dict | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        url = f"{base.rstrip('/')}/api/v1/messages?limit=100"
        with urllib.request.urlopen(url, timeout=10) as response:  # noqa: S310 # nosec B310
            messages = json.loads(response.read()).get("messages", [])
        for message in messages:
            if match(message):
                return message
        time.sleep(1)
    return None


def step(number: int, title: str) -> None:
    print(f"\n[{number}] {title}")


def next_working_day(doctor: dict) -> date:
    weekdays = {s["weekday"] for s in doctor.get("schedules", [])} or set(range(6))
    day = date.today() + timedelta(days=1)
    while day.weekday() not in weekdays:
        day += timedelta(days=1)
    return day


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--api", default=os.environ.get("HIS_API_URL", "http://localhost:8000"))
    parser.add_argument("--mailpit", default=os.environ.get("MAILPIT_URL", "http://localhost:8025"))
    args = parser.parse_args()
    password = os.environ.get("DEMO_USER_PASSWORD")
    if not password:
        sys.exit("Set DEMO_USER_PASSWORD (the password used with seed_demo_data).")

    admin, reception = Api(args.api), Api(args.api)

    step(1, "Sign in (demo.admin, demo.reception)")
    admin.login("demo.admin", password)
    reception.login("demo.reception", password)
    print("    OK - JWT access tokens received")

    step(2, "Health of outbox, RabbitMQ and Valkey  GET /api/v1/messaging/status/")
    _, body, _, _ = admin.call("GET", "/api/v1/messaging/status/")
    status = body["data"]
    print(f"    RabbitMQ reachable: {status['broker']['reachable']}")
    print(f"    Cache backend: {status['cache']['backend']}  shared: {status['cache']['shared']}")
    print(f"    Outbox pending: {status['outbox']['pending']}")

    _, body, _, _ = reception.call("GET", "/api/v1/accounts/doctors/")
    doctor = body["data"][0]
    _, body, _, _ = reception.call("GET", "/api/v1/patients/")
    patients = [p for p in body["data"] if p.get("email")]
    day = next_working_day(doctor)
    query = {"doctor": doctor["id"], "date": day.isoformat()}

    step(3, f"Doctor availability twice ({doctor['name']}, {day}) - Valkey cache")
    for attempt in (1, 2):
        _, body, headers, ms = reception.call(
            "GET", "/api/v1/appointments/doctor-availability/", query=query
        )
        print(
            f"    call {attempt}: X-Cache={headers.get('X-Cache')}  {ms:6.1f} ms  "
            f"free slots={body['data']['available_slots']}"
        )
    free = [s for s in body["data"]["slots"] if s["is_available"]]
    if not free:
        sys.exit("No free slot on that day; run again tomorrow or pick another doctor.")

    step(4, f"Book at {free[0]['start_time']}  POST /api/v1/appointments/")
    # One appointment per patient, doctor and day: on a re-run, use the next demo patient.
    for patient in patients:
        code, body, _, ms = reception.call(
            "POST",
            "/api/v1/appointments/",
            {
                "patient": patient["patient_id"],
                "doctor": doctor["id"],
                "appointment_date": day.isoformat(),
                "start_time": free[0]["start_time"],
                "reason": "Messaging demo",
            },
        )
        if code != 409:
            break
    if code != 201:
        sys.exit(f"Booking failed ({code}): {body.get('message')}")
    print(f"    patient {patient['patient_id']}")
    appointment = body["data"]["appointment_number"]
    print(f"    201 Created {appointment} in {ms:.1f} ms (no e-mail sent inside the request)")

    step(5, "Availability again - cache was invalidated by the booking")
    _, body, headers, _ = reception.call(
        "GET", "/api/v1/appointments/doctor-availability/", query=query
    )
    print(f"    X-Cache={headers.get('X-Cache')}  free slots={body['data']['available_slots']}")

    step(6, "Outbox event written in the same DB transaction  GET /api/v1/messaging/outbox/")
    event = None
    for _ in range(20):
        _, body, _, _ = admin.call(
            "GET", "/api/v1/messaging/outbox/", query={"routing_key": "appointment.booked"}
        )
        event = body["data"][0]
        if event["status"] == "PUBLISHED":
            break
        time.sleep(0.5)
    print(f"    {event['routing_key']}  event_id={event['event_id']}  status={event['status']}")
    print(f"    payload keys: {sorted(event['payload'])}  (ids only, no name/phone/e-mail)")

    step(7, "Worker e-mails the patient (Mailpit)")
    message = mailpit_wait(args.mailpit, lambda m: appointment in m.get("Subject", ""))
    if message is None:
        sys.exit("    No e-mail within 30 s - is the worker running? docker compose logs worker")
    print(f"    '{message['Subject']}' -> {message['To'][0]['Address']}")

    step(8, "Live statistics counted by the live_stats worker in Valkey")
    time.sleep(1)
    _, body, _, _ = reception.call("GET", "/api/v1/messaging/live-stats/")
    print(f"    today total={body['data']['total']}  by_event={body['data']['by_event']}")

    step(9, "Five wrong passwords -> lockout -> security alert e-mail (FRD LOG-05, AUD-09)")
    intruder = f"demo.unknown-{uuid.uuid4().hex[:6]}"
    anonymous = Api(args.api)
    codes = [
        anonymous.call(
            "POST", "/api/v1/auth/login/", {"username": intruder, "password": "wrong-guess"}
        )[0]
        for _ in range(5)
    ]
    print(f"    login responses: {codes}")
    alert = mailpit_wait(
        args.mailpit,
        lambda m: m.get("Subject", "").startswith("[HIS SECURITY]")
        and intruder in m.get("Snippet", ""),
    )
    print(f"    {'alert: ' + alert['Subject'] if alert else 'no alert e-mail within 30 s'}")

    step(10, "Final queue depths")
    _, body, _, _ = admin.call("GET", "/api/v1/messaging/status/")
    for name, queue in body["data"]["broker"].get("queues", {}).items():
        print(f"    {name:32} messages={queue['messages']}  consumers={queue['consumers']}")
    print(f"    outbox pending: {body['data']['outbox']['pending']}")
    print("\nDemo complete.")


if __name__ == "__main__":
    main()
