"""Check the database path before a service starts or writes files."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

from lamb.data_path import configured_root
from lamb.private_storage import data_root

BACKEND = Path(__file__).resolve().parents[1]


def launch(tmp_path, value):
    env = {**os.environ, "PYTHONPATH": str(BACKEND), "PYTHON_DOTENV_DISABLED": "1"}
    if value is None:
        env.pop("LAMB_DB_PATH", None)
    else:
        env["LAMB_DB_PATH"] = str(value)
    return subprocess.run([sys.executable, "-c", """
from pathlib import Path
import config
from lamb.data_path import configured_root
from lamb.document_provenance import private_root
from lamb.aac.session_logger import _DEFAULT_LOG_DIR
root = configured_root()
assert root == Path(config.LAMB_DB_PATH) == private_root().parent == Path(_DEFAULT_LOG_DIR).parent
print(root)
"""], text=True, capture_output=True, env=env, cwd=tmp_path, timeout=15)


def test_config_and_sources_require_the_same_explicit_root(tmp_path, monkeypatch):
    root = tmp_path / "data"
    result = launch(tmp_path, root)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1] == str(root)
    assert not root.exists()
    result = launch(tmp_path, None)
    monkeypatch.delenv("LAMB_DB_PATH", raising=False)
    with pytest.raises(ValueError) as error:
        data_root()
    assert result.returncode != 0 and str(error.value) in result.stderr


@pytest.mark.parametrize("kind", ["relative", "empty", "static", "file", "link", "up", "root"])
def test_invalid_root_stops_startup_before_sqlite_opens(monkeypatch, tmp_path, kind):
    existing = tmp_path / "existing"
    existing.write_text("unchanged")
    link = tmp_path / "link"
    link.symlink_to(tmp_path, target_is_directory=True)
    value = {"relative": "here", "empty": "", "static": BACKEND / "static" / "data", "file": existing,
             "link": link / "data", "up": tmp_path / "private" / "..", "root": "/"}[kind]
    result = launch(tmp_path, value)
    assert result.returncode != 0 and "LAMB_DB_PATH" in result.stderr
    monkeypatch.setenv("LAMB_DB_PATH", str(value))
    with pytest.raises(ValueError, match="LAMB_DB_PATH"):
        data_root()
    assert existing.read_text() == "unchanged" and not (tmp_path / "data").exists()


def test_root_creation_does_not_change_permissions_on_a_preexisting_mount(tmp_path, monkeypatch):
    folder = tmp_path / "store"
    monkeypatch.setenv("LAMB_DB_PATH", str(folder))
    assert data_root() == configured_root() == folder
    assert folder.stat().st_mode & 0o777 == 0o700
    folder.chmod(0o750)
    assert data_root() == folder and folder.stat().st_mode & 0o777 == 0o750
