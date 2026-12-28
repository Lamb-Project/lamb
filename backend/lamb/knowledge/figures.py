"""Pictures in the fixed document and the passages that a search found, for a model that can see them (#652).

An organization administrator allows it and a teacher turns it on for one assistant. Without
both, or if a picture cannot be read, the model answers with the passages and the descriptions.
Conversations do not store these pictures.
"""
from base64 import b64encode

from lamb import conversations, figure_links
from lamb.completions.passage_sources import one_line
from lamb.knowledge import access, embeddings
from lamb.library.database.connection import get_session_direct
from lamb.library.figure_descriptions import KINDS, MAX_PICTURE
from lamb.library.services import content_service
from lamb.logging_config import get_logger

logger = get_logger(__name__, component="RAG")

SETTING = "retrieved_images"  # The same name for the organization and for the assistant.
MAX_FIGURES = 6
MAX_TOTAL = 20 * 1024 * 1024
INTRODUCTION = "These figures come from the course documents. The user did not send them."
# A model that receives a picture otherwise writes a link of its own, which shows nothing.
IN_WORDS = " You cannot show them. Use words."
BY_LINK = " Only the line that a document gives for a figure can show it."


def allowed(organization: dict | None) -> bool:
    return (embeddings.setup_of(organization or {}).get("library") or {}).get(SETTING) is True


def wanted(db, organization_id, settings: dict, connector: str) -> bool:
    """Checked for every answer, because the administrator or the teacher may change it at any time."""
    # The Ollama connector sends text only.
    return (connector == "openai" and conversations.vision_enabled(settings)
            and settings["capabilities"].get(SETTING) is True and allowed(db.get_organization_by_id(organization_id)))


def in_text(text, where, source, kb=None):
    """Only Library image references can identify a file. A fixed document has no Knowledge Base."""
    for description, _, name in content_service.FIGURE.findall(text):
        yield {"kb": kb, "code": figure_links.code(where[2], name), "where": where,
               "name": name, "source": source, "description": one_line(description)}


def unique(pictures) -> list[dict]:
    """Once per file, preferring a reference with a description."""
    found = {}
    for picture in pictures:
        key = (picture["where"][-1], picture["name"])
        if key not in found or not found[key]["description"]:
            found[key] = picture
    return sorted(found.values(), key=lambda figure: not figure["description"])


def of(hits, name_of) -> list[dict]:
    return unique(figure for hit in hits for figure in in_text(
        hit.text, (hit.organization_id, hit.library_id, hit.item_id), name_of(hit), hit.kb_id))


def _read(figure: dict) -> tuple[str, bytes] | None:
    where = figure["where"]
    # The passage may be older than the decision to leave the figure out.
    if content_service.read_corrections(content_service.get_item_base_path(*where)).get(figure["name"]) == "":
        return None
    path = content_service.get_image_path(*where, figure["name"])
    kind = path and KINDS.get(path.suffix.lower().lstrip("."))
    if not kind or path.stat().st_size > MAX_PICTURE:
        return None
    return kind, path.read_bytes()


def open_cited(figure: dict, assistant_id: int) -> tuple[str, bytes] | None:
    """The saved answer identifies the file. Check current access through the same source."""
    organization, library, item = figure["where"]
    with get_session_direct() as db:
        # The files of a deleted document can take a while to go.
        document = content_service.get_content_item(db, item)
        if not document or (document.organization_id, document.library_id) != (organization, library):
            return None
    if figure["kb"] is None:
        from lamb.database_manager import LambDatabaseManager

        manager = LambDatabaseManager()
        assistant = manager.get_assistant_by_id(assistant_id)
        owner = assistant and manager.get_creator_user_by_email(assistant.owner)
        if not owner or not manager.user_can_access_library(library, owner["id"])[0]:
            return None
    elif library not in access.readable(figure["kb"], [library]):
        return None
    try:
        return _read(figure)
    except (OSError, ValueError):
        return None


def attach(messages: list[dict], figures: list[dict], preview: bool = False, links: bool = False) -> list[dict]:
    """Add the pictures to the last question. A preview names them and leaves their data out.

    ``links`` is for a reader that can open the figures (lamb.figure_links)."""
    parts, total = [], 0
    introduction = INTRODUCTION + (BY_LINK if links else IN_WORDS)
    for figure in figures:
        if len(parts) == MAX_FIGURES:
            break
        try:
            picture = _read(figure)
        except (OSError, ValueError) as error:
            logger.warning("Could not read a figure of a passage (%s)", type(error).__name__)
            continue
        if picture is None or total + len(picture[1]) > MAX_TOTAL:
            continue
        total += len(picture[1])
        label = f"[Source: {figure['source']}] " + (f"[Figure: {figure['description']}]" if figure["description"] else "[Figure]")
        parts.append((label, picture))
    last = next((index for index in range(len(messages) - 1, -1, -1) if messages[index].get("role") == "user"), None)
    if not parts or last is None:
        return messages
    content = messages[last].get("content")
    content = list(content) if isinstance(content, list) else [{"type": "text", "text": content or ""}]
    if preview:
        names = "\n".join(f"{label} (picture)" for label, _ in parts)
        if isinstance(messages[last].get("content"), list):
            content.append({"type": "text", "text": f"{introduction}\n{names}"})
        else:
            content = f"{content[0]['text']}\n\n{introduction}\n{names}"
    else:
        # The mark lets a connector take them out again. It does not reach the provider.
        content.append({"type": "text", "text": introduction, "figure": True})
        for label, (kind, data) in parts:
            content += [{"type": "text", "text": label, "figure": True},
                        {"type": "image_url", "image_url": {"url": f"data:{kind};base64,{b64encode(data).decode()}"},
                         "figure": True}]
    return [*messages[:last], {**messages[last], "content": content}, *messages[last + 1:]]


def without(messages: list[dict]) -> list[dict]:
    """The same messages for a model that refused the figures. What the user sent stays."""
    result = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, list) and any(part.get("figure") for part in content):
            content = [part for part in content if not part.get("figure")]
            if len(content) == 1 and content[0].get("type") == "text":
                content = content[0]["text"]
            message = {**message, "content": content}
        result.append(message)
    return result
