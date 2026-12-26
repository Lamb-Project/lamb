"""A preview is a short-lived draft. Never store provider responses or prompts in receipts."""
from contextlib import closing
import json
import time
import uuid

from fastapi import HTTPException
from lamb.creation_request import RETENTION
from .ai_generator import AIRubricGenerator


def generate_once(db, creation, generate, reopen=None):
    """Generate once per request number. A repeat reads the stored draft, through reopen if given."""
    p = db.table_prefix
    with closing(db.get_connection()) as connection:
        with connection:
            cur = connection.cursor()
            previous = creation.begin(cur, p)
            cur.execute(f"DELETE FROM {p}rubric_drafts WHERE expires_at <= ?", (int(time.time()),))
            if previous:
                row = cur.execute(f"SELECT rubric, explanation FROM {p}rubric_drafts WHERE id=? AND owner=?",
                                  (previous, creation.owner)).fetchone()
                if not row:
                    raise HTTPException(410, "The rubric draft was deleted")
                if not row[0]:
                    return {"success": False, "error": "Generation failed. Start a new draft."}
                rubric = json.loads(row[0])
                if reopen:
                    return reopen(rubric, row[1])
                return {"success": True, "rubric": rubric, "explanation": row[1],
                        "markdown": AIRubricGenerator._generate_markdown(rubric)}
            creation.record(cur, p, None)

        # The committed reservation prevents a second bill, even if the worker stops.
        result = generate()
        identifier = str(uuid.uuid4())
        with connection:
            cur = connection.cursor()
            cur.execute(f"""INSERT INTO {p}rubric_drafts (id, owner, rubric, explanation, expires_at)
                VALUES (?,?,?,?,?)""", (identifier, creation.owner,
                json.dumps(result['rubric']) if result.get('success') else None,
                result.get('explanation'), int(time.time()) + RETENTION))
            creation.finish(cur, p, identifier)
        return result
