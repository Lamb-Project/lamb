"""Accumulate OpenAI text events for saved chats, independent of HTTP chunk boundaries."""
import json


class ErrorEvent(ValueError):
    """Expose the rejection category without retaining the provider payload."""
    def __init__(self, error):
        self.refused = isinstance(error, dict) and error.get("code") == "imageRejected"
        self.timeout = isinstance(error, dict) and error.get("code") == "provider_timeout"
        super().__init__("The assistant returned an error")


class ReplyText:
    def __init__(self):
        self.parts = []
        self.pending = b""
        self.terminal = False
        self.incomplete = False

    def feed(self, chunk):
        self.pending += chunk.encode("utf-8") if isinstance(chunk, str) else bytes(chunk)
        lines = self.pending.split(b"\n")
        self.pending = lines.pop()
        for line in lines:
            if not line.startswith(b"data:"):
                continue
            payload = line[5:].strip()
            if payload == b"[DONE]":
                self.terminal = True
                continue
            data = json.loads(payload)
            if data.get("error"):
                raise ErrorEvent(data["error"])
            choices = data.get("choices")
            if not choices:  # Prompt metadata and token usage do not contain answer text.
                continue
            choice = choices[0]
            finish = choice.get("finish_reason")
            if finish is not None:
                self.terminal = True
                self.incomplete |= finish != "stop"
            content = (choice.get("delta") or {}).get("content")
            if isinstance(content, str) and content:
                self.parts.append(content)
                yield content

    @property
    def complete(self):
        return (self.terminal and not self.incomplete and not self.pending.strip()
                and any(part.strip() for part in self.parts))

    @property
    def text(self):
        return "".join(self.parts)
