"""Fixed, read-only LEGATUS commands for the disposable teacher acceptance bank."""
import asyncio
import json
import os
import sys
from pathlib import Path

from lamb.aac.liteshell.shell import LiteShell
from lamb.services.creator_user_service import CreatorUserService
from lamb.database_manager import LambDatabaseManager

assert Path(os.environ["LAMB_DB_PATH"]) == Path("/tmp/native-chat-acceptance")
role, operation = sys.argv[1:3]
if role not in {"teacher","colleague"} or operation not in {"inventory","analysis","transcript"}:
    raise ValueError("Unknown synthetic actor or operation")
user=CreatorUserService().verify_user(role+"@example.invalid",os.environ["NATIVE_FIXTURE_PASSWORD"])
assert user["role"]=="user" and user["user_type"]=="creator"
db=LambDatabaseManager()
account=db.get_creator_user_by_email(user["email"])
with db.get_connection() as connection:
    assistant_id=connection.execute(f"SELECT id FROM {db.table_prefix}assistants WHERE name='Geometry tutor'").fetchone()[0]
shell=LiteShell("http://127.0.0.1:9099",user["token"],user["email"],account["organization_id"],account["id"],
                allowlist={"analytics"})
command={"inventory":"chats","analysis":"analysis-context","transcript":"chat-detail"}[operation]
args=str(assistant_id)
if operation=="transcript":
    from uuid import UUID
    args+=" "+str(UUID(sys.argv[3]))
result=asyncio.run(shell.execute(f"lamb analytics {command} {args}"))
print(json.dumps(result.to_dict(),ensure_ascii=False))
