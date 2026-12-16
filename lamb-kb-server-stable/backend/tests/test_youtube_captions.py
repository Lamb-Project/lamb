"""Synthetic yt-dlp metadata and subtitles. No YouTube traffic."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from plugins import youtube_transcript_ingest as plugin
from plugins._youtube_captions import CaptionProblem, select_track
from plugins.base import PluginRegistry
from schemas.files import ProcessingStats


VIDEO = "https://youtu.be/123456789ab"
SRT = "1\n00:01:02,300 --> 00:01:04,700\nBon dia!\n"


def track(query="lang=es", ext="srt"):
    return {"ext": ext, "url": "https://fixture.invalid/caption?" + query}


def spanish():
    return {
        "title": "Clase", "language": "es",
        "automatic_captions": {
            "es-orig": [track()], "es": [track()],
            "en": [track("lang=es&tlang=en&token=private")],
        },
    }


class YouTubeCaptions(unittest.TestCase):
    def setUp(self):
        self.plugin = plugin.YouTubeTranscriptIngestPlugin()
        self.extract = self.enterContext(patch.object(plugin.yt_dlp, "YoutubeDL"))
        self.info = self.extract.return_value.__enter__.return_value.extract_info
        self.info.return_value = spanish()
        self.download = self.enterContext(patch("requests.get"))
        self.download.return_value = Mock(status_code=200, text=SRT)
        self.stats = Mock()

    def ingest(self, **params):
        return self.plugin.ingest("dummy.txt", video_url=VIDEO, stats_callback=self.stats, **params)

    def warning(self):
        return ProcessingStats(**self.stats.call_args.args[0]).caption_warning

    def test_refuse_before_translation_even_with_string_boolean(self):
        for value in (None, "true", "false", 1, False):
            with self.subTest(value=value), self.assertRaisesRegex(CaptionProblem, "HTTP 429") as error:
                self.ingest(allow_auto_translation=value)
            self.assertIn("original language (es)", str(error.exception))
            self.assertIn(".srt", str(error.exception))
            self.assertNotIn("private", str(error.exception))
        self.info.assert_called_with("https://www.youtube.com/watch?v=123456789ab", download=False)
        opts = self.extract.call_args.args[0]
        self.assertTrue(opts["writeautomaticsub"] and opts["writesubtitles"])
        self.download.assert_not_called()
        self.assertEqual(self.warning().reason, "translation")
        self.assertEqual(self.warning().requested, "en")
        self.assertEqual(self.warning().source, "es")

    def test_retry_after_changing_language_clears_previous_warning(self):
        with self.assertRaises(CaptionProblem):
            self.ingest()
        self.assertIsNotNone(self.warning())
        self.ingest(language="es")
        self.assertIsNone(self.warning())

    def test_explicit_translation_downloaded_once_and_labelled(self):
        chunks = self.ingest(allow_auto_translation=True)
        self.download.assert_called_once()
        self.assertIn("tlang=en", self.download.call_args.args[0])
        meta = chunks[0]["metadata"]
        self.assertEqual((meta["caption_kind"], meta["caption_source_language"]), ("translation", "es"))
        self.assertEqual(meta["language"], "en")
        self.assertTrue(meta["source_url"].endswith("?t=62"))
        self.assertNotIn("private", repr(chunks))

    def test_uploader_target_language_wins(self):
        self.info.return_value["subtitles"] = {"en": [track("lang=en&upload=1")]}
        chunks = self.ingest(language=" EN ")
        self.assertIn("upload=1", self.download.call_args.args[0])
        self.assertEqual(chunks[0]["metadata"]["caption_kind"], "manual")

    def test_original_and_plain_alias_with_source_are_safe(self):
        info = self.info.return_value
        info["automatic_captions"]["es-orig"] = [track("lang=es&original=1")]
        self.assertEqual(self.ingest(language="es")[0]["metadata"]["caption_kind"], "automatic")
        self.assertIn("original=1", self.download.call_args.args[0])
        del info["automatic_captions"]["es-orig"]
        del info["language"]
        self.assertEqual(self.ingest(language="es")[0]["text"], "Bon dia!")

    def test_target_overrides_label_and_missing_source_needs_consent(self):
        for key in ("es-orig", "es"):
            info = {"automatic_captions": {key: [track("lang=fr&tlang=es")]}}
            with self.assertRaisesRegex(CaptionProblem, "HTTP 429"):
                select_track(info, "es")
        info = {"automatic_captions": {"es": [track("token=private")]}}
        with self.assertRaisesRegex(CaptionProblem, "HTTP 429"):
            select_track(info, "es")
        info["language"] = "es"
        self.assertEqual(select_track(info, "es").kind, "automatic")

    def test_compound_translation_and_regional_labels(self):
        info = {"automatic_captions": {"en-es": [track("lang=es&tlang=en-es")]}}
        with self.assertRaises(CaptionProblem):
            select_track(info, "en")
        self.assertEqual(select_track(info, "en", True).source, "es")
        info = {"subtitles": {"pt-BR": [track("lang=pt-BR")]}}
        self.assertEqual(select_track(info, "pt-br").kind, "manual")

    def test_missing_language_never_relabelled(self):
        for language in ("eu", "ca", "ja"):
            with self.assertRaisesRegex(CaptionProblem, "No usable captions"):
                self.ingest(language=language, allow_auto_translation=True)
        self.assertEqual(self.warning().reason, "missing")
        self.download.assert_not_called()

    def test_invalid_language_rejected_locally(self):
        with self.assertRaisesRegex(ValueError, "language code"):
            self.ingest(language=".*")
        self.info.assert_not_called()

    def test_real_429_retains_instructions_without_retry(self):
        self.download.return_value.status_code = 429
        with self.assertRaisesRegex(CaptionProblem, "Wait before retrying"):
            self.ingest(allow_auto_translation=True)
        self.download.assert_called_once()
        self.assertEqual(self.warning().reason, "limited")
        self.info.side_effect = ValueError("https://fixture.invalid/private HTTP Error 429: Too Many Requests")
        with self.assertRaisesRegex(CaptionProblem, "HTTP 429") as error:
            self.ingest(language="es")
        self.assertNotIn("private", str(error.exception))
        self.download.assert_called_once()

    def test_no_signed_url_if_provider_or_content_fails(self):
        import requests
        self.download.side_effect = requests.HTTPError("https://fixture.invalid/private")
        with self.assertRaisesRegex(CaptionProblem, ".srt") as error:
            self.ingest(language="es")
        self.assertNotIn("private", str(error.exception))
        self.assertEqual(self.warning().reason, "unavailable")

    def test_parse_json3_text_and_timestamps(self):
        self.info.return_value = {"subtitles": {"ca": [track("lang=ca", "json3")]}}
        self.download.return_value.text = json.dumps({"events": [
            {"wWinId": 1},
            {"tStartMs": 2354, "dDurationMs": 2100, "segs": [{"utf8": "Sí"}, {"utf8": ", ara"}]},
            {"tStartMs": 4454, "segs": [{"utf8": "\n"}]},
        ]})
        chunk = self.ingest(language="ca")[0]
        self.assertEqual(chunk["text"], "Sí, ara")
        self.assertAlmostEqual(chunk["metadata"]["start_time"], 2.354)
        self.assertAlmostEqual(chunk["metadata"]["end_time"], 4.454)

    def test_parse_webvtt_with_settings(self):
        self.info.return_value = {"subtitles": {"ca": [track("lang=ca", "vtt")]}}
        self.download.return_value.text = (
            "WEBVTT\n\n00:12.500 --> 00:14.000 align:start\n<c>Pa &amp; tomàquet</c>\n\n"
            "00:00:15.000 --> 00:00:17.000\n<00:00:15.200>Fet!\n"
        )
        chunk = self.ingest(language="ca")[0]
        self.assertEqual(chunk["text"], "Pa & tomàquet Fet!")
        self.assertAlmostEqual(chunk["metadata"]["start_time"], 12.5)
        self.assertEqual(chunk["metadata"]["end_time"], 17)

    def test_manual_srt_skips_youtube(self):
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / "class.srt"
            file.write_text(SRT)
            result = self.plugin.ingest(str(file), video_url=VIDEO, language="ca")
        self.assertEqual(result[0]["text"], "Bon dia!")
        self.info.assert_not_called()
        self.download.assert_not_called()

    def test_mixed_list_persists_partial_warning_and_retains_success(self):
        self.info.side_effect = [spanish(), {"subtitles": {"en": [track("lang=en")]}}]
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / "urls.txt"
            file.write_text(VIDEO + "\nhttps://youtu.be/bbcdef12345\n")
            result = self.plugin.ingest(str(file), stats_callback=self.stats)
        self.download.assert_called_once()
        self.assertEqual(result[0]["metadata"]["video_id"], "bbcdef12345")
        self.assertEqual(result[0]["metadata"]["skipped_video_count"], 1)
        warning = self.warning()
        self.assertEqual((warning.skipped, warning.total, warning.video), (1, 2, "123456789ab"))

    def test_simple_mode_shows_choices_and_keeps_job_warnings(self):
        name = self.plugin.name
        with patch.object(PluginRegistry, "get_ingest_plugin_mode", return_value="SIMPLIFIED"):
            params = next(p["parameters"] for p in PluginRegistry.list_ingest_plugins() if p["name"] == name)
            self.assertIn("language", params)
            self.assertIn("allow_auto_translation", params)
            self.assertNotIn("chunk_duration", params)
            accepted = PluginRegistry.sanitize_ingest_params(name, {
                "allow_auto_translation": True, "language": "en", "chunk_duration": 7,
                "stats_callback": self.stats, "progress_callback": "fake",
            })
        self.assertEqual(accepted, {
            "allow_auto_translation": True, "language": "en", "stats_callback": self.stats,
        })
