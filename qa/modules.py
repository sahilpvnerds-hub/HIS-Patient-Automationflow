"""Maps test identifiers to the hospital module they exercise."""

# Ordered: the first matching keyword wins (cross-cutting suites first).
MODULE_RULES: list[tuple[tuple[str, ...], str]] = [
    (("security", "auth"), "Security & Access Control"),
    (("messaging", "outbox", "caching", "cache_", "broker"), "Messaging & Caching"),
    (("workflow", "journey", "integration"), "Patient Workflow"),
    (("qa", "notification", "alert", "report"), "QA & Notifications"),
    (("appointment",), "Appointment Management"),
    (("checkin", "queue"), "Patient Check-in & Queue"),
    (("consultation", "diagnos"), "Doctor Consultation"),
    (("prescription", "medicine"), "Prescription Management"),
    (("laboratory", "lab_"), "Laboratory Management"),
    (("billing", "invoice", "payment"), "Billing & Payment"),
    (("discharge",), "Patient Discharge"),
    (("account", "doctor"), "Accounts & Doctors"),
    (("patient",), "Patient Management"),
]
DEFAULT_MODULE = "Core Platform"


def module_for(test_id: str) -> str:
    """Return the module for a pytest node id or JUnit classname.

    The test *file* name is matched first, then the full identifier.
    """
    lowered = (test_id or "").lower().replace("\\", "/")
    path_part = lowered.split("::", 1)[0]
    file_part = path_part.rsplit("/", 1)[-1]
    for candidate in (file_part, path_part, lowered):
        for keywords, module in MODULE_RULES:
            if any(keyword in candidate for keyword in keywords):
                return module
    return DEFAULT_MODULE
