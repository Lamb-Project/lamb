"""GDE11 (JAP, 25 November to 2 December 2026): LEGATUS should say in one sentence that it worked
without a guide. The compass says so; the model never did. Pack 2.1 carries UNGUIDED_NOTE, which LAMB
adds to the turn once LEGATUS has read from two groups of resources with no guide loaded."""
import asyncio
import copy
from unittest.mock import Mock

import pytest

from lamb.aac.pack_build import validate_routing
from lamb.aac.pack_loader import load_pack
from tests.test_aac_legacy import agent, message, tool, turn

MARK = '[System: Working without a guide]'


class PackRouting:
    def __init__(self, pack, change):
        self._pack, self._routing = pack, copy.deepcopy(pack.data('routing.yaml'))
        change(self._routing)

    def data(self, relative):
        return self._routing if relative == 'routing.yaml' else self._pack.data(relative)

    def __getattr__(self, name):
        return getattr(self._pack, name)


def beta():
    return load_pack({'pack_line': 'beta', 'pack_dev_mode': True})


def prepared(pack, messages, skill_id=None):
    a, provider, shell = agent(list(messages))
    a.pack = pack
    a.skill_state = {'context': {}, 'skill_id': skill_id, 'brief': {'layers': ['creator'], 'glossary': pack.data('glossary/en.yaml')}}
    a.session_logger = Mock()
    return a, provider


def notes(a):
    return [m for m in a.conversation if m.get('role') == 'user' and str(m.get('content', '')).startswith(MARK)]


def comparison(*extra):
    return [message(tools=[tool('lamb assistant list', ident='c1'), tool('lamb kb list', ident='c2')]), *extra,
            message('No guide covers this comparison, so I worked directly from LAMB commands. I found 3 assistants.')]


@pytest.mark.parametrize('streaming', [False, True])
def test_reads_from_two_groups_without_a_guide_bring_the_note_before_the_answer(streaming):
    pack = beta()
    assert pack.data('routing.yaml')['UNGUIDED_NOTE']
    a, provider = prepared(pack, comparison())
    asyncio.run(turn(a, streaming, 'Compare my assistants and their knowledge bases'))
    assert len(notes(a)) == 1
    last_request = provider.calls[-1]['messages']
    position = next(i for i, m in enumerate(last_request) if str(m.get('content', '')).startswith(MARK))
    assert all(m.get('role') != 'tool' for m in last_request[position + 1:]), 'the note follows the results'
    assert pack.data('routing.yaml')['UNGUIDED_NOTE'] in last_request[position]['content']


def test_the_note_comes_once_per_turn():
    a, _ = prepared(beta(), comparison(message(tools=[tool('lamb kb list', ident='c3'), tool('lamb assistant get 7', ident='c4')])))
    asyncio.run(turn(a, False))
    assert len(notes(a)) == 1


def test_one_group_of_reads_brings_no_note():
    a, _ = prepared(beta(), [message(tools=[tool('lamb assistant list', ident='c1'), tool('lamb assistant get 7', ident='c2')]),
                             message('Three assistants.')])
    asyncio.run(turn(a, False))
    assert notes(a) == []


def test_a_loaded_guide_brings_no_note():
    a, _ = prepared(beta(), comparison(), skill_id='manage-knowledge-base')
    asyncio.run(turn(a, False))
    assert notes(a) == []


def test_a_pack_without_the_note_is_unchanged():
    pack = PackRouting(beta(), lambda routing: routing.pop('UNGUIDED_NOTE'))
    a, _ = prepared(pack, comparison())
    asyncio.run(turn(a, False))
    assert notes(a) == []
    assert 'UNGUIDED_NOTE' not in load_pack(version='2.0').data('routing.yaml'), 'frozen releases keep their behaviour'


def test_an_empty_note_is_refused_when_the_pack_is_built():
    with pytest.raises(ValueError, match='UNGUIDED_NOTE'):
        validate_routing(PackRouting(beta(), lambda routing: routing.update(UNGUIDED_NOTE=' ')))
    validate_routing(beta())
