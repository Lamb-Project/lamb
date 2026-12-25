"""Each RAG configuration states what it needs (#335)."""
import json

from lamb.services.assistant_config_rules import config_errors, old_material, rule_inputs

FULL = 'Context: {context}\n\nUser: {user_input}'


def meta(rag, **extra):
    return json.dumps({'prompt_processor': 'simple_augment', 'connector': 'openai', 'llm': 'm', 'rag_processor': rag, **extra})


def test_no_rag_needs_user_input_or_an_empty_template_and_never_context():
    assert config_errors(meta('no_rag'), '', '') == []
    assert config_errors(meta('no_rag'), 'Answer briefly: {user_input}', '') == []
    assert config_errors(meta('no_rag'), FULL, '') == []
    assert '{user_input}' in config_errors(meta('no_rag'), 'Be kind.', '')[0]


def test_knowledge_base_rags_need_both_placeholders_and_a_knowledge_base():
    for rag in ('simple_rag', 'context_aware_rag', 'hierarchical_rag'):
        assert config_errors(meta(rag), FULL, '3,4') == []
        errors = config_errors(meta(rag), '', '')
        assert len(errors) == 3 and any('{context}' in e for e in errors) and any('knowledge base' in e for e in errors)
        assert [e for e in config_errors(meta(rag), 'User: {user_input}', '3') if '{context}' in e]


def test_single_file_and_rubric_rags_need_their_source():
    assert config_errors(meta('rubric_rag'), '{user_input}', '') == ['Rubric RAG needs a rubric.']


def test_a_rubric_assistant_has_the_input_as_its_only_template():
    """Issue 577: the rubric goes at the end of the system prompt, so the template is {user_input} and nothing else."""
    rubric = meta('rubric_rag', rubric_id='7')
    assert config_errors(rubric, '{user_input}', '') == [] and config_errors(rubric, '', '') == []
    for template in (FULL, 'Grade this: {user_input}', '{context}'):
        errors = config_errors(rubric, template, '')
        assert len(errors) == 1 and 'system prompt' in errors[0], template
    # An assistant saved the earlier way keeps its template for as long as it is not changed.
    assert config_errors(rubric, FULL, '', saved_template=FULL) == []
    assert config_errors(meta('rubric_rag', rubric_id='8'), FULL, '', saved_template=FULL) == [], 'another rubric, same template'
    assert config_errors(rubric, FULL + ' Be kind.', '', saved_template=FULL), 'a changed template follows the new rule'
    assert config_errors(rubric, 'Grade: {user_input}', '', saved_template='Grade: {user_input}'), 'only a template with {context} is the earlier way'


def test_custom_prompt_processors_and_unknown_rags_are_not_checked():
    assert config_errors(json.dumps({'prompt_processor': 'custom', 'rag_processor': 'simple_rag'}), '', '') == []
    assert config_errors(meta('future_rag'), '', '') == []


def test_legacy_metadata_defaults_do_not_count_as_a_configuration_change():
    legacy = json.dumps({'rag_processor': 'simple_rag'})
    filled = meta('simple_rag')
    assert rule_inputs(legacy, '', '') == rule_inputs(filled, '', '')
    assert rule_inputs(filled, '', '') != rule_inputs(filled, 'User: {user_input}', '')


def test_material_of_an_earlier_lamb_is_recognized():
    for rag, collections in (('simple_rag', '3'), ('hierarchical_rag', ''), ('single_file_rag', ''),
                             ('context_aware_rag', 'a1b2, 3')):
        assert old_material(meta(rag), collections), rag
    for rag, collections in (('no_rag', ''), ('no_rag', '3'), ('rubric_rag', ''), ('context_aware_rag', ''),
                             ('context_aware_rag', '3f2b8c1e-0000-4000-8000-000000000000')):
        assert not old_material(meta(rag), collections), rag
