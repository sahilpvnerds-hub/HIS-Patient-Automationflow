from datetime import time

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.laboratory.models import LabRequest
from apps.workflow.models import Visit
from tests.builders import book, complete_lab, completed_consultation, in_consultation
from tests.factories import LabTestFactory
from tests.helpers import fail, ok

pytestmark = [pytest.mark.api, pytest.mark.functional]

URL = "/api/v1/laboratory/"
PDF_BYTES = b"%PDF-1.4\n% sample lab report\n"


def set_status(client, lab_request_id, new_status):
    return client.post(f"{URL}requests/{lab_request_id}/status/", {"status": new_status})


@pytest.fixture
def consultation(patient, doctor, receptionist):
    return in_consultation(patient, doctor, receptionist)


@pytest.fixture
def lab_request(doctor_client, consultation, lab_test):
    return ok(
        doctor_client.post(
            f"{URL}requests/", {"consultation": consultation.id, "tests": [lab_test.id]}
        ),
        201,
    )


class TestCatalogue:
    def test_list(self, lab_client, lab_test):
        assert ok(lab_client.get(f"{URL}tests/"))[0]["code"] == lab_test.code

    def test_admin_create(self, admin_client):
        data = ok(
            admin_client.post(
                f"{URL}tests/",
                {
                    "code": "cbc",
                    "name": "Complete Blood Count",
                    "category": "HEMATOLOGY",
                    "sample_type": "BLOOD",
                    "price": "350.00",
                },
            ),
            201,
        )
        assert data["code"] == "CBC"


class TestCreateAndAssign:
    @pytest.mark.critical
    def test_create_request(self, lab_request, lab_test):
        assert lab_request["status"] == "REQUESTED"
        assert lab_request["items"][0]["lab_test_id"] == lab_test.id
        assert lab_request["items"][0]["price"] == "300.00"

    def test_create_then_assign_tests(self, doctor_client, consultation, lab_test):
        created = ok(doctor_client.post(f"{URL}requests/", {"consultation": consultation.id}), 201)
        assert created["items"] == []
        data = ok(
            doctor_client.post(f"{URL}requests/{created['id']}/tests/", {"tests": [lab_test.id]})
        )
        assert len(data["items"]) == 1

    def test_assign_duplicate_test(self, doctor_client, lab_request, lab_test):
        body = fail(
            doctor_client.post(
                f"{URL}requests/{lab_request['id']}/tests/", {"tests": [lab_test.id]}
            ),
            409,
        )
        assert body["error_code"] == "duplicate_lab_test"

    def test_assign_after_sample_collected(self, doctor_client, lab_client, lab_request):
        ok(set_status(lab_client, lab_request["id"], "SAMPLE_COLLECTED"))
        fail(
            doctor_client.post(
                f"{URL}requests/{lab_request['id']}/tests/", {"tests": [LabTestFactory().id]}
            ),
            409,
        )

    def test_duplicate_tests_in_create(self, doctor_client, consultation, lab_test):
        fail(
            doctor_client.post(
                f"{URL}requests/",
                {"consultation": consultation.id, "tests": [lab_test.id, lab_test.id]},
            ),
            400,
        )

    def test_other_doctor_cannot_order(
        self, other_doctor_client, consultation, other_doctor, receptionist, lab_test
    ):
        book(consultation.patient, other_doctor, receptionist, start=time(15, 0))
        fail(
            other_doctor_client.post(
                f"{URL}requests/", {"consultation": consultation.id, "tests": [lab_test.id]}
            ),
            403,
        )

    def test_request_after_completion_moves_visit_to_lab_pending(
        self, doctor_client, patient, doctor, receptionist, lab_test
    ):
        consultation, _ = completed_consultation(patient, doctor, receptionist)
        ok(
            doctor_client.post(
                f"{URL}requests/", {"consultation": consultation.id, "tests": [lab_test.id]}
            ),
            201,
        )
        assert Visit.objects.get(pk=consultation.visit_id).stage == Visit.Stage.LAB_PENDING


