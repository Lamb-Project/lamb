"""Explicit KB chunking, pinned in import reviews and reused on refresh."""
import click

SPLITTERS = ('RecursiveCharacterTextSplitter', 'CharacterTextSplitter', 'TokenTextSplitter')
DEFAULTS = {'chunk_size': 1000, 'chunk_overlap': 100, 'splitter_type': SPLITTERS[0]}


# Counts are measured again after conversion. These ranges protect the splitters themselves.
RANGES = {'characters': (256, 8192), 'tokens': (128, 4096)}


def options():
    return [click.Option(['--chunk-size'], type=click.IntRange(min=1), help='Chunk size in characters (256-8192) or TokenTextSplitter tokens (128-4096).'),
            click.Option(['--chunk-overlap'], type=click.IntRange(min=0), help='Overlap in the same units, at most half the chunk size.'),
            click.Option(['--splitter-type'], type=click.Choice(SPLITTERS), help='KB text splitter. Defaults to recursive character splitting.')]


def configuration(params, *, single_file=False, previous=None):
    overrides = {k: params[k] for k in DEFAULTS if params.get(k) is not None}
    if single_file:
        if overrides:
            raise ValueError('Chunking options apply only to KB imports; single-file grounding keeps the full document')
        return None
    result = {**DEFAULTS, **{k: v for k, v in (previous or {}).items() if k in DEFAULTS}, **overrides}
    if (type(result['chunk_size']) is not int or result['chunk_size'] < 1 or
            type(result['chunk_overlap']) is not int or not 0 <= result['chunk_overlap'] < result['chunk_size']):
        raise ValueError('Use a positive --chunk-size and 0 <= --chunk-overlap < chunk size')
    if result['splitter_type'] not in SPLITTERS:
        raise ValueError('Unsupported --splitter-type')
    units = 'tokens' if result['splitter_type'] == 'TokenTextSplitter' else 'characters'
    low, high = RANGES[units]
    if not low <= result['chunk_size'] <= high:
        raise ValueError(f'Use --chunk-size between {low} and {high} {units} for this splitter')
    if 2 * result['chunk_overlap'] > result['chunk_size']:
        raise ValueError(f'Reduce --chunk-overlap to at most {result["chunk_size"] // 2} {units} (half the chunk size)')
    return dict(result, units=units)
