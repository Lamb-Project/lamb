"""The secret that must accompany the trusted identity header (LAMB's fork of Open WebUI).

In trusted-header mode Open WebUI signs in whoever the request header names. That is safe only
while nobody but the trusted caller can reach the sign-in route with that header. One proxy rule
forgotten and anyone signs in as anyone, administrators included: this is how the installations
of December 2026 were entered.

With WEBUI_AUTH_TRUSTED_SECRET set in this container, the identity header is believed only when
the request also carries that secret. LAMB holds the same value and sends it on its internal
sign-in. Without the variable nothing changes: the proxy is then the only guard.

This module imports nothing of Open WebUI, so that it can be tested on its own.
"""
import hmac
import os

SECRET_ENV = "WEBUI_AUTH_TRUSTED_SECRET"
SECRET_HEADER = "X-Trusted-Auth-Secret"


def expected_secret() -> str:
    return (os.environ.get(SECRET_ENV) or "").strip()


def header_is_trusted(headers) -> bool:
    """Whether the identity header of a request with these headers may be believed."""
    expected = expected_secret()
    if not expected:
        return True
    presented = (headers.get(SECRET_HEADER) or "").strip()
    return hmac.compare_digest(presented.encode("utf-8"), expected.encode("utf-8"))
