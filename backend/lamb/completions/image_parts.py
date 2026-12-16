"""Bounded input for Gemini image editing. Local chat uploads arrive as data URLs."""
import base64
import ipaddress
import socket
from io import BytesIO

import aiohttp
from PIL import Image
from yarl import URL

from lamb.completions.image_input import ImageInputRejected
from lamb.media_policy import MAX_UPLOAD_LIMIT


def _public(address):
    ip = ipaddress.ip_address(address)
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if not ip.is_global or ip.is_multicast:
        raise ValueError("An external image requires a public address")


class _ImageResolver(aiohttp.abc.AbstractResolver):
    """Check the actual addresses used by the connector, including IPv6."""
    def __init__(self):
        self.resolver = aiohttp.resolver.ThreadedResolver()

    async def resolve(self, host, port=0, family=socket.AF_INET):
        resolved = await self.resolver.resolve(host, port, family)
        for record in resolved:
            _public(record["host"])
        return resolved

    async def close(self):
        await self.resolver.close()


async def _public_image(source, limit):
    address = URL(source)
    if (address.scheme not in ("https", "http") or not address.raw_host or address.user is not None
            or address.password is not None or "%" in address.raw_host):
        raise ValueError("Invalid image URL")
    # aiohttp skips its resolver for literal addresses.
    if aiohttp.helpers.is_ip_address(address.raw_host):
        _public(address.raw_host)
    resolver = _ImageResolver()
    try:
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=resolver),
                                         auto_decompress=False, timeout=aiohttp.ClientTimeout(total=30)) as client:
            async with client.get(address, allow_redirects=False) as response:
                if response.status != 200 or (response.content_length or 0) > limit:
                    raise ValueError("Image could not be loaded")
                content = bytearray()
                async for part in response.content.iter_chunked(64 * 1024):
                    if len(content) + len(part) > limit:
                        raise ValueError("Image too large")
                    content.extend(part)
                return bytes(content)
    finally:
        await resolver.close()


def _verify(data):
    with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP", "GIF"]) as image:
        if image.width * image.height > Image.MAX_IMAGE_PIXELS:
            raise ValueError("Image too large")
        mime = Image.MIME[image.format]
        image.verify()
        return mime


async def image_parts(messages):
    """Preserve the provided image parts together. A failed image rejects the entire turn."""
    from google.genai import types
    from starlette.concurrency import run_in_threadpool

    remaining = MAX_UPLOAD_LIMIT
    parts = []
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for item in content:
            if not isinstance(item, dict) or item.get("type") == "text":
                continue
            if item.get("type") == "image":
                raise ImageInputRejected()
            if item.get("type") != "image_url":
                continue
            try:
                raw = item.get("image_url")
                source = raw.get("url") if isinstance(raw, dict) else raw
                if not isinstance(source, str) or not source or remaining <= 0:
                    raise ValueError("Missing or excessive image input")
                if source.startswith("data:"):
                    prefix, _, payload = source.partition(",")
                    if (not prefix.lower().startswith("data:image/") or not prefix.endswith(";base64")
                            or len(payload) > 4 * ((remaining + 2) // 3)):
                        raise ValueError("Invalid inline image")
                    data = base64.b64decode(payload, validate=True)
                else:
                    data = await _public_image(source, remaining)
                remaining -= len(data)
                if remaining < 0:
                    raise ValueError("Image too large")
                mime = await run_in_threadpool(_verify, data)
                parts.append(types.Part.from_bytes(data=data, mime_type=mime))
            except Exception:
                raise ImageInputRejected() from None
    return parts
