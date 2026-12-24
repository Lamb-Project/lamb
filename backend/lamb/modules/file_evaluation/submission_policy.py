"""Apply the teacher's deadline and the existing PDF upload allowance to assessment."""
from datetime import datetime, timezone
import math
import time

from lamb import media_policy


class SubmissionClosed(ValueError):
    def __init__(self):
        super().__init__("The deadline has passed. Ask the instructor to reopen submissions.")


class SubmissionTooLarge(ValueError):
    def __init__(self, limit):
        self.limit = limit
        super().__init__(f"The PDF exceeds the limit of {limit} bytes.")


def deadline_seconds(value):
    """UTC epoch seconds. A legacy wall time without a zone has no unambiguous cut-off."""
    if value is None or value == "":
        return None
    if type(value) in (float, int):
        seconds = value / 1000 if value >= 1_000_000_000_000 else value
        if not math.isfinite(seconds) or not 0 <= seconds < 253402300800:
            raise ValueError("Invalid deadline")
        return seconds
    if not isinstance(value, str):
        raise ValueError("Invalid deadline")
    date = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if date.tzinfo is None:
        return None
    return date.astimezone(timezone.utc).timestamp()


def validate_deadline(value):
    try:
        deadline_seconds(value)
    except (ValueError, TypeError, OverflowError, OSError):
        raise ValueError("Enter a valid date and time.") from None


def now():
    return time.time()


def state(cfg, *, at=None):
    value = cfg.get("deadline")
    try:
        instant = deadline_seconds(value)
    except (ValueError, OverflowError, OSError):
        instant = None
    return {"deadline_needs_review": instant is None and value not in (None, ""),
            "submissions_closed": instant is not None and (now() if at is None else at) >= instant}


def limit_bytes(conn, prefix, activity_id):
    # The activity uses the same byte allowance as a classroom upload. Turning
    # off chat attachments does not disable a teacher's assessment assignment.
    cursor = conn.cursor()
    cursor.row_factory = None
    policy, _ = media_policy.activity_policy(cursor, prefix, activity_id)
    return policy["limit_bytes"]


def require_open(cfg, *, at=None):
    if state(cfg, at=at)["submissions_closed"]:
        raise SubmissionClosed()


def check(conn, prefix, activity, cfg, size, *, started_at=None):
    require_open(cfg, at=started_at)
    limit = limit_bytes(conn, prefix, activity)
    if not limit:
        raise ValueError("Activity not found")
    if size > limit:
        raise SubmissionTooLarge(limit)
    return limit
