"""Role-aware guidance for authoring on the development line only."""
from lamb.aac.pack_loader import WORKSPACE, packs_root, read_pack
from lamb.aac.skill_loader import load_skill


def test_new_recipes_follow_the_organization_and_preserve_explicit_choices():
    workspace = read_pack(packs_root() / WORKSPACE)

    def skill(name):
        return load_skill(name, {"language": "English", "assistant_id": "42"}, workspace.skills_dir)["prompt"]

    create = skill("create-assistant")
    recipes = [line for line in create.splitlines() if line.startswith("lamb assistant create ")]
    assert len(recipes) >= 5
    assert all("--llm" not in recipe and "--connector" not in recipe for recipe in recipes)
    for name in ("create-assistant", "improve-assistant"):
        text = skill(name)
        for option in ("--model-role default", "--model-role fast", "--connector PROVIDER --llm MODEL"):
            assert option in text
    assert "installed command reference" in create
    assert "uses_default" in skill("explain-assistant")
    assert "unrelated edits" in skill("improve-assistant")
