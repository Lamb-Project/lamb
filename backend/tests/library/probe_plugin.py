"""An importable test plugin. Sleeps and descendants deliberately ignore the timeout."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from lamb.library.plugins.base import (
    ExtractedImage,
    ImportResult,
    LibraryImportPlugin,
    PageContent,
    PluginRegistry,
)


def readable(path):
    try:
        with open(path, "rb"):
            return True
    except OSError:
        return False


@PluginRegistry.register
class ProbePlugin(LibraryImportPlugin):
    name = "probe_import"
    supported_source_types = {"file"}
    supported_file_types = {"txt"}
    required_keys = ["probe"]

    def get_parameters(self):
        return []

    def import_content(self, source, api_keys=None, **_params):
        path = Path(source)
        mode = path.read_text()
        key = api_keys.get("probe", "absent")
        helper = None
        if mode == "tree":
            helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        # The converter cannot write next to the upload, so report to a folder of the test.
        report = Path(os.environ["PLUGIN_PROBE_REPORTS"]) / path.stem
        (report.with_suffix(".partial")).write_text(
            json.dumps(
                {
                    "pid": os.getpid(),
                    "helper": helper.pid if helper else None,
                    "key_supplied": key == "private-probe-credential",
                    "key_on_command_line": any(key in arg for arg in sys.argv),
                    "key_in_env": any(key in value for value in os.environ.values()),
                    "user": os.getuid(),
                    "groups": os.getgroups(),
                    "environment": sorted(os.environ),
                    "readable": [p for p in json.loads(os.environ["PLUGIN_PROBE_PATHS"]) if readable(p)],
                }
            )
        )
        report.with_suffix(".partial").rename(report.with_suffix(".started"))
        if mode == "raise":
            raise ValueError("private source: " + key)
        if mode == "exit":
            os._exit(22)
        if mode in ("blocked", "tree"):
            time.sleep(60)
        if mode == "slow":
            time.sleep(2)
        if mode == "link":
            (Path(os.environ["TMPDIR"]) / "item/content/images").mkdir(parents=True)
            (Path(os.environ["TMPDIR"]) / "item/content/images/figure.png").symlink_to(
                json.loads(os.environ["PLUGIN_PROBE_PATHS"])[0])
        if mode == "original":
            (Path(os.environ["TMPDIR"]) / "item/original").mkdir(parents=True)
            (Path(os.environ["TMPDIR"]) / "item/original/reading.txt").write_text("not what was uploaded")
        report.with_suffix(".finished").touch()
        return ImportResult(
            full_text="Teaching notes",
            pages=[PageContent(1, "First page")],
            images=[ExtractedImage("probe.png", b"test-image", 1, "a test image")],
            metadata={"original_filename": path.name, "processing_stats": {"pages": 1}},
            source_ref={"original_filename": path.name},
        )
