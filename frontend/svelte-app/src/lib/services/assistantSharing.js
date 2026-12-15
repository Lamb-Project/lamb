import { apiFetch } from './apiClient.js';

const root = '/lamb/assistant-sharing';

/** @typedef {{user_id: number, user_email: string, user_name: string, shared_by_name: string}} Grant */
/** @typedef {{email: string, name: string}} Recipient */

/** @param {unknown} value */
function address(value) {
	if (typeof value !== 'string' || !value.trim()) throw new Error('incomplete');
	return value;
}

/** @param {any} rows @returns {Grant[]} */
function grants(rows) {
	if (!Array.isArray(rows)) throw new Error('incomplete');
	const ids = new Set();
	const emails = new Set();
	for (const row of rows) {
		const email = address(row?.user_email);
		if (!Number.isSafeInteger(row.user_id) || row.user_id <= 0 ||
			ids.has(row.user_id) || emails.has(email)) throw new Error('incomplete');
		ids.add(row.user_id);
		emails.add(email);
	}
	return rows;
}

/** @param {Recipient} a @param {Recipient} b */
export function byName(a, b) {
	return a.name.localeCompare(b.name) || a.email.localeCompare(b.email);
}

/**
 * The directory excludes its viewer and may omit existing recipients. Only
 * the actual grants say which people have access, even for an administrator.
 * @param {Grant[]} current @param {Recipient[]} directory
 */
export function splitRecipients(current, directory) {
	if (!Array.isArray(directory)) throw new Error('incomplete');
	const shared = grants(current).map(row => ({
		email: row.user_email,
		name: String(row.user_name || row.user_email)
	})).sort(byName);
	const occupied = new Set(shared.map(person => person.email));
	/** @type {Recipient[]} */
	const available = [];
	for (const row of directory) {
		const email = address(row?.email);
		if (occupied.has(email)) continue;
		occupied.add(email);
		available.push({ email, name: String(row.name || email) });
	}
	return { shared, available: available.sort(byName), expected: current.map(row => row.user_id) };
}

/** @param {string} path @param {string} token @param {AbortSignal} signal @param {object} [data] */
async function request(path, token, signal, data) {
	const res = await apiFetch(root + path, {
		token, signal, cache: 'no-store',
		...(data ? { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) } : {})
	});
	if (res.status === 409) throw new Error('conflict');
	if (res.status === 403) throw new Error('forbidden');
	if (!res.ok) throw new Error('unavailable');
	return res.json();
}

/** @param {string} token @param {AbortSignal} signal */
export async function permission(token, signal) {
	const data = await request('/check-permission', token, signal);
	if (typeof data?.can_share !== 'boolean') throw new Error('incomplete');
	return data.can_share;
}

/** @param {number|string} id @param {string} token @param {AbortSignal} signal */
export async function readShares(id, token, signal) {
	return grants(await request('/shares/' + id, token, signal));
}

/** @param {number|string} id @param {string} token @param {AbortSignal} signal */
export async function readEditor(id, token, signal) {
	const [current, directory] = await Promise.all([
		readShares(id, token, signal), request('/organization-users', token, signal)
	]);
	return { ...splitRecipients(current, directory), current };
}

/**
 * @param {number|string} id @param {string} token @param {AbortSignal} signal
 * @param {Recipient[]} chosen @param {number[]} expected
 */
export async function saveShares(id, token, signal, chosen, expected) {
	const emails = chosen.map(user => user.email);
	const saved = grants(await request('/shares/' + id, token, signal, {
		user_emails: emails, expected_user_ids: expected
	}));
	const wanted = new Set(emails);
	if (saved.length !== wanted.size || !saved.every(row => wanted.has(row.user_email))) {
		throw new Error('conflict');
	}
	return saved;
}
