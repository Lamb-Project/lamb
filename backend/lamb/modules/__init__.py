"""Trusted, process-local activity modules shared by the LTI router and API."""
import importlib
from pathlib import Path
import re

from .base import ActivityModule, SetupField

_registry: dict[str, ActivityModule] = {}
_FIELD_TYPES = {"checkbox", "select", "radio", "text", "number", "datetime", "textarea"}
# Verified launch facts and selections belong to the router.
_RESERVED = {"token", "organization_id", "assistant_ids", "activity_type", "resource_link_id",
             "configured_by_email", "lms_email", "activity_name", "chat_visibility_enabled"}


def _register(registry, module):
    name = getattr(module, "name", None)
    if not isinstance(module, ActivityModule) or not isinstance(name, str) or not re.fullmatch(
            "[a-z][a-z0-9_-]*", name):
        raise ValueError("An activity module needs a stable path identifier and the ActivityModule contract")
    if name in registry and registry[name] is not module:
        raise ValueError(f"Duplicate activity module name: {name}")
    if not all(isinstance(value, str) and value.strip() for value in
               (getattr(module, "display_name", None), getattr(module, "description", None))):
        raise ValueError(f"Missing activity module label or description: {name}")
    if type(module.requires_assistants) is not bool:
        raise ValueError(f"Invalid requires_assistants flag: {name}")
    fields = set()
    for field in module.get_setup_fields():
        if (not isinstance(field, SetupField) or not field.name.strip() or not field.label.strip()
                or field.name in fields or field.name in _RESERVED or field.field_type not in _FIELD_TYPES):
            raise ValueError(f"Invalid, reserved or duplicate setup field: {name}")
        fields.add(field.name)
        if field.field_type in ("select", "radio"):
            values = [item.get("value") for item in field.options]
            if (not values or not all(values) or len(values) != len(set(values))
                    or not all(item.get("label") for item in field.options)):
                raise ValueError(f"Invalid setup field choices: {name}.{field.name}")
    registry[name] = module


def register_module(module):
    _register(_registry, module)


def get_module(name: str):
    return _registry.get(name) if isinstance(name, str) else None


def get_all_modules() -> list:
    return list(_registry.values())


def discover_modules():
    """Initialize in stable order. Both app startup paths can discover the same instances."""
    candidates = dict(_registry)
    for folder in sorted(Path(__file__).parent.iterdir()):
        if folder.is_dir() and (folder / "__init__.py").is_file():
            package = importlib.import_module(f"lamb.modules.{folder.name}")
            if hasattr(package, "module"):
                _register(candidates, package.module)
    _registry.update(candidates)
