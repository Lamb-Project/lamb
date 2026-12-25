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

test('reads a name that looks like a header parameter', () => {
	const name = "x;filename*=UTF-8''other.pdf;y.pdf";
	const header = `attachment; filename="${name}"; filename*=UTF-8''${encodeURIComponent(name)}`;
	assert.equal(downloadName(header), name);
	assert.equal(downloadName(`attachment; filename="${name}"`), name);
	assert.equal(downloadName('attachment; filename=plain.pdf; size=3'), 'plain.pdf');
});

test('a damaged or missing name still gives the download a name', () => {
	assert.equal(downloadName(`attachment; filename="essay.pdf"; filename*=UTF-8''%E2%80`), 'essay.pdf');
	assert.equal(downloadName('attachment', ''), 'download');
	assert.equal(downloadName(null, null), 'download');
});
