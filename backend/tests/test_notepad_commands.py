"""Notepad CLI parity, approval and the actual Creator transport when installed."""
import asyncio
from importlib.util import find_spec
import json
from pathlib import Path
import shlex
import uuid

import pytest

from lamb.aac.approval_controls import card, validate_decision
from lamb.aac.approvals import render_details
from lamb.aac.authorization import ActionAuthorizer, allowed_commands
from lamb.aac.liteshell.shell import LiteShell, prepare_command
from tests import test_aac_authoring as authoring
from tests.test_aac_legacy import agent, message, tool
from tests.test_admin_keys import place


UID = "e" * 32
ADD = f'lamb notepad add-page {UID} --revision 2 --title "Water" --text "Second exercise"'
BOOK = dict(id=UID, name="Science", revision=2, is_owner=True, owner_name="Ana", is_shared=False,
            page_count=1, pages=[dict(title="Heat", text="First exercise")])


def test_notebook_and_notepad_are_separate_and_writes_need_authorization():
    from lamb.aac.contract import command_reference
    assert "{{PAGE:exercises:{{RANDOM:1-3}}}}" in command_reference(allowed_commands(["creator"]))
    assert "Notepad" not in command_reference({"notebook.write"})
    keys = ("notepad.get", "notepad.list", "notepad.create", "notepad.add-page")
    assert set(keys) <= allowed_commands(["creator"])
    assert [ActionAuthorizer().check(k) for k in keys] == ["auto","auto","ask","ask"]
    assert ActionAuthorizer().check("notebook.write") == "auto"
    review = render_details({"command": ADD}, "en", False)
    assert "Water" in review and "Second exercise" in review and UID in review


def test_a_write_waits_for_the_exact_card():
    async def exercise():
        a, _, shell = agent([message("", [tool(ADD)]), message("Saved.")])
        a.required_skill = lambda *args: None
        a.skill_state = {"ui_language": "en"}
        await a.chat("Append the exercise")
        review = card(a.pending_action, a.skill_state)
        shell.execute.assert_not_awaited()
        payload = {"approval": {"action_id":review["action_id"],"decision":"approve"}}
        a.approval_decision = validate_decision({"pending_action":a.pending_action}, payload)
        await a.chat("Append")
        shell.execute.assert_awaited_once_with(ADD)
    asyncio.run(exercise())


@pytest.mark.parametrize("command", [
    "notepad get invalid", f"notepad get {UID} --page 0", "notepad list --per-page 101",
    "notepad create Empty --pages 23", "notepad create Empty --pages '[{}]'",
    f"notepad add-page {UID} --title a --text b", f"notepad add-page {UID} --revision 1",
    "assistant create Quiz --notepad lab=missing",
    f"assistant update 5 --notepad lab={UID} --prompt-filters null"
])
def test_preflight_refuses_invalid_arguments(command):
    with pytest.raises(ValueError):
        prepare_command("lamb " + command)


def test_notepad_appends_require_fresh_content_and_return_only_labels():
    async def exercise():
        shell, h = authoring.Authoring().shell()
        h.get.return_value = BOOK
        current = await shell.execute(f"lamb notepad get {UID}")
        assert current.success and current.data["titles"] == ["Heat"]
        assert "First exercise" not in str(current.data)
        chosen = await shell.execute(f"lamb notepad get {UID} --page 1")
        assert chosen.success and chosen.data["page"]["text"] == "First exercise"
        stale = await shell.execute(ADD.replace("revision 2", "revision 1"))
        assert not stale.success
        h.put.assert_not_awaited()
        h.put.return_value = {**BOOK, "revision": 3}
        saved = await shell.execute(ADD)
        assert saved.success and saved.data["revision"] == 3
        h.put.assert_awaited_once_with("/creator/notepads/" + UID, json={
            "name": "Science", "revision": 2, "pages": [*BOOK["pages"], dict(title="Water",text="Second exercise")]})
        h.get.return_value = {**BOOK,"is_owner":False}
        assert not (await shell.execute(ADD)).success
        assert h.put.await_count == 1
    asyncio.run(exercise())


def test_permitted_filter_and_parse_logic_match_the_standalone_client():
    backend = Path(__file__).resolve().parents[1]
    cli = backend.parent / "lamb-cli/src/lamb_cli"
    if not cli.exists():
        pytest.skip("Standalone CLI lives in a separate package")
    for filename in ["prompt_filters.py", "notepads.py"]:
        shared = (cli / filename).read_text().rstrip()
        assert (backend / "lamb/aac/liteshell" / filename).read_text().startswith(shared)


@pytest.mark.skipif(find_spec("lamb.completions.notepad_pages") is None, reason="Install the #581 page filter to run the transport journey")
def test_legatus_notepad_to_saved_assistant_and_preview(place):
    async def exercise():
        person, headers = place["people"]["member"]
        shell = LiteShell(server_url="unused", token=headers["Authorization"][7:], user_email=person["email"],
                          organization_id=person["organization_id"], user_id=person["id"],
                          allowed_commands=allowed_commands(["creator"]))

        async def run(command):
            result = await shell.execute("lamb " + command)
            assert result.success, result.error
            return result.data

        try:
            pages = json.dumps([{"title":"Sound","text":"Measure the waves."}])
            book = await run("notepad create Waves --pages " + shlex.quote(pages))
            uid = book["id"]
            assert (await run("notepad list --search Waves"))["items"][0]["id"] == uid
            updated = await run(f"notepad add-page {uid} --revision 1 --title Light --text 'Use a prism.'")
            assert updated["revision"] == 2 and updated["titles"] == ["Sound", "Light"]
            chosen = await run(f"notepad get {uid} --page 2")
            assert chosen["page"]["text"] == "Use a prism."
            prompt = "{{PAGE:physics:Sound}} {{PAGE:physics:{{RANDOM:2-2}}}}"
            created = await run(f"assistant create Study-{uuid.uuid4().hex[:6]} --notepad physics={uid}"
                                f" --system-prompt '{prompt}' --random-filter --connector bypass --llm debug-bypass"
                                " --prompt-processor simple_augment --rag-processor no_rag")
            aid = created["assistant_id"]
            sample = await run(f"assistant preview-filters {aid}")
            assert sample["system_prompt"] == "Measure the waves. Use a prism."
            assert [row["number"] for row in sample["assigned_pages"]] == [1, 2]
            await run(f"assistant update {aid} --description 'A second name'")
            assert await run(f"assistant preview-filters {aid}") == sample
        finally:
            await shell.close()
    asyncio.run(exercise())
