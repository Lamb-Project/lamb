"""Reopen a long LEGATUS lesson. Inspect the next provider input without a live model."""
import copy
import json
import threading
import uuid

import pytest

from lamb.aac import result_store as store
from lamb.aac import turn_projection as projection
from lamb.aac.liteshell.shell import LiteShell, ShellResult
from tests.test_aac_legacy import agent, message, turn


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def school(tmp_path, monkeypatch):
    monkeypatch.setenv("LAMB_DB_PATH", str(tmp_path.resolve()))
    return LiteShell("", "fixture", "teacher@example.invalid", 5, user_id=42)


def result(shell, command, fields, key="read", *, small=False, crowded=False):
    loop, _, _ = agent([])
    loop.shell = shell
    records = [{"title": "term " * 50, "id": n, "name": "source name", "essay": "x" * 300} for n in range(80)]
    body = {"summary": "text" * 3000} if small else {"messages": records}
    if crowded:
        body.update({f"other_{n}": "field" for n in range(20)})
    body.update(fields)
    tool = loop._result_message(ShellResult(True, data=body).to_dict(), command, role="tool", tool_call_id=key)
    return [{"role": "assistant", "tool_calls": [{"id": key}]}, tool,
            {"role": "assistant", "content": "Finished reviewing the file."}]


def receipt(messages):
    planned = projection.plan(messages)
    assert len(planned.replacements[1].encode()) <= 1024
    return json.loads(planned.replacements[1])


ITEM = str(uuid.UUID("ec431572-9e45-47f4-96df-c746357ed008"))


@pytest.mark.parametrize("command,field", [
    ("lamb rubric get " + ITEM, "rubric_id"),
    ("lamb assistant chat 101 --message hello", "chat_id"),
    ("lamb analytics chat-detail 101 " + ITEM, "id"),
    ("moodle import status " + ITEM, "import_id"),
    ("moodle folder status " + ITEM, "batch_id"),
])
@pytest.mark.parametrize("crowded", [False, True])
def test_receipt_keeps_exact_handle_but_no_row_data(school, command, field, crowded):
    seq = result(school, command, {field: ITEM, "student_id": ITEM, "email": "never@example.invalid"},
                 crowded=crowded)
    if crowded:
        initial = json.loads(seq[1]["_aac_model_content"])["data"]
        # One list, twenty other fields and three explicitly supplied fields.
        assert len(initial) == 13 and initial["_omitted_keys"] == 12
    saved = copy.deepcopy(seq)
    previous = receipt(seq)
    assert previous["context_result"]["stored"] is True
    assert previous.get("data") == {field: ITEM}
    assert "source name" not in json.dumps(previous)
    assert saved == seq


@pytest.mark.parametrize("bad", [True, -3, "a" * 32, ITEM + " extra", ITEM.upper(), {"id": ITEM}, ["note"]])
def test_only_canonical_handles_in_their_own_command(school, bad):
    seq = result(school, "lamb rubric get " + ITEM, {"rubric_id": bad, "chat_id": ITEM,
                                                    "import_id": ITEM, "user_id": ITEM})
    assert "data" not in receipt(seq)


async def delivered(shell, history, streaming=False):
    loop, model, _ = agent([message("Continuing the lesson.")])
    loop.shell = shell
    saved = copy.deepcopy(history)
    loop.conversation = history.copy()
    await turn(loop, streaming, text="What can you still read?")
    assert loop.conversation[:len(saved)] == saved
    return [json.loads(m["content"]) for m in model.calls[0]["messages"] if m["role"] == "tool"]


@pytest.mark.anyio
@pytest.mark.parametrize("streaming", [False, True])
async def test_real_quota_on_reopen_with_33_results_and_no_snapshot_reads(school, monkeypatch, streaming):
    history = []
    for n in range(33):
        history += result(school, "lamb rubric get " + ITEM, {"rubric_id": ITEM}, "read-" + str(n))
    repository = store.ResultStore(5, 42)
    assert len(list(repository.folder.glob("*.json"))) == 32
    first = json.loads(history[1]["_aac_model_content"])["context_result"]["result_id"]
    assert not (repository.folder / (first + ".json")).exists()
    monkeypatch.setattr(store.ResultStore, "read", lambda *args: pytest.fail("No automatic read"))
    answers = await delivered(school, history, streaming)
    assert len(answers) == 33
    assert answers[0]["context_result"]["stored"] is False
    assert first not in json.dumps(answers[0]) and "data" not in answers[0]
    assert all(r["context_result"]["stored"] and r["data"]["rubric_id"] == ITEM for r in answers[1:])
    assert all(len(store.encode(r)) <= 1024 for r in answers)


