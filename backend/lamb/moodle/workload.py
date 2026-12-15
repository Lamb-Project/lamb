"""Moodle KB admission checks shared by review, confirmation and durable continuation."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import BoundedSemaphore

from .documents import MAX_BYTES, KB_TYPES, CONVERT_TYPES
from .ingestion import configuration

MAX_PASSAGES = 10_000
MAX_EMBEDDING_BYTES = 40 * 1024**2
MAX_INVENTORY = 4096
MAX_MODULES = 100
_workers = BoundedSemaphore(2)


def require_destination(runtime, destination):
    if destination.get('single_file'):
        return
    kid = destination.get('kb_id')
    if kid is None and destination.get('new_kb'):
        return
    owner = runtime.store
    entry = owner.db.get_kb_registry_entry(str(kid)) if kid else None
    if not entry or (entry['organization_id'], entry['owner_user_id']) != (owner.organization_id, owner.owner_id):
        raise PermissionError('Select a knowledge base you own in this organization')


def bounded(rows, maximum=MAX_INVENTORY, label='entries'):
    if not isinstance(rows, (list, tuple)) or len(rows) > maximum:
        raise ValueError(f'Moodle inventory requires at most {maximum} {label}. Split the source into smaller groups.')
    return rows


def _check_limits(counts, byte_limit):
    if counts['converted_bytes'] > byte_limit:
        raise ValueError(f'Converted content exceeds {byte_limit // 1024**2} MiB. Select smaller documents.')
    if counts['passages'] > MAX_PASSAGES or counts['embedding_bytes'] > MAX_EMBEDDING_BYTES:
        raise ValueError(f'Workload is {counts["passages"]} passages and {counts["embedding_bytes"]} embedding bytes. '
                         f'Limit is {MAX_PASSAGES} passages and {MAX_EMBEDDING_BYTES // 1024**2} MiB including overlap. '
                         'Select fewer files, increase --chunk-size or reduce --chunk-overlap.')
    return counts


def measure(download, options):
    suffix = Path(download.filename).suffix.lower()
    if suffix not in KB_TYPES or len(download.content) > MAX_BYTES:
        raise ValueError('Choose a supported Moodle document up to 10 MiB')
    settings = dict(configuration({}, previous=options), max_bytes=MAX_BYTES,
                    suffix=suffix, convert=suffix in CONVERT_TYPES)
    errors = {
        'converted_size': 'Converted document exceeds 10 MiB. Split it before importing.',
        'paragraph': 'A paragraph exceeds --chunk-size. Choose RecursiveCharacterTextSplitter or a larger chunk.',
        'empty': 'No text to index. Choose a document containing text.',
        'tokenizer': 'TokenTextSplitter needs the local GPT-2 vocabulary. Rebuild the image or choose a character splitter.',
    }
    # For short plain documents one non-empty chunk is exact. Use the same universal-newline
    # decoding as simple_ingest. Token splitters always use their own tokenizer.
    if not settings['convert'] and settings['units'] == 'characters':
        try:
            text = download.content.decode('utf-8').replace('\r\n', '\n').replace('\r', '\n')
        except UnicodeDecodeError:
            raise ValueError('Choose UTF-8 text or a supported document format') from None
        if not text.strip():
            raise ValueError(errors['empty'])
        if len(text) <= settings['chunk_size']:
            return {'converted_bytes': len(text.encode()), 'passages': 1,
                    'embedding_bytes': len(text.strip().encode())}
    if not _workers.acquire(timeout=5):
        raise ValueError('Moodle document processing is busy. Review a smaller selection or try later.')
    try:
        with tempfile.TemporaryDirectory(prefix='moodle-review-') as work:
            env = {'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1', 'NUMEXPR_NUM_THREADS': '1',
                   'MALLOC_ARENA_MAX': '2', 'TMPDIR': work, 'HOME': work}
            env['TIKTOKEN_CACHE_DIR'] = os.environ.get('TIKTOKEN_CACHE_DIR',
                                                        os.path.join(tempfile.gettempdir(), 'data-gym-cache'))
            try:
                result = subprocess.run([sys.executable, '-I', '-B', str(Path(__file__).with_name('workload_worker.py').resolve()),
                                         json.dumps(settings)], cwd=work, input=download.content, env=env,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=30)
                counts = json.loads(result.stdout)
            except (OSError, ValueError, subprocess.SubprocessError):
                raise ValueError('Document conversion or splitting exceeded processing limits. Select a smaller file.') from None
    finally:
        _workers.release()
    if counts.get('error'):
        raise ValueError(errors.get(counts['error'], 'Cannot convert or split this document locally. Choose another file or format.'))
    if counts['passages'] < 1:
        raise ValueError(errors['empty'])
    return _check_limits(counts, MAX_BYTES)


def check_batch(children, max_jobs, byte_limit):
    if not 1 <= len(children) <= max_jobs:
        raise ValueError(f'Choose 1 to {max_jobs} documents per import')
    work = [child['review']['workload'] for child in children]
    if sum(c['source_bytes'] for c in work) > byte_limit or sum(c['review']['bytes'] for c in children) > byte_limit:
        raise ValueError(f'Documents exceed {byte_limit // 1024**2} MiB together. Select fewer files or narrow --path.')
    return _check_limits({key: sum(c[key] for c in work) for key in
                          ('jobs', 'source_bytes', 'converted_bytes', 'passages', 'embedding_bytes')}, byte_limit)
