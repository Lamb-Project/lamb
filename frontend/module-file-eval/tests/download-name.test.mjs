import assert from 'node:assert/strict';
import test from 'node:test';
import { downloadName } from '../src/lib/services/downloadName.js';

test('keeps the exact name of a submitted file', () => {
	const header = `attachment; filename="l_assaig.pdf"; filename*=UTF-8''l%E2%80%99assaig.pdf`;
	assert.equal(downloadName(header), 'l’assaig.pdf');
	assert.equal(downloadName('attachment; filename="essay.pdf"'), 'essay.pdf');
	assert.equal(downloadName('', 'saved.pdf'), 'saved.pdf');
	assert.equal(downloadName(null), 'download');
});
