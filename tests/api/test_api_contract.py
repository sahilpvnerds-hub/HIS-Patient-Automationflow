"""API contract guard: required fields, field lists, enum values and endpoints.

Scenario: a developer changes a module (makes a field required, renames one, removes a
payment method) without knowing that Postman, the front-end or another team depends on it.
These tests fail with a list of exactly what changed; an intended change is approved with
``python scripts/update_api_contract.py`` and reviewed in the PR.
"""

import copy

import pytest

from tests.contract import build_contract, describe_changes, load_snapshot
from tests.helpers import fail, ok

pytestmark = [pytest.mark.api, pytest.mark.contract]

SNAPSHOT = load_snapshot()
HOW_TO_APPROVE = (
    "\n\nIf this change is intended: run `python scripts/update_api_contract.py`, commit "
    "tests/snapshots/api_contract.json, and update the Postman collection / API clients. "
    "If it is NOT intended, revert the serializer or view change."
)

# Every "create" endpoint and the role allowed to call it.
CREATE_ENDPOINTS = [
    ("POST /api/v1/patients/", "reception_client"),
    ("POST /api/v1/appointments/", "reception_client"),
    ("POST /api/v1/checkins/", "reception_client"),
    ("POST /api/v1/consultations/", "doctor_client"),
    ("POST /api/v1/prescriptions/", "doctor_client"),
    ("POST /api/v1/laboratory/requests/", "doctor_client"),
    ("POST /api/v1/billing/invoices/", "billing_client"),
    ("POST /api/v1/billing/payments/", "billing_client"),
    ("POST /api/v1/discharges/", "doctor_client"),
    ("POST /api/v1/accounts/users/", "admin_client"),
    ("POST /api/v1/accounts/doctors/", "admin_client"),
    ("POST /api/v1/prescriptions/medicines/", "admin_client"),
    ("POST /api/v1/laboratory/tests/", "admin_client"),
    ("POST /api/v1/auth/login/", "anon_client"),
]


def required_fields(operation: str) -> set[str]:
    component = SNAPSHOT["operations"][operation]["request"]
    return set(SNAPSHOT["components"][component]["required"])


@pytest.mark.critical
def test_api_contract_matches_approved_snapshot():
    changes = describe_changes(SNAPSHOT, build_contract())
    assert not changes, "API contract changed:\n  " + "\n  ".join(changes) + HOW_TO_APPROVE


@pytest.mark.critical
@pytest.mark.parametrize("operation,client_name", CREATE_ENDPOINTS)
def test_empty_body_lists_exactly_the_required_fields(request, operation, client_name):
    """Runtime validation must match the documented contract - no hidden required fields."""
    client = request.getfixturevalue(client_name)
    path = operation.split(" ", 1)[1]
    body = fail(client.post(path, {}, format="json"), 400)
    assert body["error_code"] == "validation_error"
    assert set(body["errors"]) == required_fields(operation), (
        "Fields reported as missing differ from the approved contract" + HOW_TO_APPROVE
    )


VALID_PATIENT = {
    "first_name": "Asha",
    "last_name": "Sampleton",
    "date_of_birth": "1990-05-17",
    "gender": "FEMALE",
    "mobile": "9123456780",
}


@pytest.mark.parametrize("missing", sorted(required_fields("POST /api/v1/patients/")))
def test_each_required_patient_field_is_enforced_on_its_own(reception_client, missing):
    payload = {k: v for k, v in VALID_PATIENT.items() if k != missing}
    body = fail(reception_client.post("/api/v1/patients/", payload, format="json"), 400)
    assert set(body["errors"]) == {missing}


def test_valid_patient_payload_needs_nothing_else(reception_client):
    ok(reception_client.post("/api/v1/patients/", VALID_PATIENT, format="json"), 201)


@pytest.mark.parametrize("missing", ["invoice", "amount", "method"])
def test_each_required_payment_field_is_enforced(billing_client, missing):
    payload = {"invoice": 1, "amount": "1.00", "method": "CASH"}
    payload.pop(missing)
    body = fail(
        billing_client.post(
            "/api/v1/billing/payments/", payload, format="json", HTTP_IDEMPOTENCY_KEY="k"
        ),
        400,
    )
    assert missing in body["errors"]


def test_optional_patient_text_fields_may_be_blank(reception_client):
    payload = {**VALID_PATIENT, "email": "", "address": ""}
    data = ok(reception_client.post("/api/v1/patients/", payload, format="json"), 201)
    assert data["blood_group"] == "UNKNOWN"  # omitted choice field falls back to its default


def test_blank_choice_is_rejected_rather_than_stored(reception_client):
    payload = {**VALID_PATIENT, "blood_group": ""}
    body = fail(reception_client.post("/api/v1/patients/", payload, format="json"), 400)
    assert set(body["errors"]) == {"blood_group"}


class TestContractChangeDetection:
    """The guard itself: the kinds of silent change it must catch and explain."""

    def changed(self, mutate) -> list[str]:
        current = copy.deepcopy(SNAPSHOT)
        mutate(current["components"], current["operations"])
        return describe_changes(SNAPSHOT, current)

    def test_new_required_field_is_flagged_as_breaking(self):
        def mutate(components, _ops):
            component = components["PatientWriteRequest"]
            component["fields"] = sorted([*component["fields"], "national_id"])
            component["required"] = sorted([*component["required"], "national_id"])

        assert self.changed(mutate) == [
            "BREAKING  PatientWriteRequest: new field 'national_id' is now REQUIRED "
            "(clients that do not send it get HTTP 400)"
        ]

    def test_optional_field_made_required_is_flagged(self):
        def mutate(components, _ops):
            components["PatientWriteRequest"]["required"].append("email")

        assert "existing field 'email' is now REQUIRED" in self.changed(mutate)[0]

    def test_required_field_made_optional_is_flagged(self):
        def mutate(components, _ops):
            components["PatientWriteRequest"]["required"].remove("mobile")

        assert self.changed(mutate) == [
            "changed   PatientWriteRequest: field 'mobile' is no longer required"
        ]

    def test_removed_field_is_flagged_as_breaking(self):
        def mutate(components, _ops):
            components["Patient"]["fields"].remove("blood_group")

        assert self.changed(mutate) == ["BREAKING  Patient: field 'blood_group' removed"]

    def test_removed_enum_value_is_flagged_as_breaking(self):
        def mutate(components, _ops):
            components["MethodEnum"]["enum"].remove("UPI")

        assert self.changed(mutate) == ["BREAKING  MethodEnum: allowed value 'UPI' removed"]

    def test_removed_endpoint_is_flagged_as_breaking(self):
        def mutate(_components, ops):
            del ops["POST /api/v1/billing/payments/"]

        assert self.changed(mutate) == [
            "BREAKING  endpoint removed: POST /api/v1/billing/payments/"
        ]

    def test_new_optional_field_is_flagged_but_not_breaking(self):
        def mutate(components, _ops):
            components["PatientWriteRequest"]["fields"].append("nickname")

        changes = self.changed(mutate)
        assert changes == ["added     PatientWriteRequest: optional field 'nickname'"]
