"""The token this KB server answers to.

Whoever presents it reads and changes every collection of every organization, and the server
is often reachable from outside through the proxy (/kb/). Its historical default and every
example value are printed in the public repository.

Local use keeps working with the default, with a warning. With LAMB_ENVIRONMENT=production
the server does not start on a missing, published or short token.
"""
import hmac
import os
import sys
from typing import Optional

TOKEN_ENV = "LAMB_API_KEY"
HISTORICAL_DEFAULT = "0p3n-w3bu!"
MIN_LENGTH = 16
# Defaults and examples published in this repository and in LAMBA's. Compared in lower case.
PUBLISHED = frozenset(value.lower() for value in (
    HISTORICAL_DEFAULT,
    "0p3n-w3bu!-wasabi",
    "t0p-s3cr3t",
    "your_secret_here",
    "your-secret-key",
    "my-secret-key-here",
    "change-me",
    "changeme",
    "CHANGE_ME_strong_random_secret",
    "secret",
    "lamb",
    "lamb_global",
    "pepino-secret-key",
    "lamb-lti-secret-key-2024",
))


def in_production() -> bool:
    return (os.getenv("LAMB_ENVIRONMENT") or "local").strip().lower() == "production"


def problem(token: Optional[str]) -> Optional[str]:
    """Why this token should not guard a server, or None. Never quotes the token."""
    token = (token or "").strip()
    if not token:
        return "is not set"
    if token.lower() in PUBLISHED:
        return "is a value published with LAMB"
    if len(token) < MIN_LENGTH:
        return f"has fewer than {MIN_LENGTH} characters"
    return None


def resolve() -> str:
    """The token to answer to, read once when the server starts."""
    token = (os.getenv(TOKEN_ENV) or "").strip()
    found = problem(token)
    if found and in_production():
        raise RuntimeError(
            f"{TOKEN_ENV} {found}. In production the KB server does not start without a token of its "
            "own: generate one with openssl rand -hex 32 and give LAMB the same value as "
            "LAMB_KB_SERVER_TOKEN."
        )
    if found:
        print(
            f"WARNING [kb-server]: {TOKEN_ENV} {found}. Whoever reaches this server can read and change "
            "every collection. Set a strong value before it is reachable from outside.",
            file=sys.stderr,
        )
    return token or HISTORICAL_DEFAULT


def matches(presented: Optional[str], expected: Optional[str]) -> bool:
    """Constant-time comparison of a presented token with the server's."""
    return hmac.compare_digest((presented or "").encode("utf-8"), (expected or "").encode("utf-8"))