class TestStatusWorkflow:
    @pytest.mark.critical
    def test_full_lifecycle(self, lab_client, lab_request, lab_test):
        lid = lab_request["id"]
        assert ok(set_status(lab_client, lid, "SAMPLE_COLLECTED"))["sample_collected_at"]
        ok(set_status(lab_client, lid, "PROCESSING"))
        ok(
            lab_client.post(
                f"{URL}requests/{lid}/results/",
                {
                    "results": [
                        {
                            "lab_test": lab_test.id,
                            "result_value": "14.1",
                            "is_abnormal": False,
                            "remarks": "Normal",
                        }
                    ]
                },
            )
        )
        ok(set_status(lab_client, lid, "COMPLETED"))
        data = ok(set_status(lab_client, lid, "REPORT_AVAILABLE"))
        assert data["status"] == "REPORT_AVAILABLE" and data["report_available_at"]

    @pytest.mark.parametrize("target", ["PROCESSING", "COMPLETED", "REPORT_AVAILABLE"])
    def test_cannot_skip_steps(self, lab_client, lab_request, target):
        body = fail(set_status(lab_client, lab_request["id"], target), 409)
        assert body["errors"]["allowed_next_statuses"] == ["CANCELLED", "SAMPLE_COLLECTED"]

    def test_sample_collection_requires_tests(self, doctor_client, lab_client, consultation):
        created = ok(doctor_client.post(f"{URL}requests/", {"consultation": consultation.id}), 201)
        fail(set_status(lab_client, created["id"], "SAMPLE_COLLECTED"), 400)

    def test_completion_requires_all_results(self, lab_client, lab_request):
        ok(set_status(lab_client, lab_request["id"], "SAMPLE_COLLECTED"))
        ok(set_status(lab_client, lab_request["id"], "PROCESSING"))
        body = fail(set_status(lab_client, lab_request["id"], "COMPLETED"), 400)
        assert body["error_code"] == "results_missing"

    def test_results_only_while_processing(self, lab_client, lab_request, lab_test):
        fail(
            lab_client.post(
                f"{URL}requests/{lab_request['id']}/results/",
                {"results": [{"lab_test": lab_test.id, "result_value": "1"}]},
            ),
            409,
        )

    def test_results_for_unassigned_test(self, lab_client, lab_request):
        ok(set_status(lab_client, lab_request["id"], "SAMPLE_COLLECTED"))
        ok(set_status(lab_client, lab_request["id"], "PROCESSING"))
        other = LabTestFactory()
        fail(
            lab_client.post(
                f"{URL}requests/{lab_request['id']}/results/",
                {"results": [{"lab_test": other.id, "result_value": "1"}]},
            ),
            400,
        )

    def test_doctor_cannot_process(self, doctor_client, lab_request):
        fail(set_status(doctor_client, lab_request["id"], "SAMPLE_COLLECTED"), 403)

    def test_doctor_can_cancel_and_visit_progresses(
        self, doctor_client, patient, doctor, receptionist, lab_test
    ):
        consultation, lab = completed_consultation(
            patient, doctor, receptionist, lab_tests=[lab_test]
        )
        ok(set_status(doctor_client, lab.id, "CANCELLED"))
        assert Visit.objects.get(pk=consultation.visit_id).stage == Visit.Stage.LAB_COMPLETED

    def test_lab_tech_cannot_cancel(self, lab_client, lab_request):
        fail(set_status(lab_client, lab_request["id"], "CANCELLED"), 403)

    def test_cannot_cancel_after_sample(self, doctor_client, lab_client, lab_request):
        ok(set_status(lab_client, lab_request["id"], "SAMPLE_COLLECTED"))
        fail(set_status(doctor_client, lab_request["id"], "CANCELLED"), 409)

    def test_all_reports_available_completes_lab_stage(
        self, patient, doctor, receptionist, lab_tech
    ):
        consultation, lab = completed_consultation(
            patient, doctor, receptionist, lab_tests=[LabTestFactory(), LabTestFactory()]
        )
        complete_lab(lab, lab_tech)
        assert Visit.objects.get(pk=consultation.visit_id).stage == Visit.Stage.LAB_COMPLETED


