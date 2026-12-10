"""Response assertions.

Failure messages are deliberately short (status, API message, error code, field names) - they
end up in CI annotations and QA alert e-mails, which must not carry whole response payloads.
"""


def _describe(response, body) -> str:
    if not isinstance(body, dict):
        return f"HTTP {response.status_code}"
    parts = [f"HTTP {response.status_code}", repr(body.get("message", ""))]
    if body.get("error_code"):
        parts.append(f"error_code={body['error_code']}")
    errors = body.get("errors")
    if isinstance(errors, dict) and errors:
        parts.append(f"error fields={sorted(errors)}")
    return ", ".join(parts)


def ok(response, status_code: int = 200):
    """Assert an enveloped success response and return its ``data``."""
    body = response.json()
    assert (
        response.status_code == status_code
    ), f"Expected HTTP {status_code} success, got {_describe(response, body)}"
    assert body["success"] is True, f"Envelope success flag is false: {_describe(response, body)}"
    return body["data"]


def fail(response, status_code: int):
    """Assert an enveloped error response and return the body."""
    body = response.json()
    assert (
        response.status_code == status_code
    ), f"Expected HTTP {status_code} error, got {_describe(response, body)}"
    assert body["success"] is False, f"Envelope success flag is true: {_describe(response, body)}"
    assert "message" in body and "errors" in body, f"Malformed error envelope: {sorted(body)}"
    return body
