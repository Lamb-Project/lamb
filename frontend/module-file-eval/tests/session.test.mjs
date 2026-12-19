import assert from 'node:assert/strict';
import test from 'node:test';

function frame(t, view, ticket, storage = new Map()) {
	const url = 'https://campus.invalid/m/file-eval/grading?activity_id=72&view=' + view;
	const browser = {
		location: new URL(url + (ticket ? '#launch=' + ticket : '')),
		history: {
			state: { navigation: 1 },
			replaceState(state, title, href) {
				assert.equal(state.navigation, 1);
				assert.equal(href, url);
				browser.location = new URL(href);
			}
		},
		get sessionStorage() {
			if (!storage) throw new DOMException('Storage unavailable', 'SecurityError');
			return {
				getItem: name => storage.get(name),
				setItem: (name, value) => storage.set(name, value)
			};
		}
	};
	const requests = [];
	globalThis.window = browser;
	t.mock.method(globalThis, 'fetch', async (path, opts) => {
		assert.equal(browser.location.hash, '');
		assert(!path.includes('token=') && !path.includes('launch='));
		requests.push(path);
		if (path.endsWith('/session')) {
			assert.equal(opts.method, 'POST');
			assert.equal(opts.cache, 'no-store');
			assert.equal(opts.body.get('ticket'), ticket);
			assert.equal(opts.body.get('view'), view);
			return Response.json({ token: 'test-credential' });
		}
		assert.equal(opts.headers.Authorization, 'Bearer test-credential');
		if (opts.body instanceof FormData) assert(!opts.body.has('token'));
		return Response.json({ ok: true });
	});
	t.after(() => { delete globalThis.window; });
	return requests;
}

test('one exchange for parallel reads and subsequent upload and download with storage blocked', async t => {
	const calls = frame(t, 'one', 'hand-off', null);
	const api = await import('../src/lib/services/api.js');
	assert.equal(api.getActivityId(), '72');
	const path = '/activities/72/view';
	await Promise.all([api.apiFetch(path), api.apiFetch(path)]);
	await api.apiUpload('/activities/72/submissions', new FormData());
	await api.apiDownload('/submissions/my-file/download?activity_id=72');
	assert.equal(calls.filter(p => p.endsWith('/session')).length, 1);
	assert.equal(calls.length, 5);
	assert.equal(api.getToken(), 'test-credential');
});

test('a refresh reads just this view and a new view never inherits an earlier identity', async t => {
	const storage = new Map();
	const calls = frame(t, 'two', 'next-hand-off', storage);
	const live = await import('../src/lib/services/assessmentSession.js?first');
	assert.equal(await live.assessmentToken('/api'), 'test-credential');
	const reloaded = await import('../src/lib/services/assessmentSession.js?reload');
	assert.equal(await reloaded.assessmentToken('/api'), 'test-credential');
	window.location.search = '?activity_id=72&view=another';
	const other = await import('../src/lib/services/assessmentSession.js?other');
	assert.equal(await other.assessmentToken('/api'), '');
	assert.equal(calls.length, 1);
});
