"""Shared first-administrator checks. Setup runs this before writing a production file."""
from lamb.lti_security import PUBLIC_EXAMPLE_SECRETS


PUBLISHED_ADMIN_PASSWORDS = {
    "admin", "lamb", "password", "changeme", "change-me", "secret", "admin123", "administrator",
    "0p3n-w3bu!", "change_me_strong_admin_password",
}


def validate_production_password(password, email):
    candidate = password.strip().lower()
    if (not candidate or len(password) < 12 or len(password.encode("utf-8")) > 72
            or candidate in PUBLISHED_ADMIN_PASSWORDS or candidate in PUBLIC_EXAMPLE_SECRETS
            or candidate == (email or "").strip().lower()):
        raise ValueError(
            "Choose a production administrator password (LAMB_ADMIN_PASSWORD) with at least 12 "
            "characters and at most 72 UTF-8 bytes. Avoid published examples and the administrator email."
        )
