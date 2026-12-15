"""Public chat request contract. Parse transport fields separately from provider input."""
import base64
import json

from starlette.datastructures import UploadFile

from lamb.media_policy import MAX_UPLOAD_LIMIT


def _object(properties, required=()):
    schema = {"type": "object", "additionalProperties": False, "properties": properties}
    if required:
        schema["required"] = list(required)
    return schema


_TEXT = {"type": "string"}
_BOOL = {"type": "boolean"}
_IMAGE = _object({"url": {"type": "string", "minLength": 1},
                  "detail": {"enum": ["low", "high", "auto"]}}, ["url"])
_PARTS = {
    "text": _object({"type": {"const": "text"}, "text": _TEXT}, ["type", "text"]),
    "image_url": _object({"type": {"const": "image_url"}, "image_url": _IMAGE}, ["type", "image_url"]),
}
_ROLES = ["user", "assistant", "system"]
_MESSAGE = _object({
    "role": {"enum": _ROLES},
    "content": {"oneOf": [_TEXT, {"type": "array", "minItems": 1,
                                    "items": {"oneOf": list(_PARTS.values())}}]},
}, ["role", "content"])
_CONTEXT = _object({
    "version": {"const": 1}, "assistant_id": {"type": "integer"},
    "organization_id": {"type": "integer"}, "system_prompt": {"type": "string", "maxLength": 100000},
}, ["version", "assistant_id", "organization_id", "system_prompt"])
_OPTIONS = _object({"include_usage": _BOOL})
_PARAMS = _object({"prompt": {"oneOf": [_TEXT, {"type": "array", "items": _TEXT, "minItems": 1}]}}, ["prompt"])
_BODY = _object({
    "model": {"type": "string", "minLength": 1, "example": "lamb_assistant.7"},
    "messages": {"type": "array", "items": _MESSAGE, "minItems": 1},
    "prompt": _TEXT, "params": _PARAMS,
    "stream": _BOOL, "stream_options": _OPTIONS,
    "conversation_id": {"type": "string", "minLength": 1, "maxLength": 128},
    "prompt_context": _CONTEXT, "return_prompt_context": _BOOL,
}, ["model"])
_BODY["oneOf"] = [{"required": [name]} for name in ("messages", "prompt", "params")]

_FILES = ("file", "files", "image", "images")
_BINARY = {"type": "string", "format": "binary"}
_FORM = _object({
    "data": {"type": "string", "description": "Complete chat request as JSON"},
    "model": _TEXT, "messages": {"type": "string", "description": "JSON message array or complete chat request"},
    "stream": {"type": "string", "enum": ["true", "false"]},
    **{key: {"type": "array", "items": _BINARY} for key in _FILES},
})
OPENAPI = {
    "requestBody": {"required": True, "content": {
        "application/json": {"schema": _BODY},
        "multipart/form-data": {"schema": _FORM},
    }},
    "responses": {"400": {"description": "Invalid or unsupported request. error.param names the field."}},
}


class InvalidRequest(ValueError):
    """Expose field paths and static descriptions only, never raw values or validation input."""

    def __init__(self, path, reason):
        self.param = path.encode("utf-8", "replace").decode()[:200]
        super().__init__(f"{self.param}: {reason}")

    def envelope(self):
        return {"error": {"message": str(self), "type": "invalid_request_error", "param": self.param}}


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidRequest(key, "Duplicate field.")
        result[key] = value
    return result


def _json(raw, field):
    try:
        return json.loads(raw, object_pairs_hook=_unique)
    except InvalidRequest:
        raise
    except (ValueError, RecursionError):
        raise InvalidRequest(field, "Expected valid JSON.") from None


def _fields(value, schema, path=""):
    if not isinstance(value, dict):
        raise InvalidRequest(path or "body", "Expected an object.")
    prefix = path + "." if path else ""
    for key in value:
        if key not in schema["properties"]:
            raise InvalidRequest(prefix + key, "Unsupported field.")
    for key in schema.get("required", ()):
        if key not in value:
            raise InvalidRequest(prefix + key, "Required field.")


def _message(message, index):
    path = f"messages[{index}]"
    _fields(message, _MESSAGE, path)
    role = message["role"]
    if role not in _ROLES or (index and role == "system"):
        raise InvalidRequest(path + ".role", "Use user, assistant or one leading system message.")
    content = message["content"]
    if isinstance(content, str):
        return
    if role == "system" or not isinstance(content, list) or not content:
        raise InvalidRequest(path + ".content", "Expected text or a nonempty array of content parts. System messages require text.")
    for i, part in enumerate(content):
        item = f"{path}.content[{i}]"
        if not isinstance(part, dict):
            raise InvalidRequest(item, "Expected a content object.")
        kind = part.get("type")
        if not isinstance(kind, str) or kind not in _PARTS:
            raise InvalidRequest(item + ".type", "Use text or image_url.")
        _fields(part, _PARTS[kind], item)
        if kind == "text":
            if not isinstance(part["text"], str):
                raise InvalidRequest(item + ".text", "Expected text.")
        else:
            image = part["image_url"]
            _fields(image, _IMAGE, item + ".image_url")
            if not isinstance(image["url"], str) or not image["url"].strip():
                raise InvalidRequest(item + ".image_url.url", "Expected a nonempty URL.")
            if image.get("detail", "auto") not in _IMAGE["properties"]["detail"]["enum"]:
                raise InvalidRequest(item + ".image_url.detail", "Use low, high or auto.")


