import { describe, test, expect, vi } from 'vitest';
import { cleanup, render, waitFor, fireEvent } from '@testing-library/svelte';

import { init, register, waitLocale } from 'svelte-i18n';
register('en', () => import('$lib/locales/en.json'));
init({ fallbackLocale: 'en', initialLocale: 'en' });
const calls = { runs: 0 };
vi.mock('$lib/services/testService', () => ({
	getScenarios: vi.fn(async () => []),
	getRuns: vi.fn(async () => { calls.runs++; return []; }),
	getEvaluations: vi.fn(async () => []),
	inspectQuestion: vi.fn(), createScenario: vi.fn(), deleteScenario: vi.fn(), runTests: vi.fn(), evaluateRun: vi.fn()
}));
import { getScenarios, inspectQuestion, runTests } from '$lib/services/testService';
import { tick } from 'svelte';
import AssistantTests from './AssistantTests.svelte';

describe('AssistantTests', () => {
	test('reloads when LAMB LEGATUS changes this assistant’s tests, and only this one', async () => {
		await waitLocale('en');
		render(AssistantTests, { assistantId: 9 });
		await waitFor(() => expect(calls.runs).toBe(1));
		window.dispatchEvent(new CustomEvent('lamb-tests-changed', { detail: { assistantId: 12 } }));
		await new Promise((r) => setTimeout(r, 20));
		expect(calls.runs).toBe(1);
		window.dispatchEvent(new CustomEvent('lamb-tests-changed', { detail: { assistantId: 9 } }));
		await waitFor(() => expect(calls.runs).toBe(2));
	});
	test('keeps new scenarios when an older request fails last', async () => {
		cleanup();
		await waitLocale('en');
		const pending = Promise.withResolvers();
		vi.mocked(getScenarios).mockReturnValueOnce(pending.promise).mockResolvedValueOnce([]);
		const { container } = render(AssistantTests, { assistantId: 9 });
		window.dispatchEvent(new CustomEvent('lamb-tests-changed', { detail: { assistantId: 9 } }));
		await waitFor(() => expect(container.querySelector('[data-aac-tab="tests"]')).toBeTruthy());
		pending.reject(new Error('stale failure'));
		await tick();
		await tick();
		expect(container.textContent).not.toContain('stale failure');
		expect(container.querySelector('[data-aac-tab="tests"]')).toBeTruthy();
	});

	test('a shared teacher reads every turn and previews a question without any saved changes', async () => {
		cleanup();
		await waitLocale('en');
		vi.mocked(getScenarios).mockResolvedValueOnce([{
			id: 's1', title: 'Saved case', scenario_type: 'single_turn',
			messages: [{ role: 'user', content: 'First question' }, { role: 'assistant', content: 'Second turn' }]
		}]);
		vi.mocked(inspectQuestion).mockResolvedValueOnce([
			{ role: 'system', content: 'Use only course material.' },
			{ role: 'user', content: 'Question with <em>course context</em>' }
		]);
		const view = render(AssistantTests, { assistantId: 9, readOnly: true });
		expect(await view.findByText('Second turn')).toBeTruthy();
		expect(view.getByText('First question')).toBeTruthy();
		expect(view.container.querySelectorAll('table button')).toHaveLength(0);
		const details = view.container.querySelector('details');
		expect(details).toBeTruthy();
		if (!details) throw new Error('Missing prompt preview');
		details.open = true;
		await fireEvent.input(view.getByLabelText('Example question'), { target: { value: 'New question' } });
		await fireEvent.click(view.getByText('Show prepared messages'));
		expect(await view.findByText('Question with <em>course context</em>')).toBeTruthy();
		expect(view.getByText('Use only course material.')).toBeTruthy();
		expect(details.querySelector('em')).toBeNull();
		expect(inspectQuestion).toHaveBeenCalledWith(9, 'New question');
		expect(runTests).not.toHaveBeenCalled();
		await fireEvent.input(view.getByLabelText('Example question'), { target: { value: 'Changed' } });
		expect(view.queryByText('Use only course material.')).toBeNull();
	});
});
