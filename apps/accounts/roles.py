"""Role groups used by view permission maps."""

from apps.accounts.models import User

Role = User.Role

ADMIN = frozenset({Role.ADMIN})
RECEPTION = frozenset({Role.ADMIN, Role.RECEPTIONIST})
FRONT_DESK = frozenset({Role.ADMIN, Role.RECEPTIONIST, Role.NURSE})
DOCTORS = frozenset({Role.DOCTOR})
LAB = frozenset({Role.ADMIN, Role.LAB_TECHNICIAN})
BILLING = frozenset({Role.ADMIN, Role.BILLING_CLERK})
CLINICAL = frozenset({Role.ADMIN, Role.DOCTOR, Role.NURSE})
STAFF = frozenset(
    {
        Role.ADMIN,
        Role.RECEPTIONIST,
        Role.DOCTOR,
        Role.NURSE,
        Role.LAB_TECHNICIAN,
        Role.BILLING_CLERK,
    }
)
EVERYONE = STAFF | {Role.PATIENT}

# Roles that may see every patient's records (others are row-scoped).
UNRESTRICTED_PATIENT_ACCESS = frozenset(
    {Role.ADMIN, Role.RECEPTIONIST, Role.NURSE, Role.BILLING_CLERK}
)
