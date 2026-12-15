"""An importable test plugin. Sleeps and descendants deliberately ignore the timeout."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from plugins.base import (
    ExtractedImage,
    ImportResult,
    LibraryImportPlugin,
    PageContent,
    PluginRegistry,
)


@PluginRegistry.register
class ProbePlugin(LibraryImportPlugin):
    name = "probe_import"
    supported_source_types = {"file"}
    supported_file_types = {"txt"}

    def get_parameters(self):
        return []

    def import_content(self, source, api_keys=None, **_params):
        path = Path(source)
        mode = path.read_text()
        key = api_keys["probe"]
        helper = None
        if mode == "tree":
            helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        path.with_suffix(".started").write_text(
            json.dumps(
                {
                    "pid": os.getpid(),
                    "helper": helper.pid if helper else None,
                    "key_supplied": key == "private-probe-credential",
                    "key_on_command_line": any(key in arg for arg in sys.argv),
                    "key_in_env": any(key in value for value in os.environ.values()),
                    "service_token": bool(os.environ.get("LAMB_API_TOKEN")),
                }
            )
        )
        if mode == "raise":
            raise ValueError("private source: " + key)
        if mode == "exit":
            os._exit(22)
        if mode in ("blocked", "tree"):
            time.sleep(60)
        if mode == "slow":
            time.sleep(2)
        path.with_suffix(".finished").touch()
        return ImportResult(
            full_text="Teaching notes",
            pages=[PageContent(1, "First page")],
            images=[ExtractedImage("probe.png", b"test-image", 1, "a test image")],
            metadata={"original_filename": path.name, "processing_stats": {"pages": 1}},
            source_ref={"original_filename": path.name},
        )
