"""Read untrusted PDF and DOCX attachments in a short-lived interpreter.

Run this module as a file, with isolated imports and no application settings in
the environment. The child receives only a format, a character limit and bytes.
"""
import io
import os
import subprocess
import sys
import threading
from pathlib import Path

MAX_INPUT = 50 * 1024 * 1024
MAX_EXPANDED = 64 * 1024 * 1024
MAX_MEMBERS = 4096
MAX_CHARS = 100_001
TIMEOUT = 15
_WORKERS = threading.BoundedSemaphore(2)


class ReaderUnavailable(RuntimeError):
    """The reader had no available worker or failed to finish in time."""


def extract(kind, content, limit):
    if (kind not in ("pdf", "docx") or not content or len(content) > MAX_INPUT
            or type(limit) is not int or not 1 <= limit <= MAX_CHARS):
        return ""
    if not _WORKERS.acquire(timeout=TIMEOUT):
        raise ReaderUnavailable()
    try:
        # Keep interpreter dependencies. Do not copy model keys, user settings or search paths.
        environment = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
        run = subprocess.run(
            [sys.executable, "-I", "-B", str(Path(__file__).resolve()), kind, str(limit)],
            input=content, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=environment, timeout=TIMEOUT, check=False,
        )
        return run.stdout.decode("utf-8")[:limit] if run.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        raise ReaderUnavailable() from None
    except (UnicodeError, subprocess.SubprocessError):
        return ""
    finally:
        _WORKERS.release()


def _restrict():
    # LAMB's server images run Linux. The wall-clock and output limits apply on every host.
    if sys.platform.startswith("linux"):
        import resource

        for what, cap in ((resource.RLIMIT_AS, 512 * 1024 * 1024), (resource.RLIMIT_CPU, 10),
                          (resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, 0)):
            soft, hard = resource.getrlimit(what)
            bound = min(n for n in (soft, hard, cap) if n != resource.RLIM_INFINITY)
            resource.setrlimit(what, (bound, bound))


def _parts(kind, stream):
    if kind == "pdf":
        from pypdf import PdfReader

        reader = PdfReader(stream)
        if not reader.is_encrypted:
            for page in reader.pages:
                yield page.extract_text() or ""
    elif kind == "docx":
        import zipfile
        import docx

        with zipfile.ZipFile(stream) as archive:
            items = archive.infolist()
            if len(items) > MAX_MEMBERS or sum(i.file_size for i in items) > MAX_EXPANDED:
                return
            if any(i.flag_bits & 1 for i in items):
                return
        stream.seek(0)
        document = docx.Document(stream)
        for paragraph in document.paragraphs:
            yield paragraph.text
        for table in document.tables:
            for row in table.rows:
                for cell in row.cells:
                    yield cell.text


def _read(kind, limit):
    _restrict()
    stream = io.BytesIO(sys.stdin.buffer.read(MAX_INPUT + 1))
    if stream.getbuffer().nbytes > MAX_INPUT or not 1 <= limit <= MAX_CHARS:
        return
    pieces, remaining = [], limit
    for part in _parts(kind, stream):
        value = part.strip()
        if not value:
            continue
        if pieces:
            value = "\n" + value
        pieces.append(value[:remaining])
        remaining -= len(value)
        if remaining <= 0:
            break
    sys.stdout.buffer.write("".join(pieces).encode("utf-8", errors="replace"))


if __name__ == "__main__":
    try:
        _read(sys.argv[1], int(sys.argv[2]))
    except Exception:
        # Never pass parser diagnostics or document text to application logs.
        sys.exit(1)
