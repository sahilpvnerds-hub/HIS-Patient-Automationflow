import itertools

import pytest

from apps.common.exceptions import InvalidTransitionError
from apps.workflow import services as workflow
from apps.workflow.models import ActivityLog, Visit
from tests.builders import book

pytestmark = [pytest.mark.unit]

Stage = Visit.Stage

VALID_PATH = [
    Stage.SCHEDULED,
    Stage.CHECKED_IN,
    Stage.IN_CONSULTATION,
    Stage.CONSULTATION_COMPLETED,
    Stage.LAB_PENDING,
    Stage.LAB_COMPLETED,
    Stage.BILLED,
    Stage.PAID,
    Stage.DISCHARGED,
]


def test_happy_path_is_allowed():
    for current, nxt in itertools.pairwise(VALID_PATH):
        assert workflow.can_transition(current, nxt), f"{current}->{nxt}"


@pytest.mark.parametrize(
    "current,target",
    [
        (Stage.SCHEDULED, Stage.IN_CONSULTATION),
        (Stage.SCHEDULED, Stage.DISCHARGED),
        (Stage.CHECKED_IN, Stage.BILLED),
        (Stage.IN_CONSULTATION, Stage.CANCELLED),
        (Stage.LAB_PENDING, Stage.BILLED),
        (Stage.BILLED, Stage.DISCHARGED),
        (Stage.PAID, Stage.BILLED),
        (Stage.DISCHARGED, Stage.SCHEDULED),
        (Stage.CANCELLED, Stage.CHECKED_IN),
    ],
)
def test_invalid_transitions(current, target):
    assert not workflow.can_transition(current, target)


def test_every_stage_has_a_rule():
    assert set(workflow.ALLOWED_TRANSITIONS) == set(Stage.values)
    for stage in workflow.TERMINAL_STAGES:
        assert workflow.ALLOWED_TRANSITIONS[stage] == frozenset()


def test_transition_updates_stage_and_logs(patient, doctor, receptionist):
    visit = book(patient, doctor, receptionist).visit
    workflow.transition(
        visit, Stage.CANCELLED, actor=receptionist, action="APPOINTMENT_CANCELLED", message="x"
    )
    visit.refresh_from_db()
    assert visit.stage == Stage.CANCELLED and visit.closed_at is not None
    log = ActivityLog.objects.filter(visit=visit).first()
    assert (log.from_stage, log.to_stage, log.performed_by) == (
        "SCHEDULED",
        "CANCELLED",
        receptionist,
    )


def test_invalid_transition_raises_and_leaves_state(patient, doctor, receptionist):
    visit = book(patient, doctor, receptionist).visit
    with pytest.raises(InvalidTransitionError) as exc:
        workflow.transition(
            visit, Stage.PAID, actor=receptionist, action="PAYMENT_RECEIVED", message="x"
        )
    assert exc.value.status_code == 409
    assert exc.value.errors["allowed_next_stages"] == ["CANCELLED", "CHECKED_IN"]
    visit.refresh_from_db()
    assert visit.stage == Stage.SCHEDULED


def test_require_stage(patient, doctor, receptionist):
    visit = book(patient, doctor, receptionist).visit
    workflow.require_stage(visit, frozenset({Stage.SCHEDULED}), "do x")
    with pytest.raises(InvalidTransitionError, match="Cannot do y while the visit is in SCHEDULED"):
        workflow.require_stage(visit, frozenset({Stage.PAID}), "do y")


def test_log_activity_without_authenticated_actor(patient):
    log = workflow.log_activity(patient=patient, action="PATIENT_UPDATED", message="m" * 400)
    assert log.performed_by is None and len(log.message) == 255
