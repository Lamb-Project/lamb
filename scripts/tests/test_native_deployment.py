"""Run with python3 -m unittest discover -s scripts/tests -p test_native_deployment.py."""
import argparse
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import native_stack as stack
import setup_native as setup


class Installation(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.env = Path(folder.name) / "installation file.env"
        self.runtime = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}

    def run_setup(self, *args):
        return subprocess.run(["bash", str(ROOT / "scripts/setup.sh"), "--defaults", "--env-file", str(self.env),
                               *args], cwd=self.env.parent, text=True, capture_output=True, env=self.runtime)

    def compose(self, *args):
        output = subprocess.check_output(["docker", "compose", "--env-file", str(self.env),
            "-f", "docker-compose.next.yaml", *args, "config", "--format", "json"], cwd=ROOT, env=self.runtime)
        return json.loads(output)["services"]

    def test_native_creator_configuration(self):
        for name in ("frontend/svelte-app/static/config.js.sample", "frontend/svelte-app/src/lib/config.js"):
            source = (ROOT / name).read_text().lower()
            self.assertNotIn("openwebuiserver", source, name)
            self.assertNotIn("enableopenwebui", source, name)
        self.assertFalse(any((ROOT / "backend/static/frontend").rglob("*.js")),
                         "Obsolete compiled clients must stay out of public static files")

    def test_release_uses_only_native_chat_sources(self):
        for name in ("open-webui", "backend/lamb/owi_bridge", "backend/utils/pipelines"):
            folder = ROOT / name
            self.assertFalse(any(folder.rglob("*.py")), f"retired code still present in {name}")
        self.assertIn("archive/0.8-open-webui export-ignore",
                      (ROOT / ".gitattributes").read_text().splitlines())
        ignored = (ROOT / ".dockerignore").read_text().splitlines()
        for name in ("archive/0.8-open-webui/", "frontend/chat-markdown/node_modules/",
                     "frontend/svelte-app/static/config.js", "frontend/module-*/static/config.js",
                     "frontend/svelte-app/src/lib/version.js", "frontend/module-*/src/lib/version.js"):
            self.assertIn(name, ignored)

    def test_isolated_default_secrets_and_non_destructive_rerun(self):
        first = self.run_setup("--port", "7099")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(self.env.stat().st_mode & 0o777, 0o600)
        content = self.env.read_bytes()
        self.assertNotIn(b"CHANGE_ME", content)
        self.assertNotEqual(self.run_setup().returncode, 0)
        self.assertEqual(self.env.read_bytes(), content)
        services = self.compose()
        env = services["lamb"]["environment"]
        self.assertEqual((env["LAMB_WEB_HOST"], env["PORT"]), ("http://localhost:7099", "9099"))
        self.assertEqual(services["lamb"]["ports"][0]["published"], "7099")
        self.assertEqual(services["lamb"]["ports"][0]["host_ip"], "127.0.0.1")
        self.assertEqual(env["LAMB_KB_SERVER_TOKEN"], services["kb"]["environment"]["LAMB_API_KEY"])
        self.assertEqual(env["LAMB_LIBRARY_TOKEN"], services["library-manager"]["environment"]["LAMB_API_TOKEN"])
        self.assertEqual(len(base64.urlsafe_b64decode(env["LAMB_MOODLE_ENCRYPTION_KEY"])), 32)
        keys = ["LAMB_ADMIN_PASSWORD", "LAMB_JWT_SECRET", "LAMB_BEARER_TOKEN", "LAMB_LIBRARY_TOKEN",
                "SIGNUP_SECRET_KEY", "LAMB_KB_SERVER_TOKEN", "LAMB_MOODLE_ENCRYPTION_KEY"]
        self.assertEqual(len(set(env[k] for k in keys)), len(keys))
        self.assertTrue(all(env[k] and env[k] not in first.stdout + first.stderr for k in keys))
        self.assertEqual(env["LAMB_ALLOW_END_USER_PASSWORD_SIGNIN"], "false")
        self.assertEqual(env["SIGNUP_ENABLED"], "false")

    def test_https_overlay(self):
        outcome = self.run_setup("--production", "--url", "https://school.example.test/",
                                 "--admin-email", "teacher@example.test")
        self.assertEqual(outcome.returncode, 0, outcome.stderr)
        services = self.compose("-f", "docker-compose.next.prod.yaml")
        self.assertFalse(services["lamb"].get("ports"))
        self.assertFalse(services["kb"].get("ports"))
        self.assertEqual(services["caddy"]["environment"]["LAMB_PUBLIC_HOST"], "school.example.test")
        self.assertEqual(services["lamb"]["environment"]["LAMB_ENVIRONMENT"], "production")

    def test_invalid_inputs_leave_no_file(self):
        for args in (["--url", "https://name:password@localhost"], ["--port", "0"], ["--port", "9090"],
                     ["--url", "https://school.example.test/lamb"], ["--production"],
                     ["--admin-email", "missing"], ["--production", "--port", "7099"]):
            self.assertNotEqual(self.run_setup(*args).returncode, 0)
            self.assertFalse(self.env.exists())
        self.env.symlink_to(self.env.parent / "destination")
        self.assertNotEqual(self.run_setup().returncode, 0)
        self.assertFalse(self.env.resolve().exists())

    def interactive(self, provider, answers, secret_answers):
        args = argparse.Namespace(defaults=False, production=False, port=9099, url="http://localhost:9099",
                                  admin_email="test@example.test")
        prompts = ["O'Brien", provider, *answers]
        with patch("builtins.input", side_effect=prompts), patch.object(setup.getpass, "getpass", side_effect=secret_answers):
            data = setup.configure(args)
        setup.install_file(self.env, setup.render((ROOT / ".env.next.example").read_text(), data))
        return self.compose()

    def test_literal_values_openai(self):
        password = "a$BC #It's from a test"
        token = "local-$UNSET-key"
        services = self.interactive("openai", ["https://model.example.test/v1", "model1", "model1, model2, model1"],
                                    [password, password, "", token])
        env = services["lamb"]["environment"]
        self.assertEqual(env["LAMB_ADMIN_NAME"], "O'Brien")
        # Compose escapes literal dollars in its re-readable config output.
        self.assertEqual(env["LAMB_ADMIN_PASSWORD"].replace("$$", "$"), password)
        self.assertEqual(env["OPENAI_API_KEY"].replace("$$", "$"), token)
        self.assertEqual(env["OPENAI_MODELS"], "model1,model2")
        self.assertEqual(env["GLOBAL_DEFAULT_MODEL_NAME"], "model1")
        self.assertEqual(env["GLOBAL_DEFAULT_MODEL_PROVIDER"], "openai")

    def test_bundled_ollama(self):
        services = self.interactive("ollama", ["", "local-model"], ["", ""])
        self.assertIn("ollama", services)
        env = services["lamb"]["environment"]
        self.assertEqual(env["OLLAMA_MODEL"], env["OLLAMA_DEFAULT_MODEL"])
        self.assertEqual(env["GLOBAL_DEFAULT_MODEL_PROVIDER"], "ollama")

    def test_external_ollama(self):
        services = self.interactive("ollama", ["http://models.example.test:11434", "local-model"], ["", ""])
        self.assertNotIn("ollama", services)
        self.assertEqual(services["lamb"]["environment"]["OLLAMA_BASE_URL"], "http://models.example.test:11434")


