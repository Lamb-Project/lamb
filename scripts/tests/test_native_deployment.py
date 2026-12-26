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
import native_backup as backup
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

    def compose(self, *args, old_kb=False):
        # With the old KB Server, as a school that already had it.
        output = subprocess.check_output(["docker", "compose", "--env-file", str(self.env), *(["--profile", "old-kb"] if old_kb else []),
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
        self.assertFalse((ROOT / "archive/0.8-open-webui").exists())
        ignored = (ROOT / ".dockerignore").read_text().splitlines()
        for name in ("frontend/chat-markdown/node_modules/",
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
        self.assertEqual(set(services), {"lamb"})
        self.assertFalse(services["lamb"]["environment"]["LAMB_KB_SERVER"])
        services = self.compose(old_kb=True)
        env = services["lamb"]["environment"]
        self.assertEqual((env["LAMB_WEB_HOST"], env["PORT"]), ("http://localhost:7099", "9099"))
        self.assertEqual(services["lamb"]["ports"][0]["published"], "7099")
        self.assertEqual(services["lamb"]["ports"][0]["host_ip"], "127.0.0.1")
        self.assertEqual(env["LAMB_KB_SERVER_TOKEN"], services["kb"]["environment"]["LAMB_API_KEY"])
        self.assertNotIn("library-manager", services)
        self.assertEqual([v["target"] for v in services["lamb"]["volumes"] if v["source"] == "library-manager-data"],
                         [env["LAMB_LIBRARY_PATH"]])
        self.assertEqual(len(base64.urlsafe_b64decode(env["LAMB_MOODLE_ENCRYPTION_KEY"])), 32)
        keys = ["LAMB_ADMIN_PASSWORD", "LAMB_JWT_SECRET", "LAMB_BEARER_TOKEN",
                "SIGNUP_SECRET_KEY", "LAMB_KB_SERVER_TOKEN", "LAMB_MOODLE_ENCRYPTION_KEY"]
        self.assertEqual(len(set(env[k] for k in keys)), len(keys))
        self.assertTrue(all(env[k] and env[k] not in first.stdout + first.stderr for k in keys))
        self.assertEqual(env["SIGNUP_ENABLED"], "false")

    def test_https_overlay(self):
        outcome = self.run_setup("--production", "--url", "https://school.example.test/",
                                 "--admin-email", "teacher@example.test")
        self.assertEqual(outcome.returncode, 0, outcome.stderr)
        self.assertEqual(set(self.compose("-f", "docker-compose.next.prod.yaml")), {"lamb", "caddy"})
        services = self.compose("-f", "docker-compose.next.prod.yaml", old_kb=True)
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

    def test_documented_browser_and_notepad_settings_reach_the_application(self):
        self.assertEqual(self.run_setup().returncode, 0)
        changes = {
            "LAMB_PUBLIC_BASE_URL": "https://school.example.test",
            "LAMB_FRONTEND_BASE_URL": "/creator",
            "LAMB_FRONTEND_LAMB_SERVER": "https://school.example.test",
            "LAMB_ENABLE_DEBUG": "true",
            "LAMB_NOTEPAD_MAX_PAGES": "29",
            "LAMB_NOTEPAD_MAX_PAGE_TOKENS": "732",
        }
        with self.env.open("a") as out:
            for name, value in changes.items():
                print(name + "=" + value, file=out)
            print("SETUP_ONLY_OPTION=not-an-application-setting", file=out)
        environment = self.compose()["lamb"]["environment"]
        self.assertEqual(changes, {k: environment.get(k) for k in changes})
        self.assertNotIn("SETUP_ONLY_OPTION", environment)

    def test_production_validation_happens_before_writing_the_file(self):
        args = argparse.Namespace(defaults=False, production=True, port=None,
                                  url="https://school.example.test", admin_email="staff@example.test")
        for value in ("too short", "CHANGE_ME_strong_admin_password", args.admin_email.upper(), " " * 13):
            with self.subTest(kind=value[:3]), patch("builtins.input", side_effect=["Instructor", "later"]), \
                    patch.object(setup.getpass, "getpass", side_effect=[value, value, ""]):
                with self.assertRaisesRegex(ValueError, "administrator password"):
                    setup.configure(args)
                self.assertFalse(self.env.exists())

    def test_blank_production_password_generates_a_usable_value(self):
        args = argparse.Namespace(defaults=False, production=True, port=None,
                                  url="https://school.example.test", admin_email="staff@example.test")
        with patch("builtins.input", side_effect=["Instructor", "later"]), \
                patch.object(setup.getpass, "getpass", side_effect=["", ""]):
            first = setup.configure(args)
        self.assertGreaterEqual(len(first["LAMB_ADMIN_PASSWORD"]), 12)
        self.assertNotIn("CHANGE_ME", first["LAMB_ADMIN_PASSWORD"])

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


class RecoveryCopy(unittest.TestCase):
    def setUp(self):
        self.command = ["docker", "compose", "-p", "school"]
        self.config = {"name": "school", "volumes": {}, "services": {}}
        for name, targets in backup.STORES.items():
            mounts = []
            for target, label in targets.items():
                source = "store-" + label
                self.config["volumes"][source] = {"name": "custom-" + label}
                mounts.append({"target": target, "source": source, "type": "volume"})
            self.config["services"][name] = {"image": "teacher:revision", "volumes": mounts}
        self.school = backup.layout(self.config)
        self.names = list(self.school.volumes.values())

    def discover(self, names, containers=False, before_the_move=False, library_volume="custom-library-manager-data"):
        def read(*cmd):
            if any("service=library-manager" in part for part in cmd):
                return "library-manager" if before_the_move else ""
            if "config" in cmd:
                return json.dumps(self.config)
            if "volume" in cmd:
                return "\n".join(names)
            if "{{json .Config.Env}}" in cmd:
                return "[]"
            if "inspect" in cmd:
                if cmd[-1] == "library-manager":
                    return json.dumps([{"Destination": "/app/data", "Type": "volume", "Name": library_volume}])
                return json.dumps([{"Destination": target, "Type": "volume", "Name": "custom-" + label}
                                   for target, label in backup.STORES[cmd[-1]].items()
                                   if not (before_the_move and target == "/data/library")])
            return cmd[-1] if containers else ""
        with patch.object(backup, "read", side_effect=read):
            return backup.existing_school(self.command)

    def test_existing_stores_after_compose_down_are_not_a_fresh_school(self):
        self.assertIsNone(self.discover(["another-project"]))
        self.assertEqual(self.discover(self.names), self.school)
        self.assertEqual(self.discover(self.names, containers=True), self.school)
        with self.assertRaisesRegex(ValueError, "part"):
            self.discover(self.names[:-1])
        self.config["volumes"]["store-lamb"]["name"] = "other-project"
        with self.assertRaisesRegex(ValueError, "mounts differ"):
            self.discover(self.names + ["other-project"], containers=True)

    def test_the_old_kb_server_stays_only_where_it_has_data(self):
        for names, expected in ((self.names, True), (["custom-lamb", "custom-kb-static"], True), (["custom-lamb"], False), ([], False)):
            with patch.object(backup, "read", side_effect=lambda *cmd: json.dumps(self.config) if "config" in cmd else "\n".join(names)):
                self.assertEqual(backup.has_old_kb(self.command), expected)
        del self.config["services"]["kb"]
        school = backup.layout(self.config)
        self.assertEqual((school.services, len(school.volumes)), (["lamb"], 3))
        self.assertEqual(self.discover(list(school.volumes.values()), containers=True), school)
        self.assertIn("--without-old-kb", backup.snapshot_command(school, Path("/recovery")))
        self.assertNotIn("--without-old-kb", backup.snapshot_command(self.school, Path("/recovery")))

    def test_a_school_with_the_separate_library_service_is_recognised(self):
        self.assertEqual(self.discover(self.names, containers=True, before_the_move=True), self.school)
        with self.assertRaisesRegex(ValueError, "mounts differ"):
            self.discover(self.names, containers=True, before_the_move=True, library_volume="another-school")

    def test_a_library_outside_its_volume_is_not_taken_for_an_earlier_release(self):
        installed = [{"Destination": target, "Type": "volume", "Name": "custom-" + label}
                     for target, label in backup.STORES["lamb"].items() if target != "/data/library"]
        for mounts, environment in ((installed + [{"Destination": "/data/library", "Type": "bind"}], []),
                                    (installed, ["LAMB_LIBRARY_PATH=/data/library"])):
            def read(*cmd):
                if "config" in cmd:
                    return json.dumps(self.config)
                if "volume" in cmd:
                    return "\n".join(self.names)
                if "inspect" in cmd:
                    return json.dumps(environment if "{{json .Config.Env}}" in cmd else mounts)
                return "lamb" if cmd[-1] == "lamb" else ""
            with patch.object(backup, "read", side_effect=read), self.assertRaisesRegex(ValueError, "mounts differ"):
                backup.existing_school(self.command)

    def test_the_separate_library_service_stops_for_the_copy_and_returns_only_after_a_failure(self):
        for failed in (False, True):
            with self.subTest(failed=failed), tempfile.TemporaryDirectory() as root, \
                    patch.object(backup, "read", side_effect=["old-lamb\nold-kb", "old-library"] + [""] * 5), \
                    patch.object(backup, "run") as run:
                def simulate(*args):
                    if args[:2] == ("docker", "run"):
                        if failed:
                            raise subprocess.CalledProcessError(1, ["backup"])
                        work, = Path(root).iterdir()
                        (work / "snapshot").mkdir()
                run.side_effect = simulate
                if failed:
                    with self.assertRaises(subprocess.CalledProcessError):
                        backup.preserve(self.command, self.school, Path(root))
                    self.assertEqual(run.call_args.args, ("docker", "start", "old-lamb", "old-kb", "old-library"))
                else:
                    backup.preserve(self.command, self.school, Path(root))
                    self.assertNotIn("start", [part for call in run.call_args_list for part in call.args])
                self.assertEqual(run.call_args_list[1].args, ("docker", "stop", "old-library"))

    def test_check_the_configuration_even_with_no_running_school(self):
        for prefix in ("", "T_", "school2_"):
            self.config["services"]["lamb"]["environment"] = {"LAMB_DB_PREFIX": prefix}
            school = self.discover(self.names)
            command = backup.snapshot_command(school, Path("/recovery"))
            self.assertIn("--check-prefix=" + prefix, command)
        with self.assertRaisesRegex(ValueError, "LAMB_DB_PREFIX"):
            self.discover(self.names, containers=True)

    def test_duplicates_and_nonstandard_stores_are_not_skipped(self):
        self.config["volumes"]["store-lamb"]["name"] = "custom-kb-data"
        with self.assertRaisesRegex(ValueError, "distinct"):
            backup.layout(self.config)
        self.config["services"]["lamb"]["volumes"][0]["type"] = "bind"
        with self.assertRaisesRegex(ValueError, "bind-mounted"):
            backup.layout(self.config)

    def test_only_stopped_stores_are_copied_with_a_private_offline_container(self):
        with tempfile.TemporaryDirectory() as root, patch.object(backup, "read", side_effect=[
                "old-lamb\nold-kb", "", "", "", "", "", ""]), patch.object(backup, "run") as run:
            def simulate(*args):
                if args[:2] == ("docker", "run"):
                    work, = Path(root).iterdir()
                    (work / "snapshot").mkdir()
            run.side_effect = simulate
            folder = backup.preserve(self.command, self.school, Path(root))
            self.assertTrue(folder.is_relative_to(Path(root).resolve()))
            self.assertEqual(folder.parent.stat().st_mode & 0o777, 0o700)
            stop, execute = run.call_args_list
            self.assertEqual(stop.args, (*self.command, "stop", *backup.STORES))
            self.assertIn("none", execute.args)
            self.assertIn("--read-only", execute.args)
            for name in self.names:
                self.assertTrue(any(f"source={name}," in arg and ",readonly," in arg for arg in execute.args))
            self.assertNotIn("--webui", execute.args)

    def test_copy_failure_or_a_second_writer_resumes_only_the_previous_containers(self):
        for external in (True, False):
            with self.subTest(external=external), tempfile.TemporaryDirectory() as root, \
                    patch.object(backup, "read", side_effect=["old-lamb\nold-kb", ""] + ["other" if external else ""] * 5), \
                    patch.object(backup, "run") as run:
                if not external:
                    run.side_effect = [None, subprocess.CalledProcessError(1, ["backup"]), None]
                with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                    backup.preserve(self.command, self.school, Path(root))
                self.assertEqual(run.call_args.args, ("docker", "start", "old-lamb", "old-kb"))
                self.assertEqual(run.call_count, 2 if external else 3)

    def test_an_extra_mount_or_changed_storage_root_cannot_be_ignored(self):
        for service, path in (("lamb", "/data/lamb/uploads"), ("kb", "/app/backend/data/collections"),
                              ("lamb", "/data/library/courses")):
            config = json.loads(json.dumps(self.config))
            config["services"][service]["volumes"].append(
                {"type": "volume", "target": path, "source": "store-lamb"})
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "nested"):
                backup.layout(config)
        for service, variable in (("lamb", "LAMB_DB_PATH"), ("kb", "KB_CONFIG_PATH"),
                                  ("lamb", "LAMB_LIBRARY_PATH")):
            config = json.loads(json.dumps(self.config))
            config["services"][service]["environment"] = {variable: "/outside"}
            with self.subTest(service=service), self.assertRaisesRegex(ValueError, variable):
                backup.layout(config)
        self.config["services"]["lamb"]["volumes"][0]["volume"] = {"subpath": "second-school"}
        with self.assertRaisesRegex(ValueError, "subdirectory"):
            backup.layout(self.config)

    def test_missing_local_backup_reopens_old_school(self):
        with tempfile.TemporaryDirectory() as root, patch.object(backup, "read", side_effect=[
                "old-lamb", "", "", "", "", "", ""]), patch.object(backup, "run") as run:
            with self.assertRaisesRegex(ValueError, "backup directory"):
                backup.preserve(self.command, self.school, Path(root))
            self.assertEqual(run.call_args.args, ("docker", "start", "old-lamb"))

    def test_restart_failure_includes_the_copy_failure_and_lists_containers(self):
        with tempfile.TemporaryDirectory() as root, patch.object(backup, "read", side_effect=[
                "old-lamb", "old-library", "", "", "", "", ""]), patch.object(backup, "run") as run:
            run.side_effect = [None, OSError("no space"), subprocess.CalledProcessError(1, ["start"])]
            with self.assertRaisesRegex(ValueError, "old-lamb old-library") as failed:
                backup.preserve(self.command, self.school, Path(root))
            self.assertIsInstance(failed.exception.__cause__, OSError)
            self.assertIn("no space", str(failed.exception))

    def test_deploy_cannot_start_the_new_release_after_a_backup_failure(self):
        expected = "a" * 40
        blank = json.dumps({"services": {"lamb": {"environment": {"LAMB_KB_SERVER": ""}}}})
        with tempfile.TemporaryDirectory() as root, patch.object(stack, "checkout_revision", return_value=expected), \
                patch.object(stack, "output", side_effect=lambda *cmd: blank if "config" in cmd else expected), patch.object(stack.subprocess, "run") as run, \
                patch.object(backup, "existing_school", return_value=self.school), \
                patch.object(backup, "has_old_kb", return_value=True), \
                patch.object(backup, "preserve", side_effect=ValueError("Backup failed")), \
                patch.dict(os.environ), patch("sys.stderr"), patch.object(stack, "verify") as verify:
            env = Path(root) / "settings"
            env.touch()
            with patch.object(sys, "argv", ["native_stack.py", "deploy", "--env-file", str(env)]):
                with self.assertRaises(SystemExit) as failure:
                    stack.main()
            self.assertEqual(failure.exception.code, 1)
            self.assertFalse(any("up" in call.args[0] for call in run.call_args_list))
            self.assertEqual(os.environ["LAMB_KB_SERVER"], "http://kb:9090")
            self.assertTrue(any(call.args[0][-3:] == ["build", "lamb", "kb"] for call in run.call_args_list))
            verify.assert_not_called()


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
            self.assertEqual(len(stack.inspect_services(command, revision)), 1)
            self.assertEqual(len(stack.inspect_services(command, revision, ("lamb", "kb"))), 2)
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