@pytest.mark.anyio
async def test_no_other_owner_or_organization_supplies_readback(school):
    history = result(school, "moodle import status " + ITEM, {"import_id": ITEM})
    for org, person in ((5, 50), (6, 42)):
        other = LiteShell("", "fixture", "other@example.invalid", org, user_id=person)
        earlier, = await delivered(other, history)
        assert not earlier["context_result"]["stored"] and "read_command" not in earlier["context_result"]


@pytest.mark.anyio
async def test_small_view_survives_but_evicted_reference_cannot_be_followed(school, monkeypatch):
    monkeypatch.setattr(store, "MAX_RESULTS", 1)
    first = result(school, "lamb assistant chat 101 --message hello", {"chat_id": ITEM}, small=True)
    view = json.loads(first[1]["_aac_model_content"])
    original, = await delivered(school, first)
    assert original == view
    result(school, "lamb rubric get " + ITEM, {"rubric_id": ITEM})
    earlier, = await delivered(school, first)
    assert not earlier["context_result"]["stored"]
    assert view["context_result"]["result_id"] not in json.dumps(earlier)
    assert earlier["data"] == view["data"]


@pytest.mark.anyio
async def test_one_directory_check_per_turn_outside_event_loop_and_retry_after_failure(school, monkeypatch):
    history = result(school, "lamb rubric get " + ITEM, {"rubric_id": ITEM}, "a")
    history += result(school, "moodle folder status " + ITEM, {"batch_id": ITEM}, "b")
    main_thread = threading.get_ident()
    scanned = []
    check = store.ResultStore.retained_ids

    def available(owner):
        scanned.append(threading.get_ident())
        if len(scanned) == 1:
            raise OSError("Temporary storage issue")
        return check(owner)

    monkeypatch.setattr(store.ResultStore, "retained_ids", available)
    assert not await delivered(school, [])
    assert not scanned
    unavailable = await delivered(school, history)
    assert all(not answer["context_result"]["stored"] for answer in unavailable)
    assert all(answer["context_result"]["stored"] for answer in await delivered(school, history))
    assert len(scanned) == 2 and main_thread not in scanned


@pytest.mark.anyio
async def test_followup_to_an_evicted_page_keeps_neither_path_nor_command(school, monkeypatch):
    monkeypatch.setattr(store, "MAX_RESULTS", 1)
    original = result(school, "lamb rubric get " + ITEM, {"rubric_id": ITEM})
    previous = json.loads(original[1]["_aac_model_content"])["context_result"]["result_id"]
    repo = store.ResultStore(5, 42)
    page = store.page(repo.read(previous), "/data/messages", 33)
    loop, _, _ = agent([])
    loop.shell = school
    original[1] = loop._result_message(ShellResult(True, data=page).to_dict(),
                                       store.command(previous, "/data/messages", 33),
                                       role="tool", tool_call_id="read")
    live, = await delivered(school, original)
    assert live["context_result"]["read_command"] == store.command(previous, "/data/messages", 33)
    result(school, "lamb rubric get " + ITEM, {"rubric_id": ITEM})
    gone, = await delivered(school, original)
    assert not gone["context_result"]["stored"]
    assert previous not in json.dumps(gone)
    assert "/data/messages" not in json.dumps(gone)


def test_one_missing_page_cannot_shorten_an_unanswered_or_interrupted_turn(school):
    seq = result(school, "lamb rubric get " + ITEM, {"rubric_id": ITEM})
    assert not projection.plan(seq[:-1], retained=set()).replacements
    stopped = {"interrupted_tool_indexes": [1]}
    assert not projection.plan(seq, stopped, retained=set()).replacements
    assert projection.plan(seq, retained=set()).unavailable == 1


def test_expiration_wins_over_a_still_present_file(school):
    seq = result(school, "lamb rubric get " + ITEM, {"rubric_id": ITEM})
    info = json.loads(seq[1]["_aac_model_content"])["context_result"]
    existing = store.ResultStore(5, 42).retained_ids()
    assert info["result_id"] in existing
    change = projection.plan(seq, now=info["expires_at"], retained=existing)
    assert change.unavailable == 1 and ITEM not in change.replacements[1]
    assert info["result_id"] not in change.replacements[1]


def test_an_oversize_first_preview_drops_details_before_its_handle(school):
    data = {"rubric_id": ITEM, **{f"part-{n}": ["z" * 280] * 100 for n in range(10)}}
    view = school.model_result("lamb rubric get " + ITEM, {"success": True, "data": data})
    assert len(store.encode(view)) <= store.RESULT_BYTES
    assert view["context_result"]["stored"] and view["data"] == {"rubric_id": ITEM}


def test_wrong_command_does_not_promote_a_canonical_handle(school):
    seq = result(school, "lamb assistant get 101", {"rubric_id": ITEM, "chat_id": ITEM,
                                                  "import_id": ITEM, "id": ITEM})
    assert "data" not in receipt(seq)
