"""An optional teacher model must be selected before any school or report is created."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest


class TeacherSelection(unittest.TestCase):
    def test_require_a_model_for_teacher_mode(self):
        suite = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / 'new'
            for script, args in (
                ('jap.py', [str(output)]),
                ('run.py', ['--image', 'example', '--jap', '--jap-output', str(output)]),
            ):
                for value in ('', ' \t'):
                    with self.subTest(script=script, value=value):
                        result = subprocess.run(
                            [sys.executable, '-B', str(suite / script), *args],
                            cwd=work, text=True, capture_output=True, timeout=10,
                            env=dict(os.environ, NATIVE_JAP_MODEL=value, PATH=''),
                        )
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn('NATIVE_JAP_MODEL', result.stderr)
                        self.assertFalse(output.exists())
