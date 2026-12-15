#!/usr/bin/env python3
"""Compare Svelte diagnostics with a Git revision under the same installed dependencies."""
from __future__ import annotations

import argparse
from collections import Counter
from functools import lru_cache
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RECORD = re.compile(r'^(\d+) (ERROR|WARNING) ("(?:[^"\\]|\\.)*") (\d+):(\d+) (.+)$')
END = re.compile(r'COMPLETED \d+ FILES (\d+) ERRORS (\d+) WARNINGS')


def parse(text, root):
    @lru_cache(maxsize=None)
    def read_lines(path):
        location = root / path
        if location.is_file() and location.resolve().is_relative_to(root.resolve()):
            return location.read_text(encoding="utf-8").splitlines()
        return []

    errors = Counter()
    end = END.search(text)
    if not end:
        raise ValueError("The checker did not finish.")
    for line in text.splitlines():
        match = RECORD.match(line)
        if not match:
            continue
        _, severity, path, _, _, raw = match.groups()
        path = json.loads(path)
        message = json.loads(raw).replace(str(root), "<app>")
        # Including the offending line prevents a removed error from paying for
        # an identical mistake elsewhere in this file. Ignore shifted line numbers.
        lines = read_lines(path)
        line_number = int(match[4])
        source = lines[line_number - 1].strip() if 1 <= line_number <= len(lines) else ""
        errors[(severity, path, source, message)] += 1
    actual = Counter()
    for (severity, *_), count in errors.items():
        actual[severity] += count
    if tuple(map(int, end.groups())) != (actual["ERROR"], actual["WARNING"]):
        raise ValueError("The checker reported diagnostics that could not be parsed.")
    return errors


def collect(app):
    run = lambda cmd: subprocess.run(cmd, cwd=app, text=True, capture_output=True)
    sync = run(["node_modules/.bin/svelte-kit", "sync"])
    if sync.returncode:
        raise RuntimeError(sync.stderr[-1200:])
    result = run(["node_modules/.bin/svelte-check", "--tsconfig", "./jsconfig.json", "--output", "machine"])
    if result.returncode not in (0, 1) or "COMPLETED" not in result.stdout:
        raise RuntimeError(result.stderr[-1200:] or result.stdout[-1200:])
    diagnostics = parse(result.stdout, app)
    if result.returncode and not diagnostics:
        raise ValueError("Checker exited unsuccessfully without reporting a diagnostic.")
    return diagnostics


def reference(base, app, directory):
    archive = subprocess.Popen(["git", "archive", base, "--", "frontend"], cwd=ROOT, stdout=subprocess.PIPE)
    try:
        subprocess.run(["tar", "-x", "-C", directory], stdin=archive.stdout, check=True)
    finally:
        archive.stdout.close()
    if archive.wait():
        raise ValueError("Cannot read the reference frontend.")
    old = directory / "frontend" / app.name
    for folder in old.parent.iterdir():
        deps = app.parent / folder.name / "node_modules"
        if folder.is_dir() and deps.is_dir():
            (folder / "node_modules").symlink_to(deps.resolve(), target_is_directory=True)
    version = Path("src/lib/version.js")
    if (app / version).is_file() and (old / version).parent.is_dir():
        (old / version).write_bytes((app / version).read_bytes())
    return old


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", choices=["svelte-app", "module-chat"])
    parser.add_argument("--base", help="Full commit ID, defaults to the first parent.")
    args = parser.parse_args()
    base = args.base or subprocess.check_output(["git", "rev-parse", "HEAD^"], cwd=ROOT, text=True).strip()
    if not re.fullmatch(r"[a-f0-9]{40}", base):
        parser.error("Use a full commit ID for --base.")
    current = ROOT / "frontend" / args.app
    with tempfile.TemporaryDirectory(prefix="lamb-checks-") as directory:
        before = collect(reference(base, current, Path(directory)))
    after = collect(current)
    new = after - before
    for (severity, path, statement, message), count in new.items():
        print(f"{severity} {path} (x{count})  {statement[:124]}\n  {message[:460]}")
    print(f"{args.app} compared with {base[:8]}  {sum(before.values())} before, {sum(after.values())} now,"
          f" {sum(new.values())} added, {sum((before - after).values())} removed.")
    return int(bool(new))


if __name__ == "__main__":
    sys.exit(main())
