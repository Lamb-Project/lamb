let token = '';
/** @type {Promise<string> | undefined} */
let opening;

export function getToken() {
	return token;
}

export function getActivityId() {
	if (typeof window === 'undefined') return '';
	const id = new URLSearchParams(window.location.search).get('activity_id') || '';
	return /^\d+$/.test(id) ? id : '';
}

/**
 * The one-use ticket travels in the fragment only. Leave a non-secret view
 * identifier for refreshes. An embedded page can work without browser storage.
 * @param {string} base
 */
async function openSession(base) {
	const url = new URL(window.location.href);
	const ticket = new URLSearchParams(url.hash.slice(1)).get('launch');
	const view = url.searchParams.get('view');
	const activity = getActivityId();
	if (url.hash || url.searchParams.has('token')) {
		url.hash = '';
		url.searchParams.delete('token');
		window.history.replaceState(window.history.state, '', url.href);
	}
	if (!view || !activity) return '';
	const slot = 'lamb:assessment:' + activity + ':' + view;
	if (!ticket) {
		try {
			return window.sessionStorage.getItem(slot) || '';
		} catch {
			return '';
		}
	}
	const response = await fetch(base + '/activities/' + activity + '/session', {
		method: 'POST',
		cache: 'no-store',
		body: new URLSearchParams({ view, ticket })
	});
	if (!response.ok) return '';
	const value = (await response.json()).token;
	if (typeof value !== 'string' || !value) return '';
	try {
		window.sessionStorage.setItem(slot, value);
	} catch {
		// In blocked iframes the open page uses memory until the next LMS launch.
	}
	return value;
}

/** @param {string} base */
export async function assessmentToken(base) {
	opening ??= openSession(base);
	token = await opening;
	return token;
}
