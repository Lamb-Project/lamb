"""Exercise both organization settings on disposable, signed activity records."""

import json
import os
from pathlib import Path
import subprocess
import sys

from lamb.database_manager import LambDatabaseManager


def review(command: str, *args: str) -> dict:
    run = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("delegated.py")), "teacher", command, *args],
        capture_output=True, text=True, timeout=60, check=True,
    )
    result = json.loads(run.stdout.splitlines()[-1])
    assert result["success"]
    return result["data"]


def check_transcripts() -> None:
    inventory = review("inventory")["chats"]
    for activity in ("named-seminar", "anonymous-seminar"):
        chats = [c for c in inventory if c["title"].startswith(activity + " exercise ")]
        assert len(chats) == 1, (activity, len(chats))
        chat = chats[0]
        assert chat["source"] == "activity"
        assert all(chat[key] is None for key in ("user_name", "user_email", "user_id"))
        detail = review("transcript", chat["id"])
        assert detail["id"] == chat["id"] and detail["messages"]
        assert detail["source"] == "activity"
        assert all(detail["user"][key] is None for key in ("name", "email", "id"))
        assert all(name not in json.dumps([inventory, detail]) for name in ("River Student", "Grove Student"))


def prepare_named_review() -> None:
    if os.environ.get("LAMB_DB_PATH") != "/tmp/native-chat-acceptance":
        raise RuntimeError("Only the disposable native chat fixture is supported")
    db = LambDatabaseManager()
    teacher = db.get_creator_user_by_email("teacher@example.invalid")
    org_id = teacher["organization_id"]
    settings = db.get_organization_by_id(org_id)["config"]
    analytics = settings.setdefault("analytics", {})
    assert analytics.get("anonymize_users") is not False
    check_transcripts()
    analytics["anonymize_users"] = False
    if not db.update_organization_config(org_id, settings):
        raise RuntimeError("Could not configure the synthetic teacher's organization")
    check_transcripts()
    print("Both organization settings verified for named and anonymous activities. Creator withholds both identities.")


if __name__ == "__main__":
    prepare_named_review()
