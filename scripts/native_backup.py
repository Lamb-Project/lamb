"""Protect the standard school stores before restarting a native deployment."""
from dataclasses import dataclass
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
STORES = {
    "lamb": {"/data/lamb": "lamb", "/app/backend/static": "lamb-static",
             "/data/library": "library-manager-data"},
    "kb": {"/app/backend/data": "kb-data", "/app/backend/static": "kb-static"},
}
# Before the Library moved into LAMB its volume belonged to this service. The
# current Compose files no longer name it, so find its container by label.
RETIRED = "library-manager"
# Only a school that already had it runs the old KB Server.
OLD_KB = "old-kb"
RETIRED_PATH = "/app/data"


def read(*cmd):
    return subprocess.check_output(cmd, cwd=ROOT, timeout=60, text=True).strip()


def run(*cmd):
    subprocess.run(cmd, check=True, cwd=ROOT)


@dataclass(frozen=True)
class School:
    name: str
    image: str
    volumes: dict
    prefix: str = "LAMB_"

    @property
    def services(self):
        return [service for service, targets in STORES.items() if set(targets.values()) <= set(self.volumes)]


LOCATIONS = {
    "lamb": {"LAMB_DB_PATH": "/data/lamb", "LAMB_LIBRARY_PATH": "/data/library"},
    "kb": {"KB_CONFIG_PATH": "/app/backend/data/config.json"},
    RETIRED: {"DATA_DIR": RETIRED_PATH},
}


def check_locations(service, destinations, environment):
    for variable, expected in LOCATIONS[service].items():
        if variable in environment and environment[variable] != expected:
            raise ValueError(f"{variable} changes the native data location. Back up this layout offline.")
    # A Docker volume mounted separately for the copy cannot see a second
    # volume mounted inside it by a running service.
    roots = {Path(path) for path in STORES.get(service, (RETIRED_PATH,))}
    if any(roots.intersection(Path(mount).parents) for mount in destinations):
        raise ValueError("A nested mount hides part of the school. Back up all stores offline.")


def has_old_kb(command):
    """Whether this project has data of the old KB Server. Its volumes stay after the containers are gone."""
    config = json.loads(read(*command, "--profile", OLD_KB, "config", "--format", "json"))
    mounts = {entry["target"]: entry for entry in config["services"]["kb"]["volumes"]}
    entries = [mounts[target] for target in STORES["kb"] if target in mounts]
    if any(entry["type"] != "volume" for entry in entries):
        return True  # The backup explains what to do with a custom layout.
    present = set(read("docker", "volume", "ls", "--format", "{{.Name}}").splitlines())
    return any(config["volumes"][entry["source"]]["name"] in present for entry in entries)


def layout(config):
    """Use the fully resolved project and volume names. Never print Compose config."""
    try:
        project = config["name"]
        image = config["services"]["lamb"]["image"]
        volumes = {}
        for service, targets in STORES.items():
            if service == "kb" and service not in config["services"]:
                continue
            container = config["services"][service]
            mounts = {v["target"]: v for v in container["volumes"]}
            check_locations(service, mounts, container.get("environment") or {})
            for target, label in targets.items():
                entry = mounts[target]
                if (entry.get("volume") or {}).get("subpath"):
                    raise ValueError("A volume uses a subdirectory. Back up this layout offline.")
                if entry["type"] != "volume":
                    raise ValueError("A school directory is bind-mounted. Back up this layout offline.")
                volumes[label] = config["volumes"][entry["source"]]["name"]
    except (TypeError, KeyError) as error:
        raise ValueError("Cannot identify the native data stores. Check the Compose files.") from error
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", project) or not image:
        raise ValueError("Missing Compose project name or image.")
    if len(set(volumes.values())) != len(volumes) or any(not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", v)
                                               for v in volumes.values()):
        raise ValueError("The school needs distinct named stores.")
    prefix = (config["services"]["lamb"].get("environment") or {}).get("LAMB_DB_PREFIX", "LAMB_")
    if not isinstance(prefix, str):
        raise ValueError("Check LAMB_DB_PREFIX before deploying.")
    return School(project, image, volumes, prefix)


def retired_containers(school, *options):
    return read("docker", "ps", *options, "-q", "--filter", "label=com.docker.compose.project=" + school.name,
                "--filter", "label=com.docker.compose.service=" + RETIRED).splitlines()


