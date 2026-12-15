"""Optional, localized prompt templates supplied by enabled RAG plugins (#217)."""

import re
import sys

from lamb.services.assistant_config_rules import config_errors


def rag_prompt_starters(processors):
    """Return display text only. The module name is the stable, unique source keyword.

    Discovery already imported the enabled modules. Never load a disabled plugin or
    run retrieval to ask for a template. A bad translation cannot break discovery.
    """
    starters = {}
    for key in processors:
        if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", key):
            continue
        module = sys.modules.get(f"lamb.completions.rag.{key}")
        offered = vars(module).get("PROMPT_TEMPLATES") if module else None
        if not isinstance(offered, dict):
            continue

        templates = {}
        # Supply dummy source selections for the same checks as a real assistant.
        metadata = {"rag_processor": key, "file_path": "source", "rubric_id": 1}
        for locale, template in offered.items():
            if not isinstance(locale, str) or not re.fullmatch(r"[a-z]{2,3}(?:-[a-zA-Z]{2})?", locale):
                continue
            if (not isinstance(template, str) or len(template) > 8192
                    or "{user_input}" not in template or config_errors(metadata, template, "1")):
                continue
            templates[locale.lower()] = template
        if templates:
            starters[key] = {"keyword": key, "templates": templates}
    return starters
