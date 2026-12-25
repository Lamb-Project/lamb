"""Pack 2.1 beta corrections for guidance that the 2 December 2026 JAP campaign showed LEGATUS following wrongly.

DEMO-07: a test failed because the needed chunk ranked 4th with top-k 3; LEGATUS switched to context-aware retrieval,
which cannot change a single question. GDE11: any mention of knowledge bases loaded the knowledge-base guide, so
LEGATUS never said it worked without a guide. ANA-09: the report save command broke on a straight apostrophe.
ANA-07: LEGATUS put the report save inside a plan, which the engine refuses."""
import json
import re

from lamb.aac.liteshell.shell import prepare_command
from lamb.aac.pack_loader import installed_lines, load_pack
from lamb.aac.skill_routing import select_workflow

BETA = load_pack(version=installed_lines()['beta'])
STABLE = load_pack(version='2.0')
CREATOR = {'context': {}, 'brief': {'layers': ['creator']}}


def text(pack, name):
    """Pack text with line breaks folded, so that assertions do not depend on wrapping."""
    return ' '.join(pack.text(name).split())


def test_missed_retrieval_is_fixed_by_reach_not_by_another_processor():
    create = text(BETA, 'skills/create_assistant.md')
    assert '--rag-top-k 5' in create and '--rag-top-k 3' not in create
    assert 'Top-k 5 suits a small course knowledge base' in create
    improve = text(BETA, 'skills/improve_assistant.md')
    assert 'the fix is retrieval reach, not another processor' in improve
    assert 'lamb kb query KB_ID "the same question" --top-k 10' in improve
    assert 'context_aware_rag rewrites only follow-up questions' in improve
    assert 'different RAG strategy' not in text(BETA, 'skills/test_and_evaluate.md')
    grounding = text(BETA, 'methodology/design-grounding.md')
    assert 'More top-k is an experiment' not in grounding
    assert 'the remedy is retrieval reach, not another processor' in grounding
    assert 'only when the organization has a small fast model' in grounding
    persona = text(BETA, 'persona.md')
    assert 'raising top-k is a fix to verify by rerunning the same test' in persona
    assert 'top-k is an experiment' not in persona


def test_a_comparison_that_mentions_knowledge_bases_loads_no_guide():
    wording = 'compare my assistants and their knowledge bases'
    # The cause in pack 2.0: the mention alone selected the knowledge-base guide.
    assert select_workflow(wording, CREATOR, STABLE)[0] == 'manage-knowledge-base'
    for message in [wording, 'Compare my assistants and the knowledge bases they use',
                    'Which of my assistants use a knowledge base?',
                    'Compara mis asistentes y sus bases de conocimiento',
                    'Compara els meus assistents i les seves bases de coneixement',
                    'List my assistants and the knowledge bases they use',
                    'Check which of my assistants have a knowledge base',
                    'Muestra mis asistentes y sus bases de conocimiento',
                    'Llista els meus assistents i les seves bases de coneixement']:
        assert select_workflow(message, CREATOR, BETA) is None, message


def test_knowledge_base_creation_and_management_still_load_the_guide():
    for message in ['Create a KB', 'Check KB 14', 'Create a knowledge base for my course',
                    'Upload this file to my knowledge base', 'Search my knowledge base for attendance',
                    'What is the ingestion status of KB 12', 'Crea una base de conocimiento',
                    'Sube el PDF a la base de conocimiento', 'Consulta la base de coneixement',
                    'Make me a knowledge base for my course', 'I need a knowledge base for my course',
                    'Is my knowledge base ready?', 'List my knowledge bases', "What's in my knowledge base?",
                    'Haz una base de conocimiento con mis apuntes', 'Necesito una base de conocimiento para mi curso',
                    '¿Está lista mi base de conocimiento?', 'Lista mis bases de conocimiento',
                    '¿Qué hay en mi base de conocimiento?',
                    'Fes una base de coneixement amb els meus apunts', 'Necessito una base de coneixement per al meu curs',
                    'La meva base de coneixement està llesta?', 'Llista les meves bases de coneixement',
                    'Què hi ha a la meva base de coneixement?']:
        selected = select_workflow(message, CREATOR, BETA)
        assert selected and selected[0] == 'manage-knowledge-base', message


def test_compass_says_when_no_loaded_guide_describes_the_task():
    compass = text(BETA, 'compass.md')
    assert 'When no guide you have loaded describes this task, say so in one sentence before the answer' in compass
    assert 'does not describe the task' in compass
    assert 'Tell the user in one sentence that you worked without a guide' not in compass


def test_report_save_example_survives_an_apostrophe():
    skill = BETA.text('skills/inspect_activity.md')
    folded = ' '.join(skill.split())
    assert 'all on one line, and nothing follows the closing quote' in folded
    assert 'write ’ instead' in folded
    assert 'never resend an unchanged command' in folded
    examples = [line for block in re.findall(r'```aac-command\n(.*?)```', skill, re.S)
                for line in block.splitlines() if line.startswith('lamb report save')]
    assert len(examples) == 1
    key, args, kwargs, _ = prepare_command(examples[0])
    assert key == 'report.save' and args == []
    payload = json.loads(kwargs['json'])
    assert '\n\n' in payload['content'] and '’' in payload['content'] and "'" not in payload['content']
    assert payload['reviewed_labels'] == ['Conversation 1', 'Conversation 2']


def test_report_save_is_never_taught_as_a_plan_step():
    assert '`report save` is never a plan step' in text(BETA, 'skills/inspect_activity.md')
    assert 'The report itself is never a step: save it after lamb plan execute' in text(BETA, 'persona.md')
    for path in BETA.skills_dir.glob('*.md'):
        assert not re.search(r'"operation":\s*"(lamb )?report save"', path.read_text()), path.name
