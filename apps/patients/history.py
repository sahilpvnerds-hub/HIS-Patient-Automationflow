"""Builds the consolidated clinical/financial history of a patient."""

from apps.patients.models import Patient


def build_patient_history(patient: Patient) -> dict:
    from apps.appointments.models import Appointment
    from apps.billing.models import Invoice
    from apps.consultations.models import Consultation
    from apps.discharges.models import Discharge
    from apps.laboratory.models import LabRequest
    from apps.prescriptions.models import Prescription

    appointments = Appointment.objects.filter(patient=patient).select_related("doctor__user")
    consultations = (
        Consultation.objects.filter(patient=patient)
        .select_related("doctor__user")
        .prefetch_related("diagnoses")
    )
    prescriptions = Prescription.objects.filter(patient=patient).prefetch_related("items__medicine")
    lab_requests = LabRequest.objects.filter(patient=patient).prefetch_related("items__lab_test")
    invoices = Invoice.objects.filter(patient=patient)
    discharges = Discharge.objects.filter(patient=patient)

    return {
        "patient_id": patient.patient_id,
        "name": patient.full_name,
        "status": patient.status,
        "visits": [
            {
                "visit_number": v.visit_number,
                "stage": v.stage,
                "doctor": v.doctor.name,
                "created_at": v.created_at,
                "closed_at": v.closed_at,
            }
            for v in patient.visits.select_related("doctor__user").order_by("-id")
        ],
        "appointments": [
            {
                "appointment_number": a.appointment_number,
                "doctor": a.doctor.name,
                "date": a.appointment_date,
                "start_time": a.start_time,
                "status": a.status,
            }
            for a in appointments.order_by("-appointment_date", "-start_time")
        ],
        "consultations": [
            {
                "consultation_number": c.consultation_number,
                "doctor": c.doctor.name,
                "status": c.status,
                "chief_complaint": c.chief_complaint,
                "diagnoses": [
                    {"code": d.code, "description": d.description, "is_primary": d.is_primary}
                    for d in c.diagnoses.all()
                ],
                "started_at": c.started_at,
                "completed_at": c.completed_at,
            }
            for c in consultations.order_by("-id")
        ],
        "prescriptions": [
            {
                "prescription_number": p.prescription_number,
                "status": p.status,
                "medicines": [i.medicine.name for i in p.items.all()],
                "created_at": p.created_at,
            }
            for p in prescriptions.order_by("-id")
        ],
        "lab_requests": [
            {
                "request_number": r.request_number,
                "status": r.status,
                "tests": [i.lab_test.name for i in r.items.all()],
                "created_at": r.created_at,
            }
            for r in lab_requests.order_by("-id")
        ],
        "invoices": [
            {
                "invoice_number": i.invoice_number,
                "status": i.status,
                "total_amount": i.total_amount,
                "amount_paid": i.amount_paid,
            }
            for i in invoices.order_by("-id")
        ],
        "discharges": [
            {
                "discharge_number": d.discharge_number,
                "status": d.status,
                "confirmed_at": d.confirmed_at,
            }
            for d in discharges.order_by("-id")
        ],
        "activities": [
            {
                "action": a.action,
                "message": a.message,
                "from_stage": a.from_stage,
                "to_stage": a.to_stage,
                "created_at": a.created_at,
            }
            for a in patient.activities.all()[:100]
        ],
    }
