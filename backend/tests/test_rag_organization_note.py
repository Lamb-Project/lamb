"""The capability map says what query-rewriting retrieval does in this organization (JAP DEMO-07).

Without a usable small-fast or default model the rewriting processors query with the last user message,
so switching from simple_rag changes nothing; LEGATUS must see that where it chooses a processor.
"""
import asyncio
import importlib
import inspect
from types import SimpleNamespace as N
from unittest.mock import patch

import pytest

from lamb.aac.brief import capability_map, processor_registry
from lamb.completions.rag import context_aware_rag, hierarchical_rag
from lamb.completions.small_fast_model_helper import rewriting_model

MESSAGES = [{'role': 'user', 'content': 'What attendance does the course require?'}]
REWRITERS = {'context_aware_rag': context_aware_rag, 'hierarchical_rag': hierarchical_rag}
NO_MODEL = (None, {'provider': '', 'model': ''}, {'provider': 'openai', 'model': ''})


def auth(small_fast_model=None, openai=None, default=None):
    setup = {'providers': {'openai': {'enabled': True} if openai is None else openai}}
    if small_fast_model is not None:
        setup['small_fast_model'] = small_fast_model
    if default is not None:
        setup['global_default_model'] = default
    return N(user={'id': 7, 'email': 'teacher@test', 'auth_provider': 'creator'},
             organization={'id': 4, 'name': 'School', 'slug': 'school', 'config': {'setups': {'default': setup}}},
             is_org_admin=False, is_system_admin=False)


def rag_items(organization_auth):
    result = asyncio.run(capability_map(organization_auth))
    return {item['id']: item for item in result['rag_processors']}


def query_used(module, small_fast_model, openai=None, default=None):
    """The query the processor really builds, with the same organization settings the map read."""
    resolver = N(get_small_fast_model_config=lambda: small_fast_model,
                 get_global_default_model_config=lambda: default or {}, organization={'name': 'School'},
                 get_provider_config=lambda provider: openai or {})
    with patch('lamb.completions.small_fast_model_helper.OrganizationConfigResolver', return_value=resolver), \
            patch('lamb.completions.connectors.openai.OrganizationConfigResolver', return_value=resolver):
        return asyncio.run(module._generate_optimal_query(MESSAGES, N(owner='teacher@test')))


@pytest.mark.parametrize('name', sorted(REWRITERS))
def test_without_small_fast_model_the_map_says_it_queries_with_the_last_message(name):
    for setting in NO_MODEL:
        note = rag_items(auth(setting))[name]['in_this_organization']
        assert 'no small-fast model' in note and 'last user message' in note
        assert 'does not change which chunks are retrieved' in note and 'RAG_Top_k' in note
        # The statement matches what the processor does with that same setting.
        assert query_used(REWRITERS[name], setting or {}) == MESSAGES[0]['content']


@pytest.mark.parametrize('name', sorted(REWRITERS))
@pytest.mark.parametrize('openai', [{'enabled': False, 'api_key': 'k'}, {}])
def test_small_fast_model_on_a_disabled_provider_is_reported_as_the_last_message(name, openai):
    setting = {'provider': 'openai', 'model': 'gpt-small'}
    note = rag_items(auth(setting, openai=openai))[name]['in_this_organization']
    assert 'openai/gpt-small' in note and 'not an enabled connector' in note
    assert 'last user message' in note and 'does not change which chunks are retrieved' in note
    assert 'Rewrites the query' not in note
    # The rewrite fails before any network call, so the processor falls back as the note says.
    assert query_used(REWRITERS[name], setting, openai=openai) == MESSAGES[0]['content']


def test_small_fast_model_on_a_provider_without_connector_is_reported_as_the_last_message():
    note = rag_items(auth({'provider': 'google', 'model': 'gemini-small'}))['context_aware_rag']['in_this_organization']
    assert 'google/gemini-small' in note and 'not an enabled connector' in note