class Verification(unittest.TestCase):
    def test_revision_and_unrelated_services(self):
        revision = "f" * 40
        command = ["docker", "compose", "-p", "selected", "-f", "file.yml"]

        def output(*cmd):
            if cmd[:2] == ("docker", "compose"):
                self.assertEqual(list(cmd[:-3]), command)
                self.assertEqual(cmd[-3:-1], ("ps", "-q"))
                return "target-" + cmd[-1]
            if cmd[1] == "inspect":
                self.assertTrue(cmd[-1].startswith("target-"))
                return "image-" + cmd[-1]
            self.assertEqual(cmd[:3], ("docker", "image", "inspect"))
            return revision

        with patch.object(stack, "output", side_effect=output):
            self.assertEqual(len(stack.inspect_services(command, revision)), 3)
            with self.assertRaisesRegex(ValueError, "revision"):
                stack.inspect_services(command, "a" * 40)

    def test_missing_service_or_checkout_aborts(self):
        with patch.object(stack, "output", return_value=""):
            with self.assertRaisesRegex(ValueError, "No running"):
                stack.inspect_services(["docker", "compose"], None)
        with patch.object(stack, "output", return_value="b" * 40):
            with self.assertRaisesRegex(ValueError, "selected revision"):
                stack.checkout_revision("a" * 40)

    def test_health_failure_is_not_success(self):
        with patch.object(stack, "inspect_services", return_value={"local": ("lamb", "abc", "xyz")}), \
             patch.object(stack.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)):
            with self.assertRaisesRegex(ValueError, "endpoint"):
                stack.verify(["docker", "compose"], None, 0)
