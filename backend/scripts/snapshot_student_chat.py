"""Create, verify or restore offline native-chat upgrade snapshots to a new directory."""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3

DATABASES = {"lamb": "lamb_v4.db", "webui": "webui.db"}


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_store(root, destination, database=None):
    if not root.is_dir():
        raise ValueError(f"Store unavailable: {root.name}")
    destination.mkdir()
    if database:
        legacy = root / database
        if not legacy.is_file() or legacy.is_symlink():
            raise ValueError(f"Missing database: {database}")
        with (
            closing(
                sqlite3.connect(legacy.resolve().as_uri() + "?mode=ro", uri=True)
            ) as src,
            closing(sqlite3.connect(destination / database)) as dst,
        ):
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError(f"SQLite integrity check failed for {database}")
    skip = (
        {
            database,
            str(database) + "-wal",
            str(database) + "-shm",
            str(database) + "-journal",
        }
        if database
        else set()
    )
    for entry in root.rglob("*"):
        rel = entry.relative_to(root)
        if str(rel) in skip:
            continue
        if entry.is_symlink():
            raise ValueError(
                "Mount external storage explicitly before taking an offline snapshot"
            )
        if entry.is_dir():
            (destination / rel).mkdir(exist_ok=True)
        elif entry.is_file():
            shutil.copyfile(entry, destination / rel)
        else:
            raise ValueError("Unsupported special file in snapshot")
    return {
        str(p.relative_to(destination)): checksum(p)
        for p in destination.rglob("*")
        if p.is_file()
    }


def verify(snapshot):
    manifest = json.loads((snapshot / "manifest.json").read_text())
    stores = manifest["stores"]
    if manifest.get("version") != 1 or not set(DATABASES) <= set(stores) <= set(
        DATABASES
    ) | {"external"}:
        raise ValueError("Unexpected snapshot layout")
    for store, expected in stores.items():
        folder = snapshot / store
        paths = list(folder.rglob("*"))
        if folder.is_symlink() or any(p.is_symlink() for p in paths):
            raise ValueError("Unexpected symlink in snapshot")
        actual = {str(p.relative_to(folder)): checksum(p) for p in paths if p.is_file()}
        if actual != expected:
            raise ValueError(f"Snapshot checksum mismatch in {store}")
    return stores


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    ops = parser.add_subparsers(dest="op", required=True)
    backup = ops.add_parser("backup", help="Stop writers in both stores first")
    backup.add_argument("--lamb", type=Path, required=True)
    backup.add_argument("--webui", type=Path, required=True)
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
        stores = verify(args.snapshot)
    else:
        roots = (
            {
                "lamb": args.lamb,
                "webui": args.webui,
                **({"external": args.external} if args.external else {}),
            }
            if args.op == "backup"
            else {name: args.snapshot / name for name in verify(args.snapshot)}
        )
        out = args.destination.resolve()
        if any(
            out == folder.resolve() or folder.resolve() in out.parents
            for folder in roots.values()
        ):
            parser.error("Choose a destination outside the source stores")
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
        stores = {
            name: copy_store(
                folder, out / name, DATABASES.get(name) if args.op == "backup" else None
            )
            for name, folder in roots.items()
        }
        if args.op == "backup":
            (out / "manifest.json").write_text(
                json.dumps({"version": 1, "stores": stores}, sort_keys=True, indent=2)
            )
            verify(out)
        elif stores != verify(args.snapshot):
            raise ValueError("Restored file checksums differ from the snapshot")
    print(
        json.dumps(
            {store: len(hashes) for store, hashes in stores.items()}, sort_keys=True
        )
    )


if __name__ == "__main__":
    main()
