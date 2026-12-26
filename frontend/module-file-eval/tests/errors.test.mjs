import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { assessmentMessage } from '../src/lib/services/assessmentMessage.js';
import { buildApiError } from '../src/lib/services/api.js';

const scenarios = [
	[409, {code:'assessment_closed',message:'Deadline'}, 'closed'],
	[409, {code:'grade_changed',message:'Another teacher'}, 'gradeChanged'],
	[413, {code:'pdf_too_large',message:'Size'}, 'tooLarge'],
	[401, 'Missing token', 'expired'],
	[403, 'Activity access is no longer available', 'launch'],
	[400, 'Only PDF files can be submitted. Save your document as PDF and upload it again.', 'pdfOnly'],
	[400, 'Only the original uploader can replace this submission.', 'leaderOnly'],
	[400, 'No evaluator configured for this activity', 'noEvaluator'],
	[404, 'File not found on disk', 'missingFile'],
	[503, 'Synthetic service diagnostic', 'unavailable']
];

for (const language of ['en', 'es', 'ca', 'eu']) {
	test('assessment failures have actionable messages in ' + language, async () => {
		const catalog = JSON.parse(readFileSync(new URL('../src/lib/locales/' + language + '.json', import.meta.url))).fileEval.interface;
		const translate = id => catalog[id.split('.').at(-1)];
		for (const [status, detail, name] of scenarios) {
			const error = await buildApiError(new Response(JSON.stringify({ detail }), { status }));
			const text = assessmentMessage(error, translate);
			assert.ok(text?.length > 8, name);
			assert.equal(text, catalog[name]);
		}
		assert.equal(assessmentMessage(new SyntaxError(), translate), catalog.unexpected);
		assert.equal(assessmentMessage(new TypeError(), translate), catalog.offline);
		assert.equal(assessmentMessage(new Error('Invalid grading view'), translate), catalog.invalidView);
		assert.equal(assessmentMessage(new Error('Invalid submission view'), translate), catalog.invalidView);
	});
}

test('ignores a proxy response body and retains domain error codes', async () => {
	const proxy = await buildApiError(new Response('<html>internal error</html>', { status: 413 }));
	assert.equal(assessmentMessage(proxy, id => id), 'fileEval.interface.unexpected');
	const detail = { code:'group_full', message:'No more members' };
	const domain = await buildApiError(new Response(JSON.stringify({ detail }), { status: 400 }));
	assert.equal(domain.code, detail.code);
	assert.equal(domain.message, detail.message);
});
