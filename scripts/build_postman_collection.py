"""Generate the Postman collection + environment for the HIS Patient Flow API.

    python scripts/build_postman_collection.py

The collection walks the complete patient journey against a running server (seeded with
``manage.py seed_demo_data``) and asserts every response, including the negative checks for
duplicate registration, duplicate booking, premature billing, duplicate payment and duplicate
discharge. Passwords are never stored: supply ``demoPassword`` at run time, e.g.

    npx newman run postman/HIS_Patient_Flow.postman_collection.json \
        -e postman/HIS_Local.postman_environment.json --env-var demoPassword=...
"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "postman"
COLLECTION_ID = "6b1f6a8e-5d0c-4c43-9a59-his-patient-flow"


def js(*lines: str) -> list[str]:
    return list(lines)


def expect(code: int, *extra: str) -> list[str]:
    return js(
        f"pm.test('HTTP {code}', () => pm.response.to.have.status({code}));",
        "const body = pm.response.json();",
        f"pm.test('envelope success={str(code < 400).lower()}', () => "
        f"pm.expect(body.success).to.eql({str(code < 400).lower()}));",
        *extra,
    )


def request(
    name: str,
    method: str,
    path: str,
    *,
    role: str | None = "reception",
    body: dict | None = None,
    tests: list[str] | None = None,
    prerequest: list[str] | None = None,
    headers: list[dict] | None = None,
    query: list[tuple[str, str]] | None = None,
    description: str = "",
) -> dict:
    raw_url = "{{baseUrl}}" + path
    url: dict = {
        "raw": raw_url,
        "host": ["{{baseUrl}}"],
        "path": path.lstrip("/").split("/"),
    }  # keep trailing "" -> trailing slash
    if query:
        url["query"] = [{"key": k, "value": v} for k, v in query]
        url["raw"] += "?" + "&".join(f"{k}={v}" for k, v in query)
    item: dict = {
        "name": name,
        "request": {
            "method": method,
            "header": [{"key": "Content-Type", "value": "application/json"}, *(headers or [])],
            "url": url,
            "description": description,
        },
        "event": [],
    }
    item["request"]["auth"] = (
        {"type": "bearer", "bearer": [{"key": "token", "value": f"{{{{{role}Token}}}}"}]}
        if role
        else {"type": "noauth"}
    )
    if body is not None:
        item["request"]["body"] = {
            "mode": "raw",
            "raw": json.dumps(body, indent=2),
            "options": {"raw": {"language": "json"}},
        }
    if prerequest:
        item["event"].append(
            {"listen": "prerequest", "script": {"type": "text/javascript", "exec": prerequest}}
        )
    if tests:
        item["event"].append(
            {"listen": "test", "script": {"type": "text/javascript", "exec": tests}}
        )
    return item


def login(role: str, user_var: str) -> dict:
    return request(
        f"Login as {role}",
        "POST",
        "/api/v1/auth/login/",
        role=None,
        body={"username": f"{{{{{user_var}}}}}", "password": "{{demoPassword}}"},
        tests=expect(
            200,
            f"pm.collectionVariables.set('{role}Token', body.data.access);",
            "pm.test('JWT pair returned', () => pm.expect(body.data.refresh).to.be.a('string'));",
        ),
    )


def folder(name: str, items: list[dict], description: str = "") -> dict:
    return {"name": name, "description": description, "item": items}


PAY_KEY = js(
    "pm.collectionVariables.set('paymentKey', 'pm-' + pm.variables.replaceIn('{{$guid}}'));"
)

collection = {
    "info": {
        "_postman_id": COLLECTION_ID,
        "name": "HIS Patient Flow API",
        "description": (
            "Complete patient journey: registration -> appointment -> check-in -> consultation -> "
            "prescription -> laboratory -> billing -> payment -> discharge, with negative "
            "checks. All data is fictitious. Run against a server seeded with "
            "`python manage.py seed_demo_data` and pass `demoPassword` at run time."
        ),
        "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
    },
    "variable": [
        {"key": k, "value": ""}
        for k in [
            "adminToken",
            "receptionToken",
            "doctorToken",
            "labToken",
            "billingToken",
            "patientId",
            "doctorId",
            "medicineId",
            "labTestId",
            "slot",
            "appointmentId",
            "visitId",
            "checkinId",
            "consultationId",
            "prescriptionId",
            "labRequestId",
            "invoiceId",
            "paymentKey",
            "dischargeId",
            "mobile",
            "visitDate",
        ]
    ],
    "event": [
        {
            "listen": "prerequest",
            "script": {
                "type": "text/javascript",
                "exec": js(
                    "if (!pm.collectionVariables.get('visitDate')) {",
                    "  const d = pm.environment.get('visitDate') || new Date().toISOString().slice(0, 10);",
                    "  pm.collectionVariables.set('visitDate', d);",
                    "}",
                ),
            },
        }
    ],
    "item": [
        folder(
            "00 Health & Authentication",
            [
                request("Health check", "GET", "/health/", role=None, tests=expect(200)),
                request(
                    "Protected endpoint without token is rejected",
                    "GET",
                    "/api/v1/patients/",
                    role=None,
                    tests=expect(
                        401,
                        "pm.test('error_code', () => pm.expect(body.error_code).to.eql('not_authenticated'));",
                    ),
                ),
                login("admin", "adminUser"),
                login("reception", "receptionUser"),
                login("doctor", "doctorUser"),
                login("lab", "labUser"),
                login("billing", "billingUser"),
                request(
                    "Doctor profile (me)",
                    "GET",
                    "/api/v1/auth/me/",
                    role="doctor",
                    tests=expect(
                        200,
                        "pm.test('is a doctor', () => pm.expect(body.data.role).to.eql('DOCTOR'));",
                        "pm.collectionVariables.set('doctorId', body.data.doctor_id);",
                    ),
                ),
                request(
                    "Doctor cannot register patients (RBAC)",
                    "POST",
                    "/api/v1/patients/",
                    role="doctor",
                    body={},
                    tests=expect(403),
                ),
            ],
        ),
        folder(
            "01 Catalogue",
            [
                request(
                    "List medicines",
                    "GET",
                    "/api/v1/prescriptions/medicines/",
                    role="doctor",
                    tests=expect(
                        200,
                        "pm.test('catalogue seeded', () => pm.expect(body.data.length).to.be.above(0));",
                        "pm.collectionVariables.set('medicineId', body.data[0].id);",
                    ),
                ),
                request(
                    "List lab tests",
                    "GET",
                    "/api/v1/laboratory/tests/",
                    role="doctor",
                    tests=expect(
                        200,
                        "pm.collectionVariables.set('labTestId', body.data[0].id);",
                    ),
                ),
            ],
        ),
        folder(
            "02 Patient Registration",
            [
                request(
                    "Register patient",
                    "POST",
                    "/api/v1/patients/",
                    body={
                        "first_name": "Postman",
                        "last_name": "Sampleperson",
                        "date_of_birth": "1990-05-17",
                        "gender": "FEMALE",
                        "mobile": "{{mobile}}",
                        "email": "postman.sample@example.test",
                        "address": "7 Fictional Lane, Testville",
                        "blood_group": "O+",
                    },
                    prerequest=js(
                        "const n = Math.floor(100000000 + Math.random() * 899999999);",
                        "pm.collectionVariables.set('mobile', '8' + n);",
                    ),
                    tests=expect(
                        201,
                        "pm.test('patient id format', () => pm.expect(body.data.patient_id).to.match(/^PAT-\\d+$/));",
                        "pm.collectionVariables.set('patientId', body.data.patient_id);",
                    ),
                ),
                request(
                    "Duplicate registration is rejected",
                    "POST",
                    "/api/v1/patients/",
                    body={
                        "first_name": "Postman",
                        "last_name": "Sampleperson",
                        "date_of_birth": "1990-05-17",
                        "gender": "FEMALE",
                        "mobile": "{{mobile}}",
                    },
                    tests=expect(
                        409,
                        "pm.test('duplicate_patient', () => pm.expect(body.error_code).to.eql('duplicate_patient'));",
                    ),
                ),
                request(
                    "Search patients",
                    "GET",
                    "/api/v1/patients/search/",
                    query=[("q", "{{mobile}}")],
                    tests=expect(
                        200,
                        "pm.test('found', () => pm.expect(body.data[0].patient_id).to.eql(pm.collectionVariables.get('patientId')));",
                    ),
                ),
            ],
        ),
        folder(
            "03 Appointment",
            [
                request(
                    "Doctor availability",
                    "GET",
                    "/api/v1/appointments/doctor-availability/",
                    query=[("doctor", "{{doctorId}}"), ("date", "{{visitDate}}")],
                    tests=expect(
                        200,
                        "const free = body.data.slots.find(s => s.is_available);",
                        "pm.test('a free slot exists on {{visitDate}} (run during clinic hours, Mon-Sat)', () => pm.expect(free).to.be.an('object'));",
                        "if (free) { pm.collectionVariables.set('slot', free.start_time); }",
                        "else { postman.setNextRequest(null); }",
                    ),
                ),
                request(
                    "Book appointment",
                    "POST",
                    "/api/v1/appointments/",
                    body={
                        "patient": "{{patientId}}",
                        "doctor": "{{doctorId}}",
                        "appointment_date": "{{visitDate}}",
                        "start_time": "{{slot}}",
                        "reason": "Fever and cough",
                    },
                    tests=expect(
                        201,
                        "pm.test('visit started', () => pm.expect(body.data.visit_stage).to.eql('SCHEDULED'));",
                        "pm.collectionVariables.set('appointmentId', body.data.id);",
                        "pm.collectionVariables.set('visitId', body.data.visit_id);",
                    ),
                ),
                request(
                    "Duplicate booking of the same slot is rejected",
                    "POST",
                    "/api/v1/appointments/",
                    body={
                        "patient": "{{patientId}}",
                        "doctor": "{{doctorId}}",
                        "appointment_date": "{{visitDate}}",
                        "start_time": "{{slot}}",
                    },
                    tests=expect(409),
                ),
            ],
        ),
        folder(
            "04 Check-in & Queue",
            [
                request(
                    "Check in",
                    "POST",
                    "/api/v1/checkins/",
                    body={"appointment": "{{appointmentId}}"},
                    tests=expect(
                        201,
                        "pm.test('token issued', () => pm.expect(body.data.token_number).to.match(/^TKN-/));",
                        "pm.collectionVariables.set('checkinId', body.data.id);",
                    ),
                ),
                request(
                    "Duplicate check-in is rejected",
                    "POST",
                    "/api/v1/checkins/",
                    body={"appointment": "{{appointmentId}}"},
                    tests=expect(409),
                ),
                request(
                    "Queue token", "GET", "/api/v1/checkins/{{checkinId}}/token/", tests=expect(200)
                ),
                request(
                    "Call patient",
                    "POST",
                    "/api/v1/checkins/{{checkinId}}/call/",
                    role="doctor",
                    body={},
                    tests=expect(
                        200,
                        "pm.test('in progress', () => pm.expect(body.data.status).to.eql('IN_PROGRESS'));",
                    ),
                ),
            ],
        ),
        folder(
            "05 Consultation, Prescription & Lab order",
            [
                request(
                    "Start consultation",
                    "POST",
                    "/api/v1/consultations/",
                    role="doctor",
                    body={
                        "visit": "{{visitId}}",
                        "chief_complaint": "Fever and dry cough for 3 days",
                        "blood_pressure": "118/76",
                        "temperature_c": "38.4",
                        "pulse_rate": 96,
                    },
                    tests=expect(
                        201, "pm.collectionVariables.set('consultationId', body.data.id);"
                    ),
                ),
                request(
                    "Add diagnosis",
                    "POST",
                    "/api/v1/consultations/{{consultationId}}/diagnoses/",
                    role="doctor",
                    body={"code": "J06.9", "description": "Acute upper respiratory infection"},
                    tests=expect(201),
                ),
                request(
                    "Add clinical note",
                    "POST",
                    "/api/v1/consultations/{{consultationId}}/notes/",
                    role="doctor",
                    body={"note_type": "OBSERVATION", "content": "Mild pharyngeal congestion."},
                    tests=expect(201),
                ),
                request(
                    "Create prescription",
                    "POST",
                    "/api/v1/prescriptions/",
                    role="doctor",
                    body={
                        "consultation": "{{consultationId}}",
                        "items": [
                            {
                                "medicine": "{{medicineId}}",
                                "dosage": "1 tablet",
                                "frequency": "TID",
                                "route": "ORAL",
                                "duration_days": 5,
                                "quantity": 15,
                            }
                        ],
                    },
                    tests=expect(
                        201, "pm.collectionVariables.set('prescriptionId', body.data.id);"
                    ),
                ),
                request(
                    "Request lab test",
                    "POST",
                    "/api/v1/laboratory/requests/",
                    role="doctor",
                    body={
                        "consultation": "{{consultationId}}",
                        "priority": "URGENT",
                        "tests": ["{{labTestId}}"],
                    },
                    tests=expect(201, "pm.collectionVariables.set('labRequestId', body.data.id);"),
                ),
                request(
                    "Complete consultation",
                    "POST",
                    "/api/v1/consultations/{{consultationId}}/complete/",
                    role="doctor",
                    body={},
                    tests=expect(
                        200,
                        "pm.test('waiting for lab', () => pm.expect(body.data.visit_stage).to.eql('LAB_PENDING'));",
                    ),
                ),
            ],
        ),
        folder(
            "06 Laboratory",
            [
                request(
                    "Billing is blocked while lab is pending",
                    "POST",
                    "/api/v1/billing/invoices/",
                    role="billing",
                    body={"visit": "{{visitId}}"},
                    tests=expect(409),
                ),
                *[
                    request(
                        f"Lab status -> {s}",
                        "POST",
                        "/api/v1/laboratory/requests/{{labRequestId}}/status/",
                        role="lab",
                        body={"status": s},
                        tests=expect(200),
                    )
                    for s in ("SAMPLE_COLLECTED", "PROCESSING")
                ],
                request(
                    "Enter results",
                    "POST",
                    "/api/v1/laboratory/requests/{{labRequestId}}/results/",
                    role="lab",
                    body={
                        "results": [
                            {
                                "lab_test": "{{labTestId}}",
                                "result_value": "11.2",
                                "is_abnormal": True,
                            }
                        ]
                    },
                    tests=expect(200),
                ),
                *[
                    request(
                        f"Lab status -> {s}",
                        "POST",
                        "/api/v1/laboratory/requests/{{labRequestId}}/status/",
                        role="lab",
                        body={"status": s},
                        tests=expect(200),
                    )
                    for s in ("COMPLETED", "REPORT_AVAILABLE")
                ],
                request(
                    "View lab report",
                    "GET",
                    "/api/v1/laboratory/requests/{{labRequestId}}/report/",
                    role="doctor",
                    tests=expect(
                        200,
                        "pm.test('result present', () => pm.expect(body.data.items[0].result_value).to.eql('11.2'));",
                    ),
                ),
            ],
        ),
        folder(
            "07 Billing & Payment",
            [
                request(
                    "Generate invoice",
                    "POST",
                    "/api/v1/billing/invoices/",
                    role="billing",
                    body={"visit": "{{visitId}}", "discount_amount": "50.00"},
                    tests=expect(
                        201,
                        "pm.collectionVariables.set('invoiceId', body.data.id);",
                        "pm.test('items billed', () => pm.expect(body.data.items.length).to.eql(3));",
                    ),
                ),
                request(
                    "Partial payment",
                    "POST",
                    "/api/v1/billing/payments/",
                    role="billing",
                    headers=[{"key": "Idempotency-Key", "value": "{{paymentKey}}"}],
                    body={"invoice": "{{invoiceId}}", "amount": "100.00", "method": "CASH"},
                    prerequest=PAY_KEY,
                    tests=expect(201),
                ),
                request(
                    "Duplicate payment (same Idempotency-Key) is rejected",
                    "POST",
                    "/api/v1/billing/payments/",
                    role="billing",
                    headers=[{"key": "Idempotency-Key", "value": "{{paymentKey}}"}],
                    body={"invoice": "{{invoiceId}}", "amount": "100.00", "method": "CASH"},
                    tests=expect(
                        409,
                        "pm.test('duplicate_payment', () => pm.expect(body.error_code).to.eql('duplicate_payment'));",
                    ),
                ),
                request(
                    "Invoice status",
                    "GET",
                    "/api/v1/billing/invoices/{{invoiceId}}/status/",
                    role="billing",
                    tests=expect(
                        200,
                        "pm.test('partially paid', () => pm.expect(body.data.status).to.eql('PARTIALLY_PAID'));",
                        "pm.collectionVariables.set('balance', body.data.balance_due);",
                    ),
                ),
                request(
                    "Pay remaining balance by card",
                    "POST",
                    "/api/v1/billing/payments/",
                    role="billing",
                    headers=[{"key": "Idempotency-Key", "value": "{{paymentKey}}"}],
                    body={
                        "invoice": "{{invoiceId}}",
                        "amount": "{{balance}}",
                        "method": "CARD",
                        "transaction_reference": "TXN-{{paymentKey}}",
                    },
                    prerequest=PAY_KEY,
                    tests=expect(201),
                ),
            ],
        ),
        folder(
            "08 Discharge",
            [
                request(
                    "Request discharge",
                    "POST",
                    "/api/v1/discharges/",
                    role="doctor",
                    body={"visit": "{{visitId}}"},
                    tests=expect(201, "pm.collectionVariables.set('dischargeId', body.data.id);"),
                ),
                request(
                    "Discharge summary",
                    "PUT",
                    "/api/v1/discharges/{{dischargeId}}/summary/",
                    role="doctor",
                    body={
                        "treatment_summary": "Antipyretics; investigations reviewed.",
                        "condition_at_discharge": "IMPROVED",
                        "follow_up_instructions": "Review after one week if symptoms persist.",
                    },
                    tests=expect(200),
                ),
                request(
                    "Final billing validation",
                    "POST",
                    "/api/v1/discharges/{{dischargeId}}/billing-validation/",
                    role="billing",
                    body={},
                    tests=expect(
                        200,
                        "pm.test('cleared', () => pm.expect(body.data.is_cleared).to.eql(true));",
                    ),
                ),
                request(
                    "Confirm discharge",
                    "POST",
                    "/api/v1/discharges/{{dischargeId}}/confirm/",
                    role="doctor",
                    body={},
                    tests=expect(
                        200,
                        "pm.test('discharged', () => pm.expect(body.data.visit_stage).to.eql('DISCHARGED'));",
                    ),
                ),
                request(
                    "Duplicate discharge is rejected",
                    "POST",
                    "/api/v1/discharges/{{dischargeId}}/confirm/",
                    role="doctor",
                    body={},
                    tests=expect(409),
                ),
                request(
                    "Visit timeline",
                    "GET",
                    "/api/v1/workflow/visits/{{visitId}}/timeline/",
                    role="doctor",
                    tests=expect(
                        200,
                        "const stages = body.data.timeline.map(t => t.to_stage).filter(Boolean);",
                        "pm.test('full journey', () => pm.expect(stages).to.eql(['SCHEDULED','CHECKED_IN','IN_CONSULTATION','LAB_PENDING','LAB_COMPLETED','BILLED','PAID','DISCHARGED']));",
                    ),
                ),
            ],
        ),
        folder(
            "09 QA Dashboard",
            [
                request(
                    "QA summary", "GET", "/api/v1/qa/summary/", role="admin", tests=expect(200)
                ),
                request(
                    "Email alert history",
                    "GET",
                    "/api/v1/qa/alerts/",
                    role="admin",
                    tests=expect(200),
                ),
                request(
                    "QA dashboard is admin-only",
                    "GET",
                    "/api/v1/qa/summary/",
                    role="reception",
                    tests=expect(403),
                ),
            ],
        ),
    ],
}

environment = {
    "id": "4f1c2b8e-his-local-environment",
    "name": "HIS Local",
    "values": [
        {"key": "baseUrl", "value": "http://localhost:8000", "enabled": True},
        {"key": "adminUser", "value": "demo.admin", "enabled": True},
        {"key": "receptionUser", "value": "demo.reception", "enabled": True},
        {"key": "doctorUser", "value": "demo.dr.mehta", "enabled": True},
        {"key": "labUser", "value": "demo.lab", "enabled": True},
        {"key": "billingUser", "value": "demo.billing", "enabled": True},
        {"key": "demoPassword", "value": "", "type": "secret", "enabled": True},
        {"key": "visitDate", "value": "", "enabled": True},
    ],
    "_postman_variable_scope": "environment",
}


def main() -> None:
    OUT.mkdir(exist_ok=True)
    (OUT / "HIS_Patient_Flow.postman_collection.json").write_text(
        json.dumps(collection, indent=2) + "\n", encoding="utf-8"
    )
    (OUT / "HIS_Local.postman_environment.json").write_text(
        json.dumps(environment, indent=2) + "\n", encoding="utf-8"
    )
    count = sum(len(f["item"]) for f in collection["item"])
    print(f"Wrote {count} requests to {OUT}")


if __name__ == "__main__":
    main()
