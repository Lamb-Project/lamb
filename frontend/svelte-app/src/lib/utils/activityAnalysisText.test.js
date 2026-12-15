import { describe, expect, it } from 'vitest';
import { analysisText } from './activityAnalysisText';

describe('activity-analysis vocabulary', () => {
	it.each(['en', 'es', 'ca', 'eu'])('keeps current and imported sources labelled in %s', (code) => {
		const labels = analysisText(code);
		expect(Object.keys(labels).sort()).toEqual(Object.keys(analysisText('en')).sort());
		for (const value of Object.values(labels)) expect(value.trim()).not.toBe('');
		expect(labels.owi).toBe(labels.activity);
		expect(labels.activity).not.toBe(labels.lamb_internal);
		expect(labels.missingChats).not.toBe(labels.truncatedChats);
		expect(labels.available).not.toBe(labels.unavailable);
	});
	it('uses English when the locale is unavailable', () => {
		for (const language of [null, undefined, 'zz']) expect(analysisText(language)).toEqual(analysisText('en'));
	});
});
