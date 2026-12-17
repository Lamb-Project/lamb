import { afterEach, beforeEach, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, cleanup, within, waitFor } from '@testing-library/svelte';
import { addMessages, init, locale } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import es from '$lib/locales/es.json';
import ca from '$lib/locales/ca.json';
import eu from '$lib/locales/eu.json';
import AssistantTests from './AssistantTests.svelte';

const service = vi.hoisted(() => ({
    getScenarios: vi.fn(), createScenario: vi.fn(), deleteScenario: vi.fn(),
    runTests: vi.fn(), getRuns: vi.fn(), evaluateRun: vi.fn(), getEvaluations: vi.fn()
}));
vi.mock('$lib/services/testService', () => service);
const languages = {en, es, ca, eu};
for (const [language, messages] of Object.entries(languages)) addMessages(language, messages);
init({ initialLocale: 'en', fallbackLocale: 'en' });

const scenario = {
    id:'case-17', title:'Seminari d’agost', scenario_type:'multi_turn',
    messages:[{role:'user', content:'Explica el creixement.'}]
};
const run = {
    id:'run-18', scenario_id:scenario.id, token_usage:{total_tokens:12}, model_used:'teacher-model',
    input_messages:scenario.messages, response:'Creix cap a la llum.', elapsed_ms:345
};
const notes = 'Falta un exemple.';
/** @param {string} name */
const button = name => screen.getByRole('button', {name});

beforeEach(() => {
    service.getScenarios.mockResolvedValue([scenario]);
    service.getRuns.mockResolvedValue([run]);
    service.getEvaluations.mockResolvedValue([]);
});
afterEach(() => {
    cleanup();
    for (const mock of Object.values(service)) mock.mockReset();
});

for (const [language, messages] of Object.entries(languages)) {
    const words = messages.assistantTestCases;
    it('uses the selected language for testing, feedback and deletion in ' + language, async () => {
        expect(Object.keys(words).sort()).toEqual(Object.keys(en.assistantTestCases).sort());
        await locale.set(language);
        const onLaunchSkill = vi.fn();
        render(AssistantTests, {assistantId:9, onLaunchSkill});
        await screen.findByRole('columnheader', {name:words.caseType});
        expect(screen.getByText(words.multi)).toBeTruthy();
        expect(screen.getByText(scenario.messages[0].content)).toBeTruthy();
        expect(button('▶ ' + words.run)).toHaveAttribute('title', words.runTitle);
        expect(button('🔍 ' + words.debug)).toHaveAttribute('title', words.debugTitle);
        await fireEvent.click(button('🤖 ' + words.withAgent));
        expect(onLaunchSkill).toHaveBeenCalledWith('test-and-evaluate');
        await fireEvent.click(button('🔍 ' + words.debug));
        expect(service.runTests).toHaveBeenCalledWith(9, {scenarioId:scenario.id, bypass:true});
        await screen.findByText(run.model_used);
        await fireEvent.click(screen.getByText(run.model_used));
        expect(screen.getByText(words.response + ':')).toBeTruthy();
        expect(screen.getByText(run.response)).toBeTruthy();
        await fireEvent.click(button(words.evaluate));
        expect(screen.getByRole('heading', {name:words.evaluationTitle})).toBeTruthy();
        const dialog = within(screen.getByRole('dialog'));
        const submit = dialog.getByRole('button', {name:words.submit});
        expect(submit).toBeDisabled();
        await fireEvent.click(dialog.getByRole('button', {name:'🤔 ' + words.mixed}));
        await fireEvent.input(dialog.getByPlaceholderText(words.notesPlaceholder), {target:{value:notes}});
        service.getEvaluations.mockResolvedValue([{test_run_id:run.id, verdict:'mixed', notes}]);
        await fireEvent.click(submit);
        expect(service.evaluateRun).toHaveBeenCalledWith(9, run.id, {verdict:'mixed', notes});
        await screen.findByText(words.notes + ': ' + notes);
        expect(screen.getByText('🤔 ' + words.mixed)).toBeTruthy();
        await fireEvent.click(button(words.delete + ' ' + scenario.title));
        await screen.findByText(words.confirmDelete);
        expect(button(messages.common.delete)).toBeTruthy();
        await fireEvent.click(button(messages.common.cancel));
        expect(service.deleteScenario).not.toHaveBeenCalled();
    });
}

it('switches languages with an unsaved case and submits the same API fields', async () => {
    await locale.set('en');
    render(AssistantTests, {assistantId:9});
    await fireEvent.click(await screen.findByRole('button', {name:'+ ' + en.assistantTestCases.add}));
    const title = screen.getByPlaceholderText(en.assistantTestCases.titlePrompt);
    await fireEvent.input(title, {target:{value:scenario.title}});
    await fireEvent.input(screen.getByPlaceholderText(en.assistantTestCases.messagePrompt),
        {target:{value:scenario.messages[0].content}});
    await fireEvent.change(screen.getByRole('combobox'), {target:{value:'adversarial'}});
    await locale.set('eu');
    const words = eu.assistantTestCases;
    expect(screen.getByPlaceholderText(words.titlePrompt)).toHaveValue(scenario.title);
    expect(screen.getByRole('combobox', {name:words.caseType})).toHaveValue('adversarial');
    expect(screen.getByRole('option', {name:words.adversarial})).toBeTruthy();
    await fireEvent.input(screen.getByPlaceholderText(words.expected), {target:{value:notes}});
    await fireEvent.click(button(words.saveCase));
    await waitFor(() => expect(service.createScenario).toHaveBeenCalledWith(9, {
        title:scenario.title, message:scenario.messages[0].content,
        scenario_type:'adversarial', expected_behavior:notes
    }));
});

it('relabels a running test without resending the request', async () => {
    let finish = () => {};
    service.runTests.mockReturnValueOnce(new Promise(resolve => { finish = () => resolve([]); }));
    await locale.set('es');
    render(AssistantTests, {assistantId:9});
    await fireEvent.click(await screen.findByRole('button', {name:'▶ ' + es.assistantTestCases.runAll}));
    await locale.set('ca');
    const pending = screen.getAllByRole('button', {name:'⏳ ' + ca.assistantTestCases.running});
    expect(pending).toHaveLength(2);
    pending.forEach(el => expect(el).toBeDisabled());
    finish();
    await screen.findByRole('button', {name:'▶ ' + ca.assistantTestCases.runAll});
    expect(service.runTests).toHaveBeenCalledOnce();
    expect(service.runTests).toHaveBeenCalledWith(9, {bypass:false});
});
