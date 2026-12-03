"""ANA-09: an approved `lamb report save --json '...'` is saved when only the shell quoting around a valid JSON
object is broken, and otherwise the error names the spot to change. The commands below have the shape of the
three failed saves of the 2 December 2026 JAP campaign (activity 09, sessions full-ca-v3, empty-final and
edge-final), with the report text shortened."""
import json

import pytest

from lamb.aac.liteshell.shell import prepare_command
from tests.test_aac_auto_work import agent, proposal, tool

RECEIPT = '11111111-1111-4111-8111-111111111111'


async def approved_analysis():
    """An executed analysis plan whose report save is already approved, and the list the server saves into."""
    a, http, _ = agent()
    old_get, old_post = http.get, http.post
    saved = []
    async def read(path, **kwargs):
        if '/analysis-reports/' in path:
            return {'id': RECEIPT, 'evidence': [{'label': f'Conversation {n}', 'chat_id': f'chat-{n}'} for n in range(1, 9)]}
        return await old_get(path, **kwargs)
    async def write(path, json=None, **kwargs):
        if '/analysis-reports/' in path:
            saved.append(json)
            return {'id': RECEIPT, 'assistant_id': 7, 'title': json['title'], 'content': json['content'], 'created_at': 1,
                    'destination': {'resource': 'assistant', 'id': '7', 'tab': 'analysis'}}
        return await old_post(path, json=json, **kwargs)
    http.get, http.post = read, write
    plan = await a.auto_work.prepare(proposal(steps=[{'id': 'read', 'title': 'Read', 'command': 'lamb assistant get 7'}],
        evaluate=False, report={'title': 'Analysis', 'assistant_id': '7', 'analysis_id': RECEIPT}))
    plan['status'] = 'approved'
    a.auto_work.task['plan'] = plan
    await a.auto_work.execute_plan()
    # These reports declare part of the 8 conversations; the one-time partial-review stop has its own
    # test in test_aac_auto_work.py. Here only the quoting is under test.
    a.auto_work.task['plan']['partial_review_checked'] = True
    return a, saved


def inline(payload, after=''):
    """The command as the pack teaches it: the JSON pasted between single quotes, with no shell escaping."""
    return "lamb report save --json '" + json.dumps(payload, ensure_ascii=False, separators=(',', ':')) + "'" + after


STRAY_BRACE = {'content': '# Auditoria completa d’activitat: 176_prova_carles\n\n## Abast i evidència\n\nS’han revisat '
                          'les 8 converses persistides disponibles.', 'reviewed_labels': ['Conversation 1', 'Conversation 2']}
TWO_APOSTROPHES = {'content': "# Full activity audit: 176_qa557_empty\n\nNo conversation shows the quality of the "
                              "assistant's responses in use.\n\n**Next step:** add a learning scenario that states the "
                              "activity's intended audience, purpose and constraints.", 'reviewed_labels': []}
ONE_APOSTROPHE = {'content': "# Full activity audit: 176_qa557_edge\n\nThis conflicts with the activity's stated focus on "
                             "distinguishing association from causal claims.", 'reviewed_labels': ['Conversation 2']}


@pytest.mark.asyncio
@pytest.mark.parametrize('payload, after, chats', [
    (STRAY_BRACE, '}', ['chat-1', 'chat-2']),       # was "Extra data: line 1 column N" after approval
    (TWO_APOSTROPHES, '', []),                      # was "report.save expects 0..0 positional arguments"
    (ONE_APOSTROPHE, '', ['chat-2']),               # was an unbalanced quotation mark
])
async def test_the_three_failed_jap_saves_are_saved_with_the_exact_report(payload, after, chats):
    a, saved = await approved_analysis()
    result = await a._execute_tool(tool(inline(payload, after)))
    assert result['success'], result
    assert not a.pending_action
    assert saved == [{'title': 'Analysis', 'content': payload['content'], 'reviewed_chat_ids': chats}]


def test_shell_escaped_apostrophes_keep_their_shell_meaning():
    command = """lamb report save --json '{"content":"the activity'\\''s focus"}'"""
    assert json.loads(prepare_command(command)[2]['json']) == {'content': "the activity's focus"}


@pytest.mark.asyncio
@pytest.mark.parametrize('command, words', [
    # An unescaped double quote inside the report text: the error points at it and says how to write it.
    ("""lamb report save --json '{"content":"The assistant said "hello" first."}'""",
     ['not valid JSON', 'at character 33', 'just after `{"content":"The assistant said "`', '\\"']),
    # A real line break inside the report text: the error names it and says to write \n.
    ('lamb report save --json \'{"content":"# Title\nline two","reviewed_labels":[]}\'',
     ['a raw line break inside a JSON string at character 20', 'just after `{"content":"# Title`', 'as \\n']),
    # An unterminated string: json's own message ends in "at", which is not repeated.
    ('lamb report save --json=\'{"content":"Findings.}\'',
     ['Unterminated string starting at character 12 of the value']),
    # A brace inside the quotes is part of the value, so it is not dropped.
    ("""lamb report save --json '{"content":"Findings."}}'""",
     ['followed by extra text from character 24: `}`', 'Remove that text']),
    # Two quoted values are ambiguous; neither is chosen.
    ("""lamb report save --json '{"content":"A"}' '{"content":"B"}'""",
     ['followed by extra text from character 16: `\' \'{"content":"B"}`', 'Remove that text']),
])
async def test_a_save_that_cannot_be_read_names_the_spot_and_saves_nothing(command, words):
    a, saved = await approved_analysis()
    result = await a._execute_tool(tool(command))
    assert not result['success'] and not saved and not a.pending_action
    assert all(word in result['error'] for word in words), result['error']
    assert 'Nothing was saved' in result['error']


@pytest.mark.asyncio
async def test_invalid_json_given_another_way_gets_the_same_precise_error():
    a, saved = await approved_analysis()
    with pytest.raises(ValueError, match='followed by extra text from character 21: ` trailing`'):
        await a.auto_work.handle('report.save', [], {'json': '{"content":"Final."} trailing'})
    assert not saved
