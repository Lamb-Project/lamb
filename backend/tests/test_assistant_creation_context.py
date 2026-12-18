"""New RAG assistants must deliver retrieved context without a hand-written template."""
import json,unittest
from types import SimpleNamespace as N
from creator_interface.assistant_router import prepare_assistant_body
from lamb.completions.pps.simple_augment import prompt_processor

class CreationContext(unittest.TestCase):
    def prepare(self,mode,**extra):
        body,error=prepare_assistant_body({'name':'test','metadata':json.dumps({'rag_processor':mode,'prompt_processor':'simple_augment'}),**extra},{'id':7,'email':'test@example.test'})
        self.assertIsNone(error)
        return body
    def test_default_rag_template_delivers_context_and_question(self):
        for mode in ['simple_rag','single_file_rag','context_aware_rag','hierarchical_rag','rubric_rag']:
            with self.subTest(mode=mode):
                body=self.prepare(mode)
                out=prompt_processor({'messages':[{'role':'user','content':'QUESTION_MARKER'}]},N(**body),{'context':'CONTEXT_MARKER'})
                self.assertIn('CONTEXT_MARKER',out[-1]['content'])
                self.assertIn('QUESTION_MARKER',out[-1]['content'])
    def test_explicit_template_is_preserved(self):
        for template in ['', 'Custom {user_input}', '{context} / {user_input}']:
            self.assertEqual(self.prepare('rubric_rag',prompt_template=template)['prompt_template'],template)
    def test_no_rag_still_passes_original_message(self):
        body=self.prepare('no_rag')
        self.assertEqual(body['prompt_template'],'')
        self.assertEqual(prompt_processor({'messages':[{'role':'user','content':'Original'}]},N(**body))[-1]['content'],'Original')
    def test_blank_template_preserves_the_original_question(self):
        for template in ('', ' ', ' \n\t  ', '\u00a0'):
            with self.subTest(template=template):
                body = self.prepare('no_rag', prompt_template=template, system_prompt='Teach.')
                history = [{'role': 'user', 'content': 'One'}, {'role': 'assistant', 'content': 'Two'}]
                question = {'role': 'user', 'content': '  What does {context} mean?  '}
                out = prompt_processor({'messages': [*history, question]}, N(**body))
                self.assertEqual(out, [{'role': 'system', 'content': 'Teach.'}, *history, question])
                self.assertEqual(body['prompt_template'], template)

    def test_whitespace_around_authored_instructions_is_significant(self):
        body = self.prepare('no_rag', prompt_template='  Compare:\n{user_input}\n  ')
        out = prompt_processor({'messages': [{'role': 'user', 'content': '{user_input}'}]}, N(**body))
        self.assertEqual(out[-1]['content'], '  Compare:\n\n\n{user_input}\n\n\n  ')

    def test_blank_vision_template_keeps_question_and_image_together(self):
        assistant = N(system_prompt='', prompt_template='\n ', metadata='{"capabilities":{"vision":true}}')
        question = {'role': 'user', 'content': [{'type': 'text', 'text': 'What is this?'},
                    {'type': 'image_url', 'image_url': {'url': 'https://example.invalid/diagram'}}]}
        self.assertEqual(prompt_processor({'messages': [question]}, assistant), [question])

    def test_blank_template_for_text_only_tutor_keeps_text_without_the_image(self):
        for template in ('', ' \n '):
            assistant = N(system_prompt='', prompt_template=template, metadata='{"capabilities":{"vision":false}}')
            question = {'role': 'user', 'content': [{'type': 'text', 'text': 'First'},
                        {'type': 'image_url', 'image_url': {'url': 'https://example.invalid/diagram'}},
                        {'type': 'text', 'text': 'Second'}]}
            out = prompt_processor({'messages': [question]}, assistant)
            self.assertEqual(out, [{'role': 'user', 'content': 'First Second'}])
            self.assertEqual(question['content'][1]['type'], 'image_url')

    def test_custom_processor_does_not_receive_assumed_template(self):
        body=self.prepare('simple_rag',metadata={'rag_processor':'simple_rag','prompt_processor':'custom'})
        self.assertEqual(body['prompt_template'],'')

if __name__=='__main__':unittest.main()
