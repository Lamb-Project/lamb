"""End-to-end tests for each import plugin.

Each test:
1. Creates a library
2. Uploads/imports content using the specific plugin
3. Polls until status is "ready" (or "failed")
4. Verifies markdown content is available
5. Verifies metadata.json has correct structure and permalinks
6. Verifies source_ref.json is correct
7. Verifies original file is served (for file-based plugins)

Plugins that require external services (url_import → Firecrawl) test the
error path instead, since the external service is not available in CI.
"""

import io
import os

import pytest
from httpx import AsyncClient
from polling import wait_for_ready

from lamb.library.plugins.subtitles import cues

# -----------------------------------------------------------------------
# Plugin 1: simple_import — plain text/markdown/html
# -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_simple_import_markdown(client: AsyncClient, library: dict):
    """simple_import should import a .md file and serve it back as markdown."""
    lib_id = library["id"]
    content = (
        "# Biology Notes\n\n"
        "## Cell Structure\n\n"
        "The cell is the basic unit of life.\n\n"
        "- Nucleus\n"
        "- Mitochondria\n"
        "- Cell membrane\n"
    )

    resp = await client.post(
        f"/libraries/{lib_id}/import/file",
        files={"file": ("biology.md", io.BytesIO(content.encode()), "text/markdown")},
        data={"plugin_name": "simple_import", "title": "Biology Notes"},
    )
    assert resp.status_code == 202
    item_id = resp.json()["item_id"]

    status = await wait_for_ready(client, lib_id, item_id)
    assert status == "ready", f"Expected ready, got {status}"

    # Verify markdown content.
    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/content",
    )
    assert resp.status_code == 200
    assert "# Biology Notes" in resp.text
    assert "Cell membrane" in resp.text

    # Verify metadata.json.
    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/metadata",
    )
    assert resp.status_code == 200
    meta = resp.json()
    assert meta["item_id"] == item_id
    assert meta["permalinks"]["full_markdown"].endswith("/content/full.md")
    assert meta["permalinks"]["original"] is not None

    # Verify source_ref.json.
    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/source_ref",
    )
    assert resp.status_code == 200
    src = resp.json()
    assert src["type"] == "file"
    assert src["original_filename"] == "biology.md"

    # Verify original file.
    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/original/biology.md",
    )
    assert resp.status_code == 200
    assert "Biology Notes" in resp.text


@pytest.mark.asyncio
async def test_simple_import_html(client: AsyncClient, library: dict):
    """simple_import should import a .html file."""
    lib_id = library["id"]
    content = (
        "<html><body>"
        "<h1>HTML Test</h1>"
        "<p>Paragraph with <strong>bold</strong> text.</p>"
        "</body></html>"
    )

    resp = await client.post(
        f"/libraries/{lib_id}/import/file",
        files={"file": ("test.html", io.BytesIO(content.encode()), "text/html")},
        data={"plugin_name": "simple_import", "title": "HTML Test"},
    )
    assert resp.status_code == 202
    item_id = resp.json()["item_id"]

    status = await wait_for_ready(client, lib_id, item_id)
    assert status == "ready"

    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/content",
    )
    assert resp.status_code == 200
    assert "HTML Test" in resp.text


@pytest.mark.asyncio
async def test_simple_import_txt(client: AsyncClient, library: dict):
    """simple_import should import a .txt file."""
    lib_id = library["id"]
    content = "This is a plain text file.\nLine two.\nLine three."

    resp = await client.post(
        f"/libraries/{lib_id}/import/file",
        files={"file": ("notes.txt", io.BytesIO(content.encode()), "text/plain")},
        data={"plugin_name": "simple_import", "title": "Plain Text"},
    )
    assert resp.status_code == 202
    item_id = resp.json()["item_id"]

    status = await wait_for_ready(client, lib_id, item_id)
    assert status == "ready"

    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/content",
    )
    assert resp.status_code == 200
    assert "plain text file" in resp.text


