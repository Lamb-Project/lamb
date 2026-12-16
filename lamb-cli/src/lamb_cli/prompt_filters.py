"""Metadata edits shared by command entry points; server validation is authoritative."""
import copy
import json
import re
import uuid


def parse_bindings(value):
    refs = {}
    if not isinstance(value, str):
        raise ValueError("Provide --notepad ALIAS=ID.")
    for pair in value.split(","):
        match = re.fullmatch(r"([a-zA-Z0-9_-]{1,64})=([a-f0-9]{32})", pair.strip())
        if not match or match[1] in refs:
            raise ValueError("Provide --notepad ALIAS=ID, with a different alias per Notepad.")
        refs[match[1]] = match[2]
    return refs


def apply_prompt_filter_options(metadata, *, definition=None, random_filter=None, notepad=None):
    if definition is not None and notepad is not None:
        raise ValueError("Use either --notepad or --prompt-filters.")
    if definition is not None and random_filter is not None:
        raise ValueError("Use either --prompt-filters or --random-filter/--no-random-filter.")
    if definition is not None:
        try:
            value = json.loads(definition)
        except (ValueError, TypeError) as exc:
            raise ValueError("--prompt-filters requires a JSON object or null.") from exc
        if value is not None and (not isinstance(value, dict) or value.get("version") != 1 or not isinstance(value.get("items"), list)):
            raise ValueError("--prompt-filters requires {\"version\":1,\"items\":[...]} or null.")
        metadata["prompt_filters"] = value
    elif random_filter is not None or notepad is not None:
        value = copy.deepcopy(metadata.get("prompt_filters") or {"version": 1, "items": []})
        if not isinstance(value, dict) or value.get("version") != 1 or not isinstance(value.get("items"), list):
            raise ValueError("Cannot edit this filter version. Use --prompt-filters with a supported definition.")
        matches = [item for item in value["items"] if item.get("type") == "random"]
        if not matches and random_filter:
            matches = [{"id": "random-" + uuid.uuid4().hex, "type": "random", "enabled": True,
                        "target": "system_prompt", "run_on": "conversation_start", "options": {}}]
            spot = next((i for i, row in enumerate(value["items"]) if row.get("type") == "page"), len(value["items"]))
            value["items"][spot:spot] = matches
        if random_filter is not None:
            for item in matches:
                item["enabled"] = random_filter
        metadata["prompt_filters"] = value
    if notepad is not None:
        refs = parse_bindings(notepad)
        pages = [item for item in value["items"] if item.get("type") == "page"]
        if len(pages) > 1:
            raise ValueError("Use one Notepad page filter for all aliases.")
        if not pages:
            page = {"id": "page-" + uuid.uuid4().hex, "type": "page", "enabled": True,
                    "target": "system_prompt", "run_on": "conversation_start", "options": {"notepads": {}}}
            value["items"].append(page)
        else:
            page = pages[0]
            page["enabled"] = True
        bindings = page["options"].setdefault("notepads", {})
        for alias, uid in refs.items():
            if alias in bindings and bindings[alias] != uid:
                raise ValueError("This alias is already in use. Replacing bindings requires --prompt-filters.")
            bindings[alias] = uid
        metadata["prompt_filters"] = value
    return metadata
