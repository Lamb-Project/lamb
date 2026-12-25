"""The guides for Libraries, the new Knowledge Bases and the assistants of an earlier LAMB."""
import pytest

from lamb.aac.liteshell.commands import COMMAND_REGISTRY
from lamb.aac.pack_loader import WORKSPACE, packs_root, read_pack
from lamb.aac.skill_routing import select_workflow

PACK = read_pack(packs_root() / WORKSPACE)
ROUTING = PACK.data("routing.yaml")


def guide(message):
    found = select_workflow(message, {"context": {}, "brief": {"layers": ["creator"]}}, PACK)
    return found and found[0]


@pytest.mark.parametrize("group", ["kb.", "library.", "notepad.", "assistant.move"])
def test_every_command_about_documents_has_a_guide(group):
    known = set(ROUTING["DEFAULT_SKILL"]) | set(ROUTING["BOOTSTRAP"])
    assert {key for key in COMMAND_REGISTRY if key.startswith(group)} <= known


@pytest.mark.parametrize("message", [
    "Create a library for my course", "Upload this PDF to my library", "List my libraries",
    "Crea una biblioteca para mi curso", "Sube los apuntes a la biblioteca", "Muestra mis bibliotecas",
    "Crea una biblioteca per al meu curs", "Puja els apunts a la biblioteca", "Mostra les meves biblioteques",
    "Liburutegi bat sortu nahi dut", "Nire ezagutza-basea prest dago?",
])
def test_a_request_about_libraries_loads_the_guide(message):
    assert guide(message) == "manage-knowledge-base"


@pytest.mark.parametrize("message", [
    "Move this assistant to the new knowledge bases", "Migrate my assistants",
    "My assistant uses the old KB Server, what do I do?",
    "Pasa este asistente a las nuevas bases de conocimiento", "Quiero migrar mi asistente",
    "Mou aquest assistent a les noves bases de coneixement", "Vull migrar els meus assistents",
    "Laguntzaile hau ezagutza-base berrietara eraman nahi dut",
])
def test_a_request_to_move_loads_its_own_guide(message):
    assert guide(message) == "move-assistant"


@pytest.mark.parametrize("message", [
    "Move the rubric criteria up", "Compare my assistants and the libraries they use",
    "Konparatu nire laguntzaileak eta haien ezagutza-baseak",
])
def test_other_requests_do_not(message):
    assert guide(message) not in ("move-assistant", "manage-knowledge-base")


def test_no_guide_teaches_what_was_removed():
    for name in PACK.manifest["hashes"]:
        if name.endswith(".md"):
            text = PACK.text(name)
            for gone in ("Ingest Content", "Upload New File", "--tab ingest", "tab files|ingest", "kb ingest", "kb upload", "kb jobs", "kb plugins",
                         "--rag-processor simple_rag", "--rag-processor single_file_rag", "--file-path"):
                assert gone not in text, (name, gone)


def test_the_move_is_offered_compared_and_can_be_undone():
    text = " ".join(PACK.text("skills/move_assistant.md").split())
    for part in ("Never start it because the user asked for something else", "Compare before changing anything",
                 "Prepare and switch are two decisions", "lamb assistant move-back ASSISTANT_ID", "--accept-missing"):
        assert part in text


@pytest.mark.parametrize("written, sent", [("", False), (" --accept-missing", True), (" --accept-missing false", False)])
def test_files_are_left_out_only_when_the_teacher_accepts(written, sent):
    import asyncio
    from unittest.mock import AsyncMock

    from lamb.aac.liteshell import libraries
    from lamb.aac.liteshell.shell import prepare_command

    key, args, options, _ = prepare_command("lamb assistant move-switch 7" + written)
    http = AsyncMock()
    asyncio.run(libraries._move(http, "/creator/assistant/7", "assistant", "move-switch", options))
    assert key == "assistant.move-switch" and args == ["7"]
    http.post.assert_awaited_once_with("/creator/assistant/7/move/switch", json={"accept_missing": sent})


def test_the_card_of_a_move_says_what_happens_without_asking_a_model():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch

    from lamb.aac import approvals

    for step in ("move-prepare", "move-switch", "move-back"):
        for language in ("en", "es", "ca", "eu"):
            action = {"command": f"lamb assistant {step} 2", "action_key": f"assistant.{step}", "subject": {"assistant": "lab"}}
            agent = SimpleNamespace(pending_action=action, approval_owner="owner@test", session_logger=None,
                                    skill_state={"ui_language": language})
            with patch.object(approvals, "small_model_sentence", AsyncMock()) as model:
                asyncio.run(approvals.explain_pending_action(agent))
            model.assert_not_awaited()
            card = approvals.render_details(action, language, False)
            assert approvals.plain(approvals.SENTENCES[f"assistant.{step}"][language]) in card and "lab" in card and " 2" not in card
    plan = {"title": "Move", "tool_estimate": 2, "assistant_calls": 0,
            "steps": [{"id": "a", "title": "Change it", "command": "lamb assistant move-switch 2"}]}
    card = approvals.render_details({"command": "lamb plan prepare", "plan": plan, "subjects": {"2": "lab"}}, "en", False)
    assert "Use the new knowledge bases" in card and "lab" in card and "move" + "-switch" not in card
