"""What each RAG configuration needs before an assistant can work (#335).

Applies to the standard simple_augment prompt processor, which inserts the retrieved text only
where {context} appears and the student's message only where {user_input} appears. An empty
template is valid without RAG: the message then passes unchanged. Custom prompt processors
define their own template rules and are not checked here.
"""
import json

KB_RAG = frozenset({'simple_rag', 'context_aware_rag', 'hierarchical_rag'})
CONTEXT_RAG = KB_RAG | {'single_file_rag', 'rubric_rag'}
# They answer for the assistants that already use them. LAMB 1.2 removes them (#665).
OLD_RAG = frozenset({'simple_rag', 'hierarchical_rag', 'single_file_rag'})
NAMES = {'simple_rag': 'Simple RAG', 'context_aware_rag': 'Context-aware RAG', 'hierarchical_rag': 'Hierarchical RAG',
         'single_file_rag': 'Single file RAG', 'rubric_rag': 'Rubric RAG'}


def parsed_metadata(raw):
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw) if isinstance(raw, str) and raw.strip() else {}
    except (json.JSONDecodeError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def rule_inputs(metadata, prompt_template, rag_collections):
    """The values the rules depend on; an update is checked only when these change."""
    meta = parsed_metadata(metadata)
    return (meta.get('prompt_processor') or 'simple_augment', meta.get('rag_processor') or 'no_rag', prompt_template or '',
            (rag_collections or '').strip(), str(meta.get('rubric_id') or ''))


def old_material(metadata, rag_collections):
    """Why this configuration cannot be saved: it searches material of an earlier LAMB (#665).
    The assistants that already have it keep answering. They change after moving, or when that material is taken out."""
    rag = rule_inputs(metadata, '', '')[1]
    old_bases = any(entry.strip().isdigit() for entry in (rag_collections or '').split(','))
    if rag not in OLD_RAG and not (rag == 'context_aware_rag' and old_bases):
        return []
    return ["This assistant uses material of an earlier LAMB: a single file, a Knowledge Base of the old KB Server or an "
            "earlier RAG processor. It keeps answering, but it cannot be saved this way. Copy its material to a new Knowledge "
            "Base first, or choose new Knowledge Bases with context_aware_rag."]


RUBRIC_TEMPLATE = '{user_input}'


def config_errors(metadata, prompt_template, rag_collections, saved_template=None):
    """Human-readable problems with this configuration; empty when it can work.
    `saved_template` is the template a rubric assistant already had: one written the earlier way, with the
    rubric at {context}, is accepted for as long as it is not changed (#577)."""
    processor, rag, template, collections, rubric = rule_inputs(metadata, prompt_template, rag_collections)
    if processor != 'simple_augment':
        return []
    errors = []
    if rag == 'no_rag':
        if template.strip() and '{user_input}' not in template:
            errors.append("The prompt template needs {user_input}, where the student's message goes "
                          "(or leave the template empty).")
        return errors
    if rag not in CONTEXT_RAG:
        return errors
    if rag == 'rubric_rag':
        earlier = saved_template is not None and template == saved_template and '{context}' in template and '{user_input}' in template
        if template.strip() not in ('', RUBRIC_TEMPLATE) and not earlier:
            errors.append("A rubric assistant's prompt template is {user_input} and nothing else: LAMB adds the rubric at the "
                          "end of the system prompt. Put the assignment and every other instruction in the system prompt.")
        if not rubric:
            errors.append("Rubric RAG needs a rubric.")
        return errors
    name = NAMES[rag]
    if '{user_input}' not in template:
        errors.append(f"{name} needs {{user_input}} in the prompt template, where the student's message goes.")
    if '{context}' not in template:
        errors.append(f"{name} needs {{context}} in the prompt template, where the retrieved content goes.")
    if rag in KB_RAG and not collections:
        errors.append(f"{name} needs at least one knowledge base.")
    return errors
