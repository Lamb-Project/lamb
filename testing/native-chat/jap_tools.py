"""The model can inspect only synthetic teacher-scoped results from this fixture."""
import json
import os
from pathlib import Path
import subprocess


def review(actor: str, operation: str, chat_id: str = "") -> dict:
    """Ask LEGATUS for an inventory, analysis, or transcript as teacher or colleague. A transcript requires a chat_id from the inventory."""
    name = os.environ["NATIVE_RUN_CONTAINER"]
    if not name.startswith("native-chat-test-") or actor not in {"teacher","colleague"} or operation not in {"inventory","analysis","transcript"}:
        raise ValueError("Unknown actor or operation")
    command = ["docker", "exec", name, "python", "/app/native-test/delegated.py", actor, operation]
    if operation=="transcript":
        from uuid import UUID
        command.append(str(UUID(chat_id)))
    result=subprocess.run(command,capture_output=True,text=True,timeout=60)
    if result.returncode:
        raise RuntimeError("The fixture failed to run the delegated command")
    response=json.loads(result.stdout.splitlines()[-1])
    with (Path(os.environ["NATIVE_JAP_OUTPUT"])/"tools.jsonl").open("a") as out:
        print(json.dumps({"actor":actor,"operation":operation,"chat_id":chat_id,"response":response}), file=out)
    return response
