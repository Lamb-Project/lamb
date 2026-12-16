"""Confirm limits approved in LAMB before any embedding is requested."""
import json


def verify(options, content, chunks=None):
    if 'moodle_workload' not in options:
        return
    planned = options['moodle_workload']
    if isinstance(planned, str):
        planned = json.loads(planned)
    limits = {'converted_bytes': 10 * 1024**2, 'passages': 10_000, 'embedding_bytes': 40 * 1024**2}
    if not isinstance(planned, dict) or any(type(planned.get(k)) is not int or
                                            not 0 < planned[k] <= v for k, v in limits.items()):
        raise ValueError('Invalid Moodle workload review')
    if chunks is None:
        if len(content.encode('utf-8')) > planned['converted_bytes']:
            raise ValueError('KB conversion exceeds the reviewed Moodle document. Review the import again.')
        return
    if not chunks or len(chunks) > planned['passages'] or sum(len(c.encode('utf-8')) for c in chunks) > planned['embedding_bytes']:
        raise ValueError('KB splitting exceeds the approved Moodle workload. Review the import again.')