@pytest.mark.parametrize('name', sorted(REWRITERS))
def test_with_usable_small_fast_model_the_map_names_it_and_says_it_helps_follow_ups(name):
    note = rag_items(auth({'provider': 'openai', 'model': 'gpt-small'}))[name]['in_this_organization']
    assert 'Rewrites the query' in note and 'openai/gpt-small' in note
    assert 'follow-up' in note and 'first question' in note
    assert 'no small-fast model' not in note and 'not an enabled connector' not in note


@pytest.mark.parametrize('name', sorted(REWRITERS))
@pytest.mark.parametrize('small_fast', NO_MODEL)
def test_without_small_fast_model_the_default_model_rewrites_the_question(name, small_fast, monkeypatch):
    default = {'provider': 'openai', 'model': 'gpt-default'}
    note = rag_items(auth(small_fast, default=default))[name]['in_this_organization']
    assert "organization's default model (openai/gpt-default)" in note and 'follow-up' in note
    asked = []

    async def connect(**options):
        asked.append(options['llm'])
        return {'choices': [{'message': {'content': 'who built the liteshell'}}]}
    monkeypatch.setattr('lamb.completions.connectors.openai.llm_connect', connect)
    assert query_used(REWRITERS[name], small_fast or {}, default=default) == 'who built the liteshell'
    assert asked == ['gpt-default']


def test_the_model_reads_the_whole_last_question_and_may_only_complete_it(monkeypatch):
    long = 'Explain this exercise. ' + 'word ' * 300 + 'THE END'
    asked = []

    async def connect(**options):
        asked.append(options['messages'])
        return {'choices': [{'message': {'content': long}}]}
    monkeypatch.setattr('lamb.completions.connectors.openai.llm_connect', connect)
    conversation = [{'role': 'user', 'content': 'x' * 900}, {'role': 'assistant', 'content': 'y'},
                    {'role': 'user', 'content': [{'type': 'text', 'text': long}]}]
    monkeypatch.setattr(__name__ + '.MESSAGES', conversation)
    assert query_used(context_aware_rag, {'provider': 'openai', 'model': 'small'}) == long
    system, question = (message['content'] for message in asked[0])
    assert system == context_aware_rag.COMPLETE_QUESTION and 'return it exactly as it is' in system
    assert long in question and 'x' * 501 not in question


def test_the_small_fast_model_comes_before_the_default_one():
    fast, default = {'provider': 'openai', 'model': 'small'}, {'provider': 'ollama', 'model': 'large'}
    assert rewriting_model(fast, default) == {**fast, 'role': 'small-fast model'}
    assert rewriting_model({'provider': 'openai', 'model': ''}, default) == {**default, 'role': 'default model'}
    assert rewriting_model(None, None) == {}


def test_hierarchical_note_says_what_differs_from_simple_rag():
    note = rag_items(auth())['hierarchical_rag']['in_this_organization']
    assert 'parent text' in note


def test_every_processor_that_depends_on_the_small_fast_model_carries_a_note():
    dependent = {item['id'] for item in processor_registry()['rag_processors']
                 if 'is_small_fast_model_configured' in inspect.getsource(
                     importlib.import_module(f"lamb.completions.rag.{item['id']}"))}
    assert set(REWRITERS) <= dependent
    items = rag_items(auth())
    for name, item in items.items():
        assert ('in_this_organization' in item) == (name in dependent), name
    assert items['context_aware_rag']['description'] == context_aware_rag.AAC_DESCRIPTION


@pytest.mark.parametrize('language', ['en', 'es', 'ca'])
def test_design_grounding_fixes_a_missed_passage_by_reach_not_by_another_processor(language):
    """DEMO-07: the advice LEGATUS reads (lamb docs read design-grounding) named context-aware retrieval as the
    remedy and more top-k only as an experiment; a passage below the cutoff needs reach."""
    from lamb.aac.documentation import read_topic
    text = read_topic('design-grounding', language)['content']
    assert '--top-k 10' in text and '3' in text and '5' in text
    assert 'experiment' not in text and 'experimento' not in text and 'experiment,' not in text