def container_mounts(service, container):
    """Destination to volume name, or None for another kind of mount. Never print the environment."""
    mounts = json.loads(read("docker", "inspect", "--format", "{{json .Mounts}}", container))
    values = json.loads(read("docker", "inspect", "--format", "{{json .Config.Env}}", container))
    environment = dict(v.split("=", 1) for v in values or [] if "=" in v)
    check_locations(service, [m["Destination"] for m in mounts], environment)
    return {v["Destination"]: v.get("Name") if v.get("Type") == "volume" else None for v in mounts}, environment


def existing_school(command):
    school = layout(json.loads(read(*command, "config", "--format", "json")))
    present = set(read("docker", "volume", "ls", "--format", "{{.Name}}").splitlines())
    active = set(school.volumes.values()) & present
    found = False
    for service in school.services:
        targets = STORES[service]
        for container in read(*command, "ps", "--all", "-q", service).splitlines():
            found = True
            named, environment = container_mounts(service, container)
            if service == "lamb" and environment.get("LAMB_DB_PREFIX", "LAMB_").lower() != school.prefix.lower():
                raise ValueError("LAMB_DB_PREFIX changed. Use the prefix of the installed school.")
            # An installed LAMB from before the move has no Library volume of its own.
            if any(named.get(path) != school.volumes[label] for path, label in targets.items()
                   if path in named or path != "/data/library" or "LAMB_LIBRARY_PATH" in environment):
                raise ValueError("Installed data mounts differ from the requested deployment. Check the project.")
    for container in retired_containers(school, "--all"):
        found = True
        if container_mounts(RETIRED, container)[0].get(RETIRED_PATH) != school.volumes["library-manager-data"]:
            raise ValueError("Installed data mounts differ from the requested deployment. Check the project.")
    if not found and not active:
        return None
    if active != set(school.volumes.values()):
        raise ValueError("Only part of this school is present. Restore or reconcile its stores offline.")
    return school


def snapshot_command(school, folder):
    cmd = ["docker", "run", "--rm", "--network", "none", "--read-only", "--entrypoint", "python"]
    for label, volume in school.volumes.items():
        cmd.extend(["--mount", f"type=volume,source={volume},target=/stores/{label},readonly,volume-nocopy"])
    cmd.extend(["--mount", f"type=bind,source={folder},target=/recovery", school.image, "-B",
                "/app/backend/scripts/snapshot_student_chat.py", "backup", "--native-root", "/stores",
                "--check-prefix=" + school.prefix, *([] if "kb" in school.services else ["--without-old-kb"]),
                "/recovery/snapshot"])
    return cmd


def preserve(command, school, parent):
    """A failed copy leaves data untouched. Resume only the original running containers."""
    if parent is None:
        parent = Path.home() / ".local" / "state" / "lamb" / "backups"
    parent = parent.expanduser().resolve()
    if parent == ROOT or ROOT in parent.parents or "," in str(parent):
        raise ValueError("Choose a private backup directory outside the checkout with no comma in its name.")
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder = Path(tempfile.mkdtemp(prefix=school.name + "-", dir=parent))
    current = read(*command, "ps", "-q", *school.services).splitlines()
    retired = retired_containers(school)
    running = current + retired
    try:
        if current:
            run(*command, "stop", *school.services)
        if retired:
            # It stays stopped after the upgrade. LAMB now runs the Library on the same volume.
            run("docker", "stop", *retired)
        for volume in school.volumes.values():
            if read("docker", "ps", "-q", "--filter", "volume=" + volume):
                raise ValueError("Another container is using school data. Stop all writers before retrying.")
        run(*snapshot_command(school, folder))
        # The helper verified the manifest and files. Confirm its bind mount
        # reached this host as well (the Docker daemon may be remote).
        if (folder / "snapshot").is_symlink() or not (folder / "snapshot").is_dir():
            raise ValueError("The checked backup directory is missing on this host. Check the Docker context.")
    except (OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as error:
        if running:
            try:
                run("docker", "start", *running)
            except (OSError, subprocess.SubprocessError) as restart:
                raise ValueError(f"School backup failed ({error}). Automatic restart failed ({restart}). "
                                 f"Check the original containers and run docker start {' '.join(running)}.") from error
        raise
    print(f"Verified stopped school data in {folder / 'snapshot'}. Keep the previous configuration and keys separately.",
          flush=True)
    return folder / "snapshot"