# -----------------------------------------------------------------------
# Plugin 2: markitdown_import — MarkItDown conversion
# -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_markitdown_import(client: AsyncClient, library: dict):
    """markitdown_import should convert a markdown file via MarkItDown."""
    lib_id = library["id"]
    content = (
        "# MarkItDown Test\n\n"
        "| Column A | Column B |\n"
        "|----------|----------|\n"
        "| Cell 1   | Cell 2   |\n"
        "| Cell 3   | Cell 4   |\n"
    )

    resp = await client.post(
        f"/libraries/{lib_id}/import/file",
        files={"file": ("table.md", io.BytesIO(content.encode()), "text/markdown")},
        data={"plugin_name": "markitdown_import", "title": "MarkItDown Table Test"},
    )
    assert resp.status_code == 202
    item_id = resp.json()["item_id"]

    status = await wait_for_ready(client, lib_id, item_id)
    assert status == "ready"

    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/content",
    )
    assert resp.status_code == 200
    text = resp.text
    assert "MarkItDown Test" in text or "Column A" in text

    # Verify item detail.
    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}",
    )
    assert resp.status_code == 200
    detail = resp.json()
    assert detail["import_plugin"] == "markitdown_import"
    assert detail["status"] == "ready"
    assert detail["metadata"]["permalinks"]["full_markdown"] is not None


# -----------------------------------------------------------------------
# Plugin 3: markitdown_plus_import — enhanced with image/page awareness
# -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_markitdown_plus_import(client: AsyncClient, library: dict):
    """The plugin of most imported documents. An option that LAMB no longer has is ignored."""
    lib_id = library["id"]
    content = (
        "<html><body>"
        "<h1>Enhanced Import</h1>"
        "<h2>Section 1</h2>"
        "<p>First section content.</p>"
        "<h2>Section 2</h2>"
        "<p>Second section content with a <em>formula</em>.</p>"
        "</body></html>"
    )

    resp = await client.post(
        f"/libraries/{lib_id}/import/file",
        files={"file": ("enhanced.html", io.BytesIO(content.encode()), "text/html")},
        data={
            "plugin_name": "markitdown_plus_import",
            "title": "Enhanced Import Test",
            "plugin_params": '{"image_descriptions": "llm"}',
        },
    )
    assert resp.status_code == 202
    item_id = resp.json()["item_id"]

    status = await wait_for_ready(client, lib_id, item_id)
    assert status == "ready"

    # Verify markdown.
    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/content",
    )
    assert resp.status_code == 200
    assert "Enhanced Import" in resp.text or "Section 1" in resp.text

    # Verify metadata.
    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/metadata",
    )
    assert resp.status_code == 200
    meta = resp.json()
    assert meta["import_plugin"] == "markitdown_plus_import"
    assert "permalinks" in meta

    # Verify pages and images endpoints exist (may be empty for HTML).
    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/content/pages",
    )
    assert resp.status_code == 200
    assert "count" in resp.json()

    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/content/images",
    )
    assert resp.status_code == 200
    assert "count" in resp.json()


# -----------------------------------------------------------------------
# Plugin 4: url_import — Firecrawl (tests error path without service)
# -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_url_import_no_firecrawl(client: AsyncClient, library: dict):
    """url_import should fail gracefully when Firecrawl is unavailable."""
    lib_id = library["id"]

    resp = await client.post(
        f"/libraries/{lib_id}/import/url",
        json={
            "url": "https://example.com",
            "title": "Example.com",
            "plugin_name": "url_import",
            "api_keys": {"firecrawl_key": "dummy", "firecrawl_url": "http://localhost:3002"},
        },
    )
    assert resp.status_code == 202
    item_id = resp.json()["item_id"]

    status = await wait_for_ready(client, lib_id, item_id)
    assert status == "failed", "Expected failure without Firecrawl service"

    # Verify error is recorded.
    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/status",
    )
    assert resp.status_code == 200
    assert resp.json()["error_message"] is not None


@pytest.mark.asyncio
async def test_url_import_source_type_validation(client: AsyncClient, library: dict):
    """Attempting to use a file plugin for URL import should fail."""
    lib_id = library["id"]

    resp = await client.post(
        f"/libraries/{lib_id}/import/url",
        json={
            "url": "https://example.com",
            "title": "Bad Plugin",
            "plugin_name": "simple_import",
        },
    )
    assert resp.status_code == 400


