"""Compare every CLI parameter with the reviewed LEGATUS inventory.

Keep existing command names, defaults, type bounds and flags under both Typer APIs.
"""
import json
from pathlib import Path
import re
from types import SimpleNamespace

from typer.main import get_command

from lamb_cli.main import app


def parameter_type(param):
    """Use the inventory's existing spellings for both forms of Typer metadata."""
    if hasattr(param, "type"):
        return re.sub(r" at 0x[0-9a-f]+", "", str(param.type))

    # Descriptor-based Typer exposes the annotation and bounds separately.
    name = param.bare_type()
    if name.startswith("list[") and (param.multiple or param.nargs == -1):
        name = name[5:-1]
    if name in ("float", "int") and (param.min is not None or param.max is not None):
        if param.max is None:
            bound = f"x>={param.min}"
        elif param.min is None:
            bound = f"x<={param.max}"
        else:
            bound = f"{param.min}<=x<={param.max}"
        return f"<{name.title()}Range {bound}>"
    types = {
        "str": "STRING", "int": "INT", "bool": "BOOL", "float": "FLOAT",
        "Path": "<typer.models.TyperPath object>",
    }
    assert name in types, f"Review the new CLI parameter type {name}"
    return types[name]


def describe(param):
    return {
        "name": param.name,
        "kind": type(param).__name__,
        "opts": param.opts,
        "secondary_opts": getattr(param, "secondary_opts", []),
        "required": param.required,
        "default": str(param.default),
        "type": parameter_type(param),
        "nargs": param.nargs,
        "is_flag": getattr(param, "is_flag", False),
    }


def test_complete_cli_surface_matches_reviewed_parity_inventory():
    repo = Path(__file__).resolve().parents[3]
    manifest = json.loads((repo / "backend/tests/fixtures/cli_liteshell_parity.json").read_text())
    rows = {}

    def walk(command, path=()):
        if hasattr(command, "commands"):
            for name, child in command.commands.items():
                walk(child, path + (name,))
        else:
            rows[".".join(path)] = {"params": [describe(p) for p in command.params]}

    walk(get_command(app))
    assert rows == manifest["cli"], "Review the changed commands and their LEGATUS support"
    assert set(rows) == set(manifest["dispositions"])


def test_descriptor_bounds_and_old_click_types_remain_distinguishable():
    param = SimpleNamespace(bare_type=lambda: "int", min=1, max=50)
    assert parameter_type(param) == "<IntRange 1<=x<=50>"
    param.max = 51
    assert parameter_type(param) == "<IntRange 1<=x<=51>"
    param.max = None
    assert parameter_type(param) == "<IntRange x>=1>"
    assert parameter_type(SimpleNamespace(type="INT")) == "INT"
    param.bare_type = lambda: "list[str]"
    param.multiple = True
    param.min = None
    assert parameter_type(param) == "STRING"
