"""An assistant must be enabled to be published or run. Editing remains possible."""
from contextlib import closing
import time


class InvalidAvailability(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.detail = {"code": code, "message": message}


def check_publish(c, p, assistant_id, consumer):
    """Under the publication write lock, allow drafts and withdrawal even when disabled."""
    if consumer is None or consumer == "null":
        return
    if c.execute(f"SELECT 1 FROM {p}assistants WHERE id=? AND enabled=0", (assistant_id,)).fetchone():
        raise InvalidAvailability("disabled_assistant_cannot_be_published",
                                  "Enable this assistant before publishing it.")


def change(c, p, assistant_id, enabled):
    """Use the caller's write transaction for both partial and full edits."""
    if not enabled and c.execute(
        f"""SELECT 1 FROM {p}assistant_publish WHERE assistant_id=?
            AND oauth_consumer_name IS NOT NULL AND oauth_consumer_name!='null'""",
        (assistant_id,),
    ).fetchone():
        raise InvalidAvailability("published_assistant_cannot_be_disabled",
                                  "Unpublish this assistant before disabling it.")
    return bool(c.execute(f"UPDATE {p}assistants SET enabled=?, updated_at=? WHERE id=?",
                          (int(enabled), int(time.time()), assistant_id)).rowcount)


def set_enabled(db, assistant_id, enabled):
    with closing(db.get_connection()) as c, c:
        c.execute("BEGIN IMMEDIATE")
        return change(c, db.table_prefix, assistant_id, enabled)
