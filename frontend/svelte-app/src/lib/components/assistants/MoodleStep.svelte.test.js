import { beforeAll, expect, it } from 'vitest';
import { render, screen } from '@testing-library/svelte';
import { addMessages, init, locale } from 'svelte-i18n';
import MoodleStep from './MoodleStep.svelte';

const languages = ['en', 'es', 'ca', 'eu'];
beforeAll(async () => {
	for (const code of languages) addMessages(code, (await import(`../../locales/${code}.json`)).default);
	init({ fallbackLocale: 'en', initialLocale: 'en' });
});

const assistant = { id: 42, name: '7_tutor', oauth_consumer_name: '7_tutor', published: true };

it.each(languages)('explains the course step in %s and names the assistant', async (code) => {
	await locale.set(code);
	render(MoodleStep, { props: { assistant, serverUrl: 'https://lamb.example' } });
	const panel = screen.getByTestId('moodle-step');
	expect(panel.querySelectorAll('ol li')).toHaveLength(3);
	expect(panel).toHaveTextContent('7_tutor');
	expect(panel).not.toHaveTextContent('assistants.detail');
	expect(panel).not.toHaveTextContent('lti_users');
	expect(screen.queryByTestId('older-link')).toBeNull();
});

it.each(languages)('keeps the older connection details in %s where a course link uses them', async (code) => {
	await locale.set(code);
	render(MoodleStep, { props: { assistant: { ...assistant, older_lti_link: true }, serverUrl: 'https://lamb.example' } });
	const older = screen.getByTestId('older-link');
	expect(older).not.toHaveAttribute('open');
	expect(older).toHaveTextContent('https://lamb.example/lamb/v1/lti_users/lti');
	expect(older).toHaveTextContent('7_tutor');
	expect(older).not.toHaveTextContent('assistants.detail');
});
