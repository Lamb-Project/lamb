"""Project a public Moodle file label for the LEGATUS KB document picker."""
import json


def document_attribution(file: dict) -> dict:
    # Plugin data can contain private import receipts and credentials. Only the
    # course location of an already authorized document belongs in a citation.
    params = file.get("plugin_params")
    if not isinstance(params, dict):
        return {}
    source = params.get("moodle_provenance")
    if isinstance(source, str):
        if len(source) > 32768:
            return {}
        try:
            source = json.loads(source)
        except (ValueError, RecursionError):
            return {}
    if not isinstance(source, dict) or source.get("kind") not in ("course_file", "folder_file", "page", "book"):
        return {}
    course, module = source.get("course_id"), source.get("module_id")
    if not all(type(value) is int and value > 0 for value in (course, module)):
        return {}
    path = source.get("source_path")
    if (not isinstance(path, str) or not path.strip() or len(path) > 1000 or
            not path.isprintable() or "://" in path or "\\" in path or ".." in path.split("/")):
        return {}
    # Use this only as a label. The KB and file IDs remain the resolution keys.
    return {"moodle_source": {"course_id": course, "module_id": module, "source_path": path}}