class TestReports:
    def _processing(self, lab_client, lab_request):
        ok(set_status(lab_client, lab_request["id"], "SAMPLE_COLLECTED"))
        ok(set_status(lab_client, lab_request["id"], "PROCESSING"))

    def test_report_not_available_yet(self, doctor_client, lab_request):
        body = fail(doctor_client.get(f"{URL}requests/{lab_request['id']}/report/"), 409)
        assert body["error_code"] == "report_not_available"

    def test_view_report(self, doctor_client, lab_tech, lab_request):
        complete_lab(LabRequest.objects.get(pk=lab_request["id"]), lab_tech)
        data = ok(doctor_client.get(f"{URL}requests/{lab_request['id']}/report/"))
        assert data["items"][0]["result_value"] == "13.4" and data["verified_by"]

    def test_patient_cannot_see_unreleased_results(
        self, patient_client, lab_client, lab_request, lab_test
    ):
        self._processing(lab_client, lab_request)
        ok(
            lab_client.post(
                f"{URL}requests/{lab_request['id']}/results/",
                {"results": [{"lab_test": lab_test.id, "result_value": "9.9"}]},
            )
        )
        data = ok(patient_client.get(f"{URL}requests/{lab_request['id']}/"))
        assert data["items"][0]["result_value"] is None

    def test_upload_and_download_report_file(
        self, lab_client, doctor_client, lab_tech, lab_request
    ):
        self._processing(lab_client, lab_request)
        upload = SimpleUploadedFile("report.pdf", PDF_BYTES, content_type="application/pdf")
        data = ok(
            lab_client.post(
                f"{URL}requests/{lab_request['id']}/attachment/",
                {"file": upload},
                format="multipart",
            )
        )
        assert data["has_report_file"] is True
        complete_lab_from_processing(lab_client, lab_request)
        response = doctor_client.get(f"{URL}requests/{lab_request['id']}/report/file/")
        assert response.status_code == 200
        assert b"".join(response.streaming_content).startswith(b"%PDF")

    @pytest.mark.parametrize(
        "name,content",
        [
            ("report.exe", b"MZ\x90\x00"),
            ("report.pdf", b"MZ\x90\x00 not a pdf"),
            ("scan.png", b"GIF89a"),
        ],
    )
    def test_rejects_unsafe_files(self, lab_client, lab_request, name, content):
        self._processing(lab_client, lab_request)
        upload = SimpleUploadedFile(name, content)
        fail(
            lab_client.post(
                f"{URL}requests/{lab_request['id']}/attachment/",
                {"file": upload},
                format="multipart",
            ),
            400,
        )

    def test_rejects_oversized_file(self, lab_client, lab_request, settings):
        settings.LAB_REPORT_MAX_UPLOAD_MB = 0
        self._processing(lab_client, lab_request)
        upload = SimpleUploadedFile("report.pdf", PDF_BYTES)
        body = fail(
            lab_client.post(
                f"{URL}requests/{lab_request['id']}/attachment/",
                {"file": upload},
                format="multipart",
            ),
            400,
        )
        assert "too large" in body["message"]

    def test_list_filter_by_status(self, lab_client, lab_request):
        assert len(ok(lab_client.get(f"{URL}requests/", {"status": "REQUESTED"}))) == 1
        assert ok(lab_client.get(f"{URL}requests/", {"status": "COMPLETED"})) == []


def complete_lab_from_processing(lab_client, lab_request):
    for item in lab_request["items"]:
        ok(
            lab_client.post(
                f"{URL}requests/{lab_request['id']}/results/",
                {"results": [{"lab_test": item["lab_test_id"], "result_value": "7"}]},
            )
        )
    ok(set_status(lab_client, lab_request["id"], "COMPLETED"))
    ok(set_status(lab_client, lab_request["id"], "REPORT_AVAILABLE"))
