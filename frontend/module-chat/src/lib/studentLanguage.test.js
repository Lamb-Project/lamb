import { expect, it } from 'vitest';
import { studentLanguage } from './i18n.js';

it.each([
	['ca_ES', 'es', ['en'], 'ca'],
	['es-ES', null, ['ca'], 'es'],
	['eu', 'ca', ['en'], 'eu'],
	['en-US', 'es', ['ca'], 'en'],
	['xx', 'eu', ['ca'], 'eu'],
	[null, null, ['de', 'ca-ES'], 'ca'],
	[null, null, ['eu-ES'], 'eu'],
	[null, null, ['xx'], 'en']
])('uses a supported launch, saved or browser language (%s %s %s)', (launch, saved, languages, expected) => {
	expect(studentLanguage(launch, saved, languages)).toBe(expected);
});
