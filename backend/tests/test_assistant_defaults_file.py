"""The assistant defaults come from backend/static/json/defaults.json from any working directory (#611).

LambDatabaseManager._load_assistant_defaults_from_file looks for the file next to the
package first, then at cwd-relative fallbacks. Splitting database_manager.py into a
package moves the method one directory deeper, so a path computed from __file__ must be
adjusted. With the working directory elsewhere, only that path can find the file.
"""
import json
from pathlib import Path

import pytest

from lamb.database_manager import LambDatabaseManager

DEFAULTS = Path(__file__).resolve().parents[1] / 'static' / 'json' / 'defaults.json'
LEGACY_INSTALL = Path('/opt/lamb_v4/backend/static/json/defaults.json')


def test_defaults_are_the_config_section_of_the_backend_file_from_any_directory(tmp_path, monkeypatch):
    expected = json.loads(DEFAULTS.read_text(encoding='utf-8'))['config']
    if LEGACY_INSTALL.exists():
        pytest.skip('a legacy install at /opt/lamb_v4 would provide the file whatever the package layout')
    monkeypatch.chdir(tmp_path)
    assert not Path('static/json/defaults.json').exists() and not Path('backend/static/json/defaults.json').exists()
    manager = LambDatabaseManager.__new__(LambDatabaseManager)  # the loader needs no database
    assert manager._load_assistant_defaults_from_file() == expected
