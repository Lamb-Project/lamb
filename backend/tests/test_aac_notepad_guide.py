"""A teacher's Notepad and the LEGATUS session notebook serve different purposes."""
import pytest
from lamb.aac.pack_loader import WORKSPACE, allowed_skills, load_pack, packs_root, read_pack
from lamb.aac.skill_loader import load_skill
from lamb.aac.skill_routing import select_workflow


@pytest.fixture
def pack():
    return read_pack(packs_root() / WORKSPACE)


def workflow(text, pack):
    choice = select_workflow(text, {"context": {}, "brief": {"layers": ["creator"]}}, pack)
    return choice[0] if choice else None


@pytest.mark.parametrize("text", [
    "Prepare a Notepad with three exercises for this assistant.",
    "Quiero elegir una página del bloc de notas al azar.",
    "Crea un bloc de notes amb tres exercicis diferents.",
    "Ohar-blokeko orri bat aukeratu nahi dut.",
    "Show me the Notepads for this course.",
])
def test_teaching_material_in_four_languages(pack, text):
    assert workflow(text, pack) == "manage-notepads"


@pytest.mark.parametrize("text", [
    "Read your session notebook.", "How do I use Notepad++ on Windows?",
    "Summarize your working notes.", "Write a note about this student.",
    "Afegeix una nota a la llibreta de la sessió.",
])
def test_keep_other_notes_separate(pack, text):
    assert workflow(text, pack) != "manage-notepads"


def test_beta_guide_checks_capabilities_and_explains_draws(pack):
    assert "manage-notepads" in allowed_skills(pack, ["creator"], integrations=())
    assert "manage-notepads" not in allowed_skills(load_pack(), ["creator"], integrations=())
    prompt = load_skill("manage-notepads", {"language": "English"}, pack.skills_dir)["prompt"]
    for phrase in ("installed command reference", "system prompt only", "notepad add-page", "--revision",
                   "{{PAGE:lab:Light}}", "{{PAGE:lab:{{RANDOM:1-4}}}}", "--notepad lab=ID",
                   "A new conversation draws again", "student names", "session notebook"):
        assert phrase in prompt
