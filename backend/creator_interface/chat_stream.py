"""Close and persist a Creator stream even if a browser leaves during an ASGI send."""
import logging

import anyio
from fastapi.responses import StreamingResponse

from lamb import figure_links
from lamb.completions.stream_text import ErrorEvent, ReplyText


logger = logging.getLogger(__name__)


class SavedStream(StreamingResponse):
    async def stream_response(self, send):
        try:
            await super().stream_response(send)
        finally:
            # Starlette can stop between a generator yield and the next read.
            with anyio.CancelScope(shield=True):
                await self.body_iterator.aclose()


async def saved_stream(response, chats, chat_id, reply_to):
    """Keep the original event stream. Only real answer text belongs in history."""
    async def capture():
        reply = ReplyText()
        outcome, detail = "interrupted", None
        try:
            yield None  # Primed below, so closing before the first byte still settles the call.
            async for chunk in response.body_iterator:
                if detail is None:
                    try:
                        for _ in reply.feed(chunk):
                            pass
                    except ErrorEvent as event:
                        outcome = "refused" if event.refused else "failed"
                        detail = "imageRejected" if event.refused else "provider_error"
                    except (ValueError, TypeError, KeyError, AttributeError):
                        outcome, detail = "failed", "invalid_stream"
                # Capture before yielding. The client may disconnect while sending this chunk.
                yield chunk
            if detail is None and reply.complete:
                outcome = "completed"
        except Exception as problem:
            outcome, detail = "failed", type(problem).__name__
            raise
        finally:
            with anyio.CancelScope(shield=True):
                if reply.text.strip():
                    shown = figure_links.cited(reply.text, getattr(response, "figures", None) or [])
                    try:
                        saved = chats.add_assistant_response(chat_id, reply.text, reply_to=reply_to,
                                                             interrupted=outcome != "completed",
                                                             **({"figures": shown} if shown else {}))
                    except Exception:
                        saved = None
                    if not saved:
                        logger.error("Could not save a streamed Creator reply")
                        outcome, detail = "failed", "save_failed"
                try:
                    finish = getattr(response, "finish_stream", None)
                    if finish:
                        finish(outcome, detail)
                finally:
                    if hasattr(response.body_iterator, "aclose"):
                        await response.body_iterator.aclose()

    body = capture()
    await anext(body)
    return SavedStream(body, media_type="text/event-stream", headers={"X-Chat-Id": chat_id},
                       background=response.background)