# -----------------------------------------------------------------------
# Plugin 5: youtube_transcript_import
# -----------------------------------------------------------------------


@pytest.mark.slow
@pytest.mark.skipif(not os.getenv("LAMB_LIVE_TESTS"), reason="Downloads a real video transcript")
@pytest.mark.asyncio
async def test_youtube_import(client: AsyncClient, library: dict):
    """youtube_transcript_import should download and convert a transcript.

    Uses a well-known video with reliable subtitles.
    """
    lib_id = library["id"]

    resp = await client.post(
        f"/libraries/{lib_id}/import/youtube",
        json={
            "video_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "language": "en",
            "title": "Never Gonna Give You Up",
            "plugin_name": "youtube_transcript_import",
        },
    )
    assert resp.status_code == 202
    item_id = resp.json()["item_id"]

    status = await wait_for_ready(client, lib_id, item_id)

    if status == "failed":
        # YouTube may rate-limit in CI — check that error was recorded properly.
        resp = await client.get(
            f"/libraries/{lib_id}/items/{item_id}/status",
        )
        error = resp.json().get("error_message", "")
        pytest.skip(f"YouTube import failed (likely rate-limited): {error[:100]}")

    assert status == "ready"

    # Verify markdown content exists.
    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/content",
    )
    assert resp.status_code == 200
    text = resp.text

    assert "Transcript" in text or "**[" in text  # Timestamped entries

    # Verify source_ref.
    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/source_ref",
    )
    assert resp.status_code == 200
    src = resp.json()
    assert src["type"] == "youtube"
    assert src["video_id"] == "dQw4w9WgXcQ"

    # Verify metadata.
    resp = await client.get(
        f"/libraries/{lib_id}/items/{item_id}/metadata",
    )
    assert resp.status_code == 200
    meta = resp.json()
    assert meta["import_plugin"] == "youtube_transcript_import"


@pytest.mark.asyncio
async def test_youtube_source_type_validation(client: AsyncClient, library: dict):
    """Attempting to use a file plugin for YouTube import should fail."""
    lib_id = library["id"]

    resp = await client.post(
        f"/libraries/{lib_id}/import/youtube",
        json={
            "video_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "language": "en",
            "title": "Bad Plugin",
            "plugin_name": "simple_import",
        },
    )
    assert resp.status_code == 400


SRT = """1
00:00:01,000 --> 00:00:03,500
<i>Canal d'Urgell</i> (1862) reaches Lleida.

2
00:00:03,500 --> 00:00:05,000
[Music]

3
01:02:03,000 --> 01:02:05,000
It waters
70,000 hectares &amp; more, if a < b.
"""
VTT = """WEBVTT

NOTE Private remark

STYLE
::cue { color: red }

intro
00:01.000 --> 00:03.500 align:start
<v Ana>Canal d'Urgell</v> <00:00:02.000><c>(1862)</c> reaches Lleida.

01:02:03.000 --> 01:02:05.000
It waters 70,000 hectares &amp; more, if a < b.
"""
SPOKEN = ("**[00:01]** Canal d'Urgell (1862) reaches Lleida.\n\n"
          "**[01:02:03]** It waters 70,000 hectares & more, if a < b.\n")


@pytest.mark.parametrize("words, kept", [
    ("[Music]", False), ("(soft music playing)", False), ("♪ [Aplaudiments] ♪", False), ("♪", False),
    ("[0, 1]", True), ("(x + y)", True), ("[teacher writes on the board]", True), ("♪ Row your boat ♪", True)])
def test_only_cues_that_name_a_sound_are_left_out(words, kept):
    assert [cue["text"] for cue in cues(f"1\n00:00:01,000 --> 00:00:03,000\n{words}\n")] == [words] * kept


