"""Checks shared by every LTI 1.1 launch route.

An LTI 1.1 launch is authenticated by one thing only: the OAuth signature made
with the secret shared between the LMS and LAMB. The consumer key travels in the
form that the user's browser posts, so it is never a secret, and every other
field of a launch (role, user, LMS name) is written by whoever signs it. A secret
that can be guessed therefore lets anyone enter as any user with any role.

These helpers keep that secret from being a known or trivial string, compare
signatures in constant time and keep signatures out of the log.
"""
import hmac
import os
import threading
import time
from typing import Optional

# Example and default values that this repository has published, as a default in
# a Compose file, in an example environment file, in the code or in the
# documentation. A secret equal to one of them is known to every reader of the
# repository. Compared without regard to case or surrounding blanks.
PUBLIC_EXAMPLE_SECRETS = frozenset(value.lower() for value in (
    "lamb-lti-secret-key-2024",
    "pepino-secret-key",
    "0p3n-w3bu!",
    "0p3n-w3bu!-wasabi",   # default bearer in the public source of LAMBA (backend/lamb_api_service.py)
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
))

# Shortest secret accepted when an administrator saves one.
MIN_SECRET_LENGTH = 16
# Shortest secret a launch is accepted with. Lower than the above so that a
# secret saved before this check existed keeps working unless it is trivial.
MIN_ACCEPTED_SECRET_LENGTH = 8

ALLOW_WEAK_ENV = "LAMB_ALLOW_WEAK_LTI_SECRETS"


def secret_problem(secret: Optional[str], consumer_key: Optional[str] = None,
                   minimum: int = MIN_ACCEPTED_SECRET_LENGTH) -> Optional[str]:
    """Why this LTI secret must not be used, or None when it is acceptable.

    The answer never contains the secret.
    """
    value = (secret or "").strip()
    if not value:
        return "no secret is configured"
    if value.lower() in PUBLIC_EXAMPLE_SECRETS:
        return "the secret is an example value published with LAMB"
    if consumer_key is not None and value == str(consumer_key).strip():
        return "the secret is the same as the consumer key"
    if len(value) < minimum:
        return f"the secret is shorter than {minimum} characters"
    return None


def weak_secrets_allowed() -> bool:
    """Whether the operator has asked to keep accepting launches signed with a weak secret.

    Meant only for the time it takes to change the secret in the LMS as well.
    """
    return os.getenv(ALLOW_WEAK_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def launch_refusal(secret: Optional[str], consumer_key: Optional[str] = None) -> Optional[str]:
    """Reason to refuse every launch that depends on this secret, or None.

    Returns None for a weak secret when the operator has set LAMB_ALLOW_WEAK_LTI_SECRETS;
    the caller is expected to log that case, see `weak_but_allowed`.
    """
    problem = secret_problem(secret, consumer_key)
    if problem and not weak_secrets_allowed():
        return problem
    return None


def weak_but_allowed(secret: Optional[str], consumer_key: Optional[str] = None) -> Optional[str]:
    """The problem of a weak secret that is being accepted because of the override, or None."""
    problem = secret_problem(secret, consumer_key)
    return problem if problem and weak_secrets_allowed() else None


def signatures_match(computed: Optional[str], received: Optional[str]) -> bool:
    """Compare two OAuth signatures in constant time. False when either is missing."""
    if not computed or not received or not isinstance(received, str):
        return False
    return hmac.compare_digest(computed.encode("utf-8"), received.encode("utf-8"))


def keys_match(expected: Optional[str], received: Optional[str]) -> bool:
    """Compare two consumer keys in constant time."""
    if not expected or not received or not isinstance(received, str):
        return False
    return hmac.compare_digest(str(expected).encode("utf-8"), received.encode("utf-8"))


# --- Old and repeated launches ---------------------------------------------------------------
# A signed launch is a form, and whoever saw it can post it again: from a browser's history, a
# proxy that records request bodies, a screen recording. OAuth 1.0 carries two fields against
# that, the time of signing and a number used once, and the signature covers both.

MAX_AGE_ENV = "LTI_MAX_LAUNCH_AGE_SECONDS"
DEFAULT_MAX_AGE = 600
# An LMS whose clock runs ahead of this server's dates its launches in the future.
MAX_CLOCK_AHEAD = 300
STALE_LAUNCH_DETAIL = ("This launch has expired or was already used. Go back to the course and open "
                       "the activity again.")
_SEEN_LIMIT = 50000
_seen = {}
_seen_lock = threading.Lock()
_pruned_at = 0.0


def max_launch_age() -> int:
    """Seconds a signed launch stays usable. 0 turns the check off."""
    raw = (os.getenv(MAX_AGE_ENV) or "").strip()
    if not raw:
        return DEFAULT_MAX_AGE
    try:
        return max(0, int(raw))
    except ValueError:
        return DEFAULT_MAX_AGE


def stale_launch(post_data, now: Optional[float] = None) -> Optional[str]:
    """Why a launch is refused as old or repeated, or None.

    Call it only after the signature has been verified: until then these fields prove nothing,
    and an unsigned request must not be able to fill the memory of used numbers. That memory is
    kept per process. With several worker processes a repeat can reach another one inside the
    time window, so the window is the guarantee and the memory an addition to it.
    """
    global _pruned_at
    window = max_launch_age()
    if window <= 0:
        return None
    now = time.time() if now is None else now
    try:
        signed_at = int(str(post_data.get("oauth_timestamp") or "").strip())
    except ValueError:
        return "it carries no usable oauth_timestamp"
    age = now - signed_at
    if age > window:
        return f"it was signed {int(age)} seconds ago (limit {window})"
    if age < -MAX_CLOCK_AHEAD:
        return (f"it is dated {int(-age)} seconds in the future (limit {MAX_CLOCK_AHEAD}): "
                "compare the clocks of the LMS and of this server")
    nonce = str(post_data.get("oauth_nonce") or "").strip()
    if not nonce:
        return "it carries no oauth_nonce"
    used = (str(post_data.get("oauth_consumer_key") or ""), signed_at, nonce)
    with _seen_lock:
        if now - _pruned_at > 60 or len(_seen) >= _SEEN_LIMIT:
            for key in [key for key, until in _seen.items() if until < now]:
                del _seen[key]
            _pruned_at = now
        if used in _seen:
            return "it was already used"
        if len(_seen) >= _SEEN_LIMIT:
            # Full of launches still inside the window: refuse rather than forget one of them.
            return "too many launches inside the time window"
        _seen[used] = signed_at + window + MAX_CLOCK_AHEAD
    return None
