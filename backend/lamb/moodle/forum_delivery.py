"""Keep a receipt while Moodle could have received a forum message.

The forum service does not provide an idempotency key. A timeout, gateway
failure or interrupted worker cannot prove a post is missing. Do not retry
the same delivery automatically or on a second approval.
"""
import hashlib
import json
import logging
import time

from moodle_cli.client.exceptions import MoodleAPIError

from lamb.private_storage import atomic_json, file_lock
from . import forum_records
from .client import MoodleRefused
from .policy import canonical_base_url
from .storage import private_root
from .writes import write_forum

logger = logging.getLogger(__name__)
UNCERTAIN = (
    "Moodle may already have published this message. Check the course forum in Moodle. "
    "Do not repeat or reword the command. If the post is missing, publish it directly in Moodle."
)


def delivery_name(record, course, key, params):
    # Pagination, hints about the thread and the token generation are not
    # part of a forum post. The same teacher can reconnect to the same site.
    target = params["forum_id"] if key == "forum.post" else params["post_id"]
    fields = [canonical_base_url(record["base_url"]), int(record["moodle_user_id"]),
              int(course), key, int(target), params["subject"], params["message"]]
    return hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()


class Deliveries:
    """One private file per owner, containing only outstanding fingerprints and times."""

    def __init__(self, runtime):
        self.folder = forum_records.folder(runtime.cache_root or private_root(), runtime.store.organization_id,
                                           runtime.store.owner_id)
        self.path = self.folder / "pending.json"

    def update(self, identity, *, reserve):
        with file_lock(self.folder):
            pending = forum_records.pending(self.path)
            if reserve:
                if identity in pending:
                    raise ValueError(UNCERTAIN)
                if len(pending) >= forum_records.MAX_OUTCOMES:
                    raise ValueError("Review outstanding Moodle posts before posting another message")
                pending[identity] = int(time.time())
            else:
                pending.pop(identity, None)
            atomic_json(self.path, pending)

    def complete(self, identity):
        try:
            self.update(identity, reserve=False)
        except (ValueError, OSError):
            # The acknowledgement is still valid. Keep the durable warning
            # if its cleanup fails, rather than inviting another send.
            logger.warning("Could not clear a Moodle forum delivery record")


def deliver(runtime, client, record, key, params, checkpoint):
    identity = delivery_name(record, runtime.context["course_id"], key, params)
    records = Deliveries(runtime)
    records.update(identity, reserve=True)
    # No lock over a Moodle call. The private file survives a worker restart.
    try:
        checkpoint()
    except Exception:
        records.complete(identity)
        raise
    try:
        result = write_forum(client, key, params)
        value = result["discussion_id" if key == "forum.post" else "post_id"]
        if type(value) is not int or value <= 0:
            raise ValueError("No Moodle post ID")
    except MoodleRefused:
        # The allowlist or Moodle explicitly refused this operation.
        records.complete(identity)
        raise
    except MoodleAPIError as exc:
        # A plugin failure or invalid response can occur after publication.
        if exc.error_code in ("invalidparameter", "invalidtoken", "requireloginerror"):
            records.complete(identity)
            raise ValueError("Moodle rejected this request. Check the message and connection before approving again.") from None
        raise ValueError(UNCERTAIN) from None
    except Exception:
        raise ValueError(UNCERTAIN) from None
    records.complete(identity)
    return result