@pytest.mark.asyncio
@pytest.mark.parametrize("name, data, expected", [
    ("lesson.srt", SRT.encode(), f"# Transcript: lesson\n\n{SPOKEN}"),
    ("lesson.vtt", VTT.replace("\n", "\r\n").encode("utf-8-sig"), f"# Transcript: lesson\n\n{SPOKEN}"),
    ("page.htm", b"<p>Hi</p>", "<p>Hi</p>"),
    ("old.txt", "Química – 1862".encode("cp1252"), "Química – 1862"),
    ("wide.txt", "Química".encode("utf-16"), "Química"),
    ("image.txt", b"\x89PNG\x00\x01", None),
    ("empty.vtt", b"WEBVTT\n", None),
])
async def test_text_and_subtitle_files(client: AsyncClient, library: dict, name, data, expected):
    from lamb.library.operations import converter

    base = f"/libraries/{library['id']}"
    sent = await client.post(f"{base}/import/file", files={"file": (name, io.BytesIO(data))},
                             data={"plugin_name": converter(name), "title": "Lesson 1"})
    assert sent.status_code == 202, sent.text
    item = sent.json()["item_id"]
    status = await wait_for_ready(client, library["id"], item)
    if expected is None:
        assert status == "failed"
        assert (await client.get(f"{base}/items/{item}/status")).json()["problem"] == "damaged"
    else:
        assert status == "ready"
        assert (await client.get(f"{base}/items/{item}/content")).text.strip() == expected.strip()


@pytest.mark.parametrize("info, body, ok", [
    ({"subtitles": {"ca": [{"ext": "json3", "url": "x"}, {"ext": "vtt", "url": "y"}]}}, VTT, True),
    ({"automatic_captions": {"en": [{"ext": "srt", "url": "y"}]}}, SRT, False),
    (None, "", False),
])
def test_a_video_without_subtitles_is_not_a_document(monkeypatch, info, body, ok):
    from types import SimpleNamespace

    import yt_dlp

    from lamb.library.plugins import youtube_transcript_import as youtube
    from lamb.library.plugins.base import SourceProblem

    class Downloader:
        def __init__(self, options):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def extract_info(self, url, download):
            if info is None:
                raise yt_dlp.utils.DownloadError("Sign in to confirm")
            return info

    def get(url, timeout):
        assert url == "y"
        return SimpleNamespace(content=body.encode(), raise_for_status=lambda: None)

    monkeypatch.setattr(yt_dlp, "YoutubeDL", Downloader)
    monkeypatch.setattr(youtube, "requests", SimpleNamespace(get=get))
    # Not the copy that keeps earlier answers for the live test.
    monkeypatch.setattr(youtube, "_fetch_transcript", getattr(youtube._fetch_transcript, "__wrapped__", youtube._fetch_transcript))
    plugin = youtube.YouTubeTranscriptImportPlugin()
    if ok:
        found = plugin.import_content("https://youtu.be/abcdefghijk", language="ca")
        assert found.full_text.endswith(SPOKEN) and found.metadata["subtitle_source"] == "manual"
    else:
        with pytest.raises(SourceProblem) as problem:
            plugin.import_content("https://youtu.be/abcdefghijk", language="ca")
        assert problem.value.code == "no_subtitles"


def test_audio_is_not_an_import_format():
    """MarkItDown transcribes audio with a public web service nobody configured here."""
    from lamb.library.plugins.base import PluginRegistry

    for plugin in PluginRegistry.list_plugins():
        assert not {"mp3", "wav", "m4a"} & set(plugin["supported_file_types"]), plugin["name"]


def test_url_import_speaks_the_installed_crawler_version(monkeypatch):
    import inspect

    from firecrawl import FirecrawlApp

    from lamb.library.plugins.url_import import UrlImportPlugin

    crawl = inspect.signature(FirecrawlApp.crawl_url)
    calls = []

    def offline(self, *args, **kwargs):
        calls.append(crawl.bind(self, *args, **kwargs).arguments)
        return {"data": [{"markdown": "Tides rise twice a day.",
                          "metadata": {"title": "Tides", "sourceURL": "https://sea.example/tides"}}]}

    monkeypatch.setattr(FirecrawlApp, "crawl_url", offline)
    result = UrlImportPlugin().import_content("https://sea.example", api_keys={
        "firecrawl_key": "test", "firecrawl_url": "http://crawler.invalid"})
    assert calls[0]["url"] == "https://sea.example"
    assert "Tides rise twice a day." in result.full_text and "https://sea.example/tides" in result.full_text
