import test from 'node:test';
import assert from 'node:assert/strict';
import { languageForLaunch, applyLanguage, supportedLocales } from '../src/lib/language.js';

function deny() {
	throw new DOMException('Storage denied', 'SecurityError');
}

for (const language of supportedLocales) {
	test('a ' + language + ' launch can bypass a denied preference read', () => {
		assert.equal(languageForLaunch(language.toUpperCase(), deny), language);
		assert.equal(languageForLaunch(null, () => language), language);
		assert.equal(languageForLaunch('other', () => language), language);
	});

	test('a denied preference write still applies ' + language, () => {
		const choices = [];
		applyLanguage(language, value => choices.push(value), deny);
		assert.deepEqual(choices, [language]);
	});
}

test('bad or unavailable preferences use the default and cannot set arbitrary values', () => {
	assert.equal(languageForLaunch(null, deny), 'en');
	assert.equal(languageForLaunch('bogus', () => 'bogus'), 'en');
	assert.equal(languageForLaunch('', () => null), 'en');
	const set = [];
	applyLanguage('other', value => set.push(value), value => set.push(value));
	assert.deepEqual(set, []);
});

test('a writable browser remembers a valid selection', () => {
	const applied = [];
	const saved = [];
	applyLanguage('ca', v => applied.push(v), v => saved.push(v));
	assert.deepEqual(applied, ['ca']);
	assert.deepEqual(saved, ['ca']);
});
