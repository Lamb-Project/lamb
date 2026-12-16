"""Inputs common to the activity setup form and its module-specific fields."""
import re

from fastapi import HTTPException


def positive_id(value, label):
    if (type(value) not in (int, str) or not re.fullmatch(r"[0-9]{1,19}", str(value))
            or not 1 <= int(value) < 2**63):
        raise HTTPException(400, f"Invalid {label}")
    return int(value)


def selected_assistants(payload):
    rows = payload.get("assistant_ids", [])
    if not isinstance(rows, list):
        raise HTTPException(400, "Assistant selection must be a list")
    return list(dict.fromkeys(positive_id(row, "assistant selection") for row in rows))


def module_options(module, payload):
    """Project a setup request onto the selected module's declared fields.

    Earlier setup screens can post old fields from a different activity kind.
    Never pass those through to the module. The router owns verified identities.
    """
    extras = {}
    for field in module.get_setup_fields():
        key = field.name
        if (module.name == "file_evaluation" and key == "max_group_size"
                and payload.get("submission_type") != "group"):
            continue
        if key not in payload or payload[key] is None:
            # Keep the existing file evaluation defaults for earlier clients.
            # Its title and deadline have their own checks in the activity router.
            if field.required and module.name != "file_evaluation":
                raise HTTPException(400, f"Missing value for {key}")
            continue
        value = payload[key]
        kind = field.field_type
        if kind == "checkbox":
            valid = type(value) is bool
        elif kind == "number":
            # The HTML and old clients can send decimal integer strings. Keep
            # those values intact for modules that distinguish blank from zero.
            valid = value == "" or (type(value) in (str, int) and
                    re.fullmatch(r"-?[0-9]{1,19}", str(value)) and -(2**63) <= int(value) < 2**63)
        elif kind in ("select", "radio"):
            valid = isinstance(value, str) and value in [item["value"] for item in field.options]
        else:
            valid = isinstance(value, str)
        if not valid or (field.required and isinstance(value, str) and not value.strip()):
            raise HTTPException(400, f"Invalid value for {key}")
        extras[key] = value
    if module.name == "file_evaluation" and payload.get("evaluator_id") not in (None, ""):
        # Legacy editor. The router also verifies current rubric access.
        positive_id(payload["evaluator_id"], "evaluator")
        extras["evaluator_id"] = payload["evaluator_id"]
    return extras
