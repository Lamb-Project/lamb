"""Create, verify or restore offline native-chat upgrade snapshots to a new directory."""

import argparse
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile

DATABASES = {"lamb": "lamb_v4.db", "webui": "webui.db"}
NATIVE_STORES = ("lamb", "lamb-static", "kb-data", "kb-static", "library-manager-data")
# A school installed with 1.0 or later never had the old KB Server.
OLD_KB = {"kb-data", "kb-static"}
SIDE = ("-wal", "-shm", "-journal")
MAGIC = b"SQLite format 3\x00"


def header(path):
    with path.open("rb") as stream:
        return stream.read(20)


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def store_entries(root):
    """Propagate directory read failures instead of silently omitting a subtree."""
    def failed(error):
        raise error

    for directory, subdirs, files in os.walk(root, onerror=failed):
        for name in (*subdirs, *files):
            item = Path(directory) / name
            if item.is_symlink():
                raise ValueError("Unexpected symlink. Mount external storage explicitly before taking a snapshot.")
            if not (item.is_dir() or item.is_file()):
                raise ValueError("Unsupported special file in snapshot")
            yield item


@contextmanager
def offline_source(database, destination):
    """Let SQLite rebuild its side files on a disposable copy of a stopped database."""
    start = header(database)
    if len(start) != 20 or not start.startswith(MAGIC):
        raise ValueError(f"Missing SQLite header for {database.name}")
    files = [database]
    for suffix in SIDE:
        path = database.with_name(database.name + suffix)
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f"Invalid SQLite side file for {database.name}")
        if suffix != "-shm" and path.exists():
            files.append(path)
    if start[18:20] == b"\x01\x01" and len(files) == 1:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as src:
            yield src
        return

    # A clean WAL shutdown can remove both side files. A read-only Docker mount
    # cannot recreate them. After a crash the WAL may contain the latest commit.
    # Preserve the journal and WAL, and let SQLite reconstruct the shared index.
    with tempfile.TemporaryDirectory(dir=destination, prefix=".recovery-") as work:
        for path in files:
            replica = Path(work) / path.name
            shutil.copyfile(path, replica)
            if checksum(replica) != checksum(path):
                raise ValueError(f"Stopped database changed during recovery of {database.name}")
        with closing(sqlite3.connect(Path(work) / database.name)) as src:
            yield src


def copy_store(root, destination, database=None, only=None):
    """Copy a store. `database` goes through the SQLite backup API; `only` limits files."""
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"Store unavailable: {root.name}")
    destination.mkdir()
    if database:
        legacy = root / database
        if not legacy.is_file() or legacy.is_symlink():
            raise ValueError(f"Missing database: {database}")
        with (
            offline_source(legacy, destination) as src,
            closing(sqlite3.connect(destination / database)) as dst,
        ):
            src.backup(dst)
            # The backup carries the source's journal mode. A WAL copy would grow
            # -wal and -shm files on any later open, even a read-only one.
            mode = dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
            if dst.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError(f"SQLite integrity check failed for {database}")
        # Closed. Checksums are taken below, from the file as it now stands.
        start = header(destination / database)
        if mode != "delete" or (
            start and (start[:16] != MAGIC or start[18:20] != b"\x01\x01")
        ):
            raise ValueError(f"Could not store {database} as one self-contained file")
        for side in SIDE:
            # Some SQLite builds keep an empty -wal or a -shm after the last close.
            extra = destination / (database + side)
            if extra.exists():
                if side != "-shm" and extra.stat().st_size:
                    raise ValueError(f"Unfinished write beside the copy of {database}")
                extra.unlink()
    skip = {database, *(database + side for side in SIDE)} if database else set()
    for entry in store_entries(root):
        rel = entry.relative_to(root)
        if str(rel) in skip:
            continue
        if entry.is_dir():
            (destination / rel).mkdir(exist_ok=True)
        elif entry.is_file():
            if only is None or str(rel) in only:
                copied = destination / rel
                shutil.copyfile(entry, copied)
                if checksum(copied) != checksum(entry):
                    raise ValueError(f"Store changed or copy failed in {destination.name}")
        else:
            raise ValueError("Unsupported special file in snapshot")
    return {
        str(p.relative_to(destination)): checksum(p)
        for p in store_entries(destination)
        if p.is_file()
    }


