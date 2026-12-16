"""Create, verify or restore offline native-chat upgrade snapshots to a new directory."""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys

DATABASES = {"lamb": "lamb_v4.db", "webui": "webui.db"}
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


def copy_store(root, destination, database=None, only=None):
    """Copy a store. `database` goes through the SQLite backup API; `only` limits files."""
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
            if only is None or str(rel) in only:
                shutil.copyfile(entry, destination / rel)
        else:
            raise ValueError("Unsupported special file in snapshot")
    return {
        str(p.relative_to(destination)): checksum(p)
        for p in destination.rglob("*")
        if p.is_file()
    }


def verify(snapshot):
    """Return the manifest's stores and, per store, the SQLite side files left beside them."""
    manifest = json.loads((snapshot / "manifest.json").read_text())
    stores = manifest["stores"]
    if manifest.get("version") != 1 or not set(DATABASES) <= set(stores) <= set(
        DATABASES
    ) | {"external"}:
        raise ValueError("Unexpected snapshot layout")
    tolerated = {}
    for store, expected in stores.items():
        folder = snapshot / store
        paths = list(folder.rglob("*"))
        if folder.is_symlink() or any(p.is_symlink() for p in paths):
            raise ValueError("Unexpected symlink in snapshot")
        present = {str(p.relative_to(folder)): p for p in paths if p.is_file()}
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
        stores, side = verify(args.snapshot)
    else:
        manifest, side = ({}, {}) if args.op == "backup" else verify(args.snapshot)
        roots = (
            {
                "lamb": args.lamb,
                "webui": args.webui,
                **({"external": args.external} if args.external else {}),
            }
            if args.op == "backup"
            else {name: args.snapshot / name for name in manifest}
        )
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
                json.dumps({"version": 1, "stores": stores}, sort_keys=True, indent=2)
            )
            verify(out)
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
