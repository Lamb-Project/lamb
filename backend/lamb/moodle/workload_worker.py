"""Offline Moodle preflight, invoked in a bounded child with only the source on stdin."""
import contextlib
import json
from io import BytesIO
import sys


def restrict():
    if sys.platform == 'linux':
        import resource
        for key, limit in ((resource.RLIMIT_CPU, 20), (resource.RLIMIT_AS, 1536 * 1024**2),
                           (resource.RLIMIT_FSIZE, 16 * 1024**2), (resource.RLIMIT_CORE, 0)):
            hard = resource.getrlimit(key)[1]
            limit = limit if hard == resource.RLIM_INFINITY else min(limit, hard)
            resource.setrlimit(key, (limit, limit))

    def local_only(event, args):
        if event in ('socket.connect', 'socket.getaddrinfo', 'subprocess.Popen', 'os.system'):
            raise PermissionError('Local processing only')

    sys.addaudithook(local_only)


def measure(settings):
    # Caller validates size and extension. Never use a filename, path or URL from a document.
    raw = sys.stdin.buffer.read(settings['max_bytes'] + 1)
    if len(raw) > settings['max_bytes']:
        return {'error': 'converted_size'}
    if settings['convert']:
        # The upload format is already constrained. Select only its local converter.
        # Avoid auto-detection starting a second model and its own thread pool.
        from markitdown import StreamInfo
        from markitdown import converters
        types = {'.csv': converters.CsvConverter, '.docx': converters.DocxConverter,
                 '.xlsx': converters.XlsxConverter, '.pdf': converters.PdfConverter,
                 '.epub': converters.EpubConverter, '.pptx': converters.PptxConverter,
                 '.html': converters.HtmlConverter}
        suffix = settings['suffix']
        info = StreamInfo(extension=suffix, filename='input' + suffix)
        text = types[suffix]().convert(BytesIO(raw), info).text_content
    else:
        text = raw.decode('utf-8').replace('\r\n', '\n').replace('\r', '\n')
    size = len(text.encode('utf-8'))
    if size > settings['max_bytes']:
        return {'error': 'converted_size'}
    if not text.strip():
        return {'error': 'empty'}

    from langchain_text_splitters import CharacterTextSplitter, RecursiveCharacterTextSplitter, TokenTextSplitter
    splitters = {cls.__name__: cls for cls in
                 (CharacterTextSplitter, RecursiveCharacterTextSplitter, TokenTextSplitter)}
    kind = settings['splitter_type']
    try:
        splitter = splitters[kind](chunk_size=settings['chunk_size'], chunk_overlap=settings['chunk_overlap'])
    except Exception:
        if kind == 'TokenTextSplitter':
            return {'error': 'tokenizer'}
        raise
    chunks = splitter.split_text(text)
    if kind == 'CharacterTextSplitter' and any(len(c) > settings['chunk_size'] for c in chunks):
        return {'error': 'paragraph'}
    return {'converted_bytes': size, 'passages': len(chunks),
            'embedding_bytes': sum(len(c.encode('utf-8')) for c in chunks)}


if __name__ == '__main__':
    restrict()
    # Third-party conversion output (including document text) never enters the response.
    try:
        with contextlib.redirect_stdout(sys.stderr):
            result = measure(json.loads(sys.argv[1]))
    except Exception:
        result = {'error': 'conversion'}
    print(json.dumps(result))