def verify(snapshot):
    """Return the manifest's stores and, per store, the SQLite side files left beside them."""
    if snapshot.is_symlink() or (snapshot / "manifest.json").is_symlink():
        raise ValueError("Unexpected symlink in snapshot")
    manifest = json.loads((snapshot / "manifest.json").read_text())
    stores = manifest["stores"]
    layouts = {1: set(DATABASES), 2: set(NATIVE_STORES)}
    required = layouts.get(manifest.get("version"))
    if manifest.get("version") == 2 and isinstance(stores, dict) and not OLD_KB & set(stores):
        required = required - OLD_KB
    if (not required or not isinstance(stores, dict)
            or not required <= set(stores) <= required | {"external"}
            or any(database not in stores[name] for name, database in DATABASES.items() if name in required)):
        raise ValueError("Unexpected snapshot layout")
    if any((snapshot / name).exists() for name in OLD_KB - set(stores)):
        raise ValueError("The snapshot holds a store that its manifest does not list")
    tolerated = {}
    for store, expected in stores.items():
        folder = snapshot / store
        if not folder.is_dir() or not isinstance(expected, dict):
            raise ValueError(f"Missing snapshot store {store}")
        if folder.is_symlink():
            raise ValueError("Unexpected symlink in snapshot")
        present = {str(p.relative_to(folder)): p for p in store_entries(folder) if p.is_file()}
        for name in sorted(set(present) - set(expected)):
            # Opening a snapshot database can leave these beside it. Nothing else may appear.
            base = next((name[: -len(x)] for x in SIDE if name.endswith(x)), None)
            if base not in present or base not in expected:
                raise ValueError(f"Unexpected file in snapshot store {store}: {name}")
            if header(present[base])[:16] != MAGIC:
                raise ValueError(f"Unexpected file in snapshot store {store}: {name}")
            if not name.endswith("-shm") and present[name].stat().st_size:
                raise ValueError(
                    f"The snapshot database {store}/{base} was written to after the "
                    f"snapshot: {name} is not empty"
                )
            tolerated.setdefault(store, []).append(name)
        for name, digest in expected.items():
            if name not in present or checksum(present[name]) != digest:
                raise ValueError(f"Snapshot checksum mismatch in {store}: {name}")
    return stores, tolerated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    ops = parser.add_subparsers(dest="op", required=True)
    backup = ops.add_parser("backup", help="Stop all writers before backing up school data")
    source = backup.add_mutually_exclusive_group(required=True)
    source.add_argument("--lamb", type=Path, help="Pre-native LAMB directory, requires --webui")
    source.add_argument("--native-root", type=Path,
                        help="Directory holding the stopped stores: " + ", ".join(NATIVE_STORES))
    backup.add_argument("--without-old-kb", action="store_true",
                        help="This school never had the old KB Server, so it has no kb-data and kb-static.")
    backup.add_argument("--check-prefix", help="Before a native deployment, check the copied activity references.")
    backup.add_argument("--webui", type=Path, help="Pre-native WebUI directory")
    backup.add_argument(
        "--external",
        type=Path,
        help="Directory containing an offline copy of externally stored objects",
    )
    backup.add_argument("destination", type=Path)
    for name in ("verify", "restore"):
        sub = ops.add_parser(name)
        sub.add_argument("snapshot", type=Path)
        if name == "restore":
            sub.add_argument("destination", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    if args.op == "verify":
        stores, side = verify(args.snapshot)
    else:
        manifest, side = ({}, {}) if args.op == "backup" else verify(args.snapshot)
        if args.op == "restore":
            roots = {name: args.snapshot / name for name in manifest}
        else:
            if bool(args.lamb) != bool(args.webui):
                parser.error("Use --lamb and --webui together, or --native-root alone")
            if args.check_prefix is not None and not args.native_root:
                parser.error("--check-prefix only applies to native deployment")
            if args.native_root:
                left_out = OLD_KB if args.without_old_kb else set()
                if any((args.native_root / name).exists() for name in left_out):
                    parser.error("This school has data of the old KB Server. Leave out --without-old-kb")
                roots = {name: args.native_root / name for name in NATIVE_STORES if name not in left_out}
            else:
                roots = {"lamb": args.lamb, "webui": args.webui}
            if args.external:
                roots["external"] = args.external
        out = args.destination.resolve()
        if any(
            out == folder.resolve() or folder.resolve() in out.parents
            for folder in roots.values()
        ):
            parser.error("Choose a destination outside the source stores")
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
        stores = {
            name: (
                copy_store(folder, out / name, DATABASES.get(name))
                if args.op == "backup"
                else copy_store(folder, out / name, only=set(manifest[name]))
            )
            for name, folder in roots.items()
        }
        if args.op == "backup":
            (out / "manifest.json").write_text(
                json.dumps({"version": 2 if args.native_root else 1, "stores": stores}, sort_keys=True, indent=2)
            )
            verify(out)
            if args.check_prefix is not None:
                # The offline copy must remain usable for recovery even if this
                # release cannot carry its assessment links forward.
                sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
                from lamb.assessment_upgrade import AssessmentSchemaError, preflight
                uri = (out / "lamb" / DATABASES["lamb"]).as_uri() + "?mode=ro&immutable=1"
                try:
                    with closing(sqlite3.connect(uri, uri=True)) as copy:
                        preflight(copy, args.check_prefix)
                except (AssessmentSchemaError, sqlite3.Error) as exc:
                    reason = str(exc) if isinstance(exc, AssessmentSchemaError) else "Check the assessment schema."
                    parser.error(f"Verified the backup at {out} but cannot upgrade this school. {reason}")
        elif stores != verify(args.snapshot)[0]:
            raise ValueError("Restored file checksums differ from the snapshot")
    for store, names in sorted(side.items()):
        print(
            f"note: {store} holds SQLite side files ({', '.join(names)}) left by opening "
            "the snapshot database. They hold no changes, are not part of the snapshot "
            "and are never restored.",
            file=sys.stderr,
        )
    print(
        json.dumps(
            {store: len(hashes) for store, hashes in stores.items()}, sort_keys=True
        )
    )


if __name__ == "__main__":
    main()
