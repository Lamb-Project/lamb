"""A reply that announces a step without taking it gets one follow-up to act or say what blocks it."""
import unittest

from lamb.aac.language import announces_unfinished_work
from lamb.moodle.course_structure import inventory
from tests.test_aac_legacy import agent, message, tool, turn
from tests.test_result_previews_and_subsections import course


def test_detects_announced_work_in_four_languages():
    for text in ('Para preparar la importación necesito las referencias. Voy a continuar con esa comprobación.',
                 'Ahora solo tengo los recursos. Obtendré las referencias de cada PDF.',
                 "I only have the resource ids. I'll now fetch the file references.",
                 'The plan command was malformed. I will correct the plan and continue with the same audit evidence.',
                 'I’ll use that scenario and review the full audit across all available activity dates.',
                 '- I’ll use that scenario and conduct the requested **full audit** across all six areas, using all available activity dates.',
                 '11 proba erreal egiteko plana prestatuko dut.\n\n- '+('Proba-kasuaren azalpena. '*30)+'\n- Guztira 11 laguntzaile-dei izango dira.',
                 'Ara continuaré amb la comprovació.', 'Erreferentziak lortuko dut.'):
        assert announces_unfinished_work(text), text


def test_questions_options_and_finished_replies_are_not_nudged():
    for text in ('¿Voy a continuar con la importación?', 'He creado la base de conocimiento prueba.',
                 'Voy a continuar cuando me digas el nombre. ¿Qué nombre quieres darle?',
                 'Which dimensions should I analyse?\n- Participation\n- Learning\nI will use all available dates unless you specify a period.',
                 'Puedo seguir así:\n1. Continuar con la importación\n2. Otra cosa: dime', ''):
        assert not announces_unfinished_work(text), text


def test_catalan_first_person_future_announces_unfinished_work():
    """ANA-09: the Catalan reply ended on "Refaré el desament" after a failed report save and nobody acted."""
    for text in ('No he pogut desar l’informe: s’ha produït un error de format en el contingut enviat. El pla continua '
                 'actiu i l’assistent s’ha verificat correctament. Refaré el desament amb el format corregit.',
                 'El format no era correcte. Desaré l’informe ara.', 'Corregiré la llista de converses revisades.',
                 'Tornaré a provar el desament.', 'Guardaré l’informe i tancaré el pla.',
                 'Reintentaré l’ordre amb el JSON corregit.', 'Executaré el pla aprovat.',
                 'No he pogut desar l’informe, però refaré el desament.'):
        assert announces_unfinished_work(text), text


def test_catalan_other_persons_tenses_nouns_and_negations_are_not_nudged():
    for text in ('L’informe es desarà quan acabi el pla.', 'Desarem l’informe quan ho aprovis.',
                 'Refaràs el desament tu mateix des del quadre.', 'Ja vaig desar l’informe ahir.',
                 'He desat l’informe a l’assistent.', 'El desament ha fallat per un error de format.',
                 'La correcció de l’informe ja està feta.', 'No desaré res sense la teva aprovació.',
                 'No ho executaré fins que no ho confirmis.', 'No l’enviaré fins que ho revisis.',
                 'Desaré l’informe? Digues-me si el vols ara.',
                 # A negation anywhere earlier in the clause holds the step: the teacher asked to wait.
                 'No desaré ni enviaré res sense la teva aprovació.', 'No us ho enviaré fins que ho aprovis.',
                 "No t'enviaré l'informe fins que ho revisis.", 'Mai desaré res sense aprovació.',
                 'No lo guardaré hasta que lo apruebes.', 'No te lo enviaré sin tu aprobación.',
                 'No el desaré fins que l’aprovis i després l’enviaré.'):
        assert not announces_unfinished_work(text), text


def test_inventory_rows_carry_the_context_for_file_listing():
    rows = {r['name']: r for r in inventory(course())['modules']}
    assert rows['Week 2 Lesson 2 lecture notes']['contextid'] == 3410 + 5000


class Followup(unittest.IsolatedAsyncioTestCase):
    async def test_announced_step_is_taken_after_one_followup(self):
        for streaming in (False, True):
            with self.subTest(streaming=streaming):
                a, p, s = agent([message('Voy a continuar con esa comprobación.'),
                                 message('', [tool('lamb assistant get 42')]), message('Listo: el asistente 42 existe.')])
                a.required_skill = lambda *args: None
                answer = await turn(a, streaming, 'comprueba el asistente 42')
                assert s.execute.await_count == 1 and 'Listo' in answer
                # What the user saw first stays in the conversation; streaming also shows it inline.
                assert any(m.get('content') == 'Voy a continuar con esa comprobación.' for m in a.conversation)
                assert streaming is False or 'Voy a continuar' in answer

    async def test_no_followup_after_a_question_and_at_most_one_per_turn(self):
        a, p, s = agent([message('¿Qué nombre quieres darle?')])
        a.required_skill = lambda *args: None
        assert (await turn(a, False, 'crea una base')) == '¿Qué nombre quieres darle?'
        a, p, s = agent([message('Voy a continuar.'), message('Voy a continuar con eso.')])
        a.required_skill = lambda *args: None
        answer = await turn(a, False, 'sigue')
        assert s.execute.await_count == 0 and 'Voy a continuar con eso.' in answer
        assert sum('Voy a continuar' in (m.get('content') or '') for m in a.conversation if m['role'] == 'assistant') == 2
