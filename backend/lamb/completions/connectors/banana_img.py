"""Generate and edit images with the owning organization's saved Gemini settings.

Keep the banana_img identifier and the Markdown completion contract for existing assistants.
The shared task router handles title requests before calling a completion connector.
"""
import base64
import json
import logging
import time
from io import BytesIO
from tempfile import NamedTemporaryFile
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from google import genai
from google.genai import types
from PIL import Image
from starlette.concurrency import run_in_threadpool

import config
from lamb import uploaded_files
from lamb.completions.image_models import IMAGE_CONNECTOR, image_model, image_models
from lamb.completions.image_parts import image_parts
from lamb.completions.image_access import allowed
from lamb.completions.org_config_resolver import OrganizationConfigResolver
from lamb.database_manager import LambDatabaseManager

logger = logging.getLogger(__name__)
AAC_DESCRIPTION = "Generates images through the configured image-generation connector."
_FORMATS = {"image/jpeg": ("JPEG", ".jpg"), "image/png": ("PNG", ".png"), "image/webp": ("WEBP", ".webp")}


def get_connector_metadata():
    return {
        "id": IMAGE_CONNECTOR, "name": "Gemini Image", "provider": "Google", "version": "2.2",
        "description": "Generate images from text or edit images using the organization's Gemini image models.",
        "capabilities": {"text_generation": False, "image_generation": True, "vision_input": True},
    }


def get_available_llms(assistant_owner=None):
    settings = OrganizationConfigResolver(assistant_owner).get_provider_config("google")
    return image_models(settings)


def model_supports_image_input(model, assistant_owner=None):
    return model in get_available_llms(assistant_owner)


def get_available_llms_with_metadata(assistant_owner=None):
    return [
        {"id": model, "display_name": model, "description": f"Google Gemini image generation model: {model}",
         "capabilities": {"text_generation": True, "image_generation": True, "vision_input": True},
         "forced_capabilities": {"image_generation": True}}
        for model in get_available_llms(assistant_owner)
    ]


def _extract_prompt_from_messages(messages):
    for message in reversed(messages):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            return " ".join(part["text"] for part in content if isinstance(part, dict)
                            and part.get("type") == "text" and isinstance(part.get("text"), str)).strip()
        break
    return ""


def _generate(api_key, model, contents, body):
    # The synchronous SDK runs in a worker. Explicit API-key mode keeps the
    # organization's choice independent of any process-wide Vertex settings.
    ratio = body.get("aspect_ratio")
    options = types.GenerateContentConfig(response_modalities=["TEXT", "IMAGE"])
    if ratio in ("1:1", "3:4", "4:3", "16:9", "9:16"):
        options.image_config = types.ImageConfig(aspect_ratio=ratio)
    with genai.Client(vertexai=False, api_key=api_key) as client:
        return client.models.generate_content(model=model, contents=contents, config=options)


def _save_image(folder, data, mime):
    if isinstance(data, str):
        data = base64.b64decode(data, validate=True)
    fmt, suffix = _FORMATS.get(mime, _FORMATS["image/jpeg"])
    name = f"gemini_{uuid4().hex}{suffix}"
    pending = NamedTemporaryFile(dir=folder, prefix=".", suffix=".upload", delete=False)
    staged = Path(pending.name)
    try:
        with pending, Image.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as image:
            if image.width * image.height > Image.MAX_IMAGE_PIXELS:
                raise ValueError("Image too large")
            if fmt == "JPEG" and image.mode not in ("RGB", "L"):
                image = image.convert("RGB")
            image.save(pending, format=fmt)
        staged.replace(folder / name)
    finally:
        staged.unlink(missing_ok=True)
    return name


def _result_content(response, user_id, body):
    text, images = [], []
    for candidate in response.candidates or ():
        for part in getattr(candidate.content, "parts", None) or ():
            inline = getattr(part, "inline_data", None)
            if inline and inline.data:
                images.append(inline.data)
            elif getattr(part, "text", None) and not getattr(part, "thought", False):
                text.append(part.text)
    if not images:
        if "".join(text).strip():
            return "".join(text).strip()
        raise ValueError("No image or text")

    owner = uploaded_files.ROOT / str(user_id)
    folder = owner / "img"
    if owner.is_symlink() or folder.is_symlink():
        raise ValueError("Invalid image directory")
    folder.mkdir(parents=True, exist_ok=True)
    mime = body.get("output_mime_type")
    if not isinstance(mime, str) or mime not in _FORMATS:
        mime = "image/jpeg"
    result = []
    for index, data in enumerate(images, start=1):
        name = _save_image(folder, data, mime)
        url = f"{config.LAMB_WEB_HOST.rstrip('/')}/static/public/{user_id}/img/{name}"
        label = "Generated Image" + (f" {index}" if len(images) > 1 else "")
        result.append(f"![{label}]({url})")
    return "\n\n".join(result)


def _usage(response):
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        return {}
    return {key: value for key, value in (
        ("prompt_tokens", usage.prompt_token_count), ("completion_tokens", usage.candidates_token_count),
        ("total_tokens", usage.total_token_count)
    ) if value is not None}


async def _chunks(common, message):
    for delta, reason in ((message, None), ({}, "stop")):
        event = {**common, "object": "chat.completion.chunk",
                 "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}
        yield "data: " + json.dumps(event) + "\n\n"
    yield "data: [DONE]\n\n"


async def llm_connect(messages: list, stream: bool = False, body=None, llm=None, assistant_owner=None):
    """Serve the existing chat API, including its event stream for the native student app."""
    owner = LambDatabaseManager().get_creator_user_by_email(assistant_owner) if assistant_owner else None
    if not owner or not owner.get("id") or not owner.get("enabled", True):
        raise HTTPException(403, "Image generation requires an active assistant owner")
    settings = OrganizationConfigResolver(assistant_owner).get_provider_config("google")
    try:
        model = image_model(settings, llm)
    except ValueError as problem:
        raise HTTPException(503, str(problem)) from None
    if not allowed(owner, settings):
        raise HTTPException(403, "Image generation is unavailable for this Creator")
    prompt = _extract_prompt_from_messages(messages)
    if not prompt:
        raise HTTPException(422, "Describe the image to generate")
    parts = await image_parts(messages)
    contents = [*parts, types.Part.from_text(text=prompt)] if parts else prompt
    body = body or {}
    try:
        response = await run_in_threadpool(_generate, settings["api_key"].strip(), model, contents, body)
        content = await run_in_threadpool(_result_content, response, int(owner["id"]), body)
        usage = _usage(response)
    except Exception as problem:
        # Provider details may contain the prompt, file data or a credential.
        logger.warning("Gemini image generation failed (%s)", type(problem).__name__)
        raise HTTPException(502, "The image model could not finish this request") from None
    common = {"id": "chatcmpl-img_" + uuid4().hex, "created": int(time.time()), "model": model}
    message = {"role": "assistant", "content": content}
    if stream:
        return _chunks(common, message), usage
    return {**common, "object": "chat.completion", "usage": usage,
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}]}