def _validate(body):
    _fields(body, _BODY)
    if not isinstance(body["model"], str) or not body["model"].strip():
        raise InvalidRequest("model", "Expected an assistant ID or name.")
    for key in ("stream", "return_prompt_context"):
        if key in body and type(body[key]) is not bool:
            raise InvalidRequest(key, "Expected a boolean.")
    if "stream_options" in body:
        options = body["stream_options"]
        _fields(options, _OPTIONS, "stream_options")
        if not body.get("stream"):
            raise InvalidRequest("stream_options", "Requires stream=true.")
        if type(options.get("include_usage", False)) is not bool:
            raise InvalidRequest("stream_options.include_usage", "Expected a boolean.")
    if "conversation_id" in body:
        cid = body["conversation_id"]
        if not isinstance(cid, str) or not 1 <= len(cid) <= 128:
            raise InvalidRequest("conversation_id", "Expected an ID of 1 to 128 characters.")
        if "prompt_context" in body or body.get("return_prompt_context"):
            raise InvalidRequest("conversation_id", "Use saved history or prompt context separately.")
    if "prompt_context" in body:
        _fields(body["prompt_context"], _CONTEXT, "prompt_context")
    if "params" in body:
        _fields(body["params"], _PARAMS, "params")
    sources = [name for name in ("messages", "prompt", "params") if name in body]
    if len(sources) != 1:
        raise InvalidRequest(sources[1] if sources else "messages", "Supply exactly one of messages, prompt or params.prompt.")
    if "messages" not in body:
        nested = "params" in body
        prompt = body["params"]["prompt"] if nested else body["prompt"]
        if nested and isinstance(prompt, list) and prompt and all(isinstance(item, str) for item in prompt):
            prompt = " ".join(prompt)
        if not isinstance(prompt, str):
            raise InvalidRequest("params.prompt" if nested else "prompt", "Expected a text prompt.")
        body["messages"] = [{"role": "user", "content": prompt}]
    messages = body["messages"]
    if not isinstance(messages, list) or not messages:
        raise InvalidRequest("messages", "Expected a nonempty array of messages.")
    for index, message in enumerate(messages):
        _message(message, index)
    if len(messages) == 1 and messages[0]["role"] == "system":
        raise InvalidRequest("messages", "Include a message after the system prompt.")
    return body


async def _multipart(form):
    fields, uploads = {}, []
    for key, value in form.multi_items():
        if key in _FILES and isinstance(value, UploadFile):
            uploads.append((key, value))
        elif key not in ("data", "messages", "model", "stream"):
            raise InvalidRequest(key, "Unsupported multipart field.")
        elif key in fields:
            raise InvalidRequest(key, "Duplicate field.")
        elif key in ("messages", "data"):
            raw = await value.read(MAX_UPLOAD_LIMIT + 1) if isinstance(value, UploadFile) else value
            if len(raw) > MAX_UPLOAD_LIMIT:
                raise InvalidRequest(key, "JSON field is too large.")
            fields[key] = _json(raw, key)
        elif not isinstance(value, str):
            raise InvalidRequest(key, "Expected a text field.")
        else:
            fields[key] = value

    # Legacy clients also send the whole request under the messages field.
    envelope = "data" if "data" in fields else "messages" if isinstance(fields.get("messages"), dict) else None
    if envelope:
        for key in fields:
            if key != envelope:
                raise InvalidRequest(key, "Do not mix individual fields with a complete request.")
        body = _validate(fields[envelope])
    else:
        if "stream" in fields:
            fields["stream"] = _json(fields["stream"], "stream")
        body = _validate(fields)

    last = body["messages"][-1]
    remaining = MAX_UPLOAD_LIMIT
    for name, file in uploads:
        if last["role"] != "user":
            raise InvalidRequest(name, "Images require a final user message.")
        mime = file.content_type
        if mime not in ("image/png", "image/jpeg", "image/gif", "image/webp"):
            raise InvalidRequest(name, "Expected PNG, JPEG, GIF or WebP.")
        raw = await file.read(remaining + 1)
        if not raw or len(raw) > remaining:
            raise InvalidRequest(name, "Empty image or combined image upload limit exceeded.")
        remaining -= len(raw)
        if isinstance(last["content"], str):
            last["content"] = [{"type": "text", "text": last["content"]}]
        url = f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")
        last["content"].append({"type": "image_url", "image_url": {"url": url}})
    return body


async def read_request(request, *, multipart):
    if multipart:
        async with request.form() as form:
            return await _multipart(form)
    return _validate(_json(await request.body(), "body"))
