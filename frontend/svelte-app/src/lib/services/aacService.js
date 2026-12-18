import { get } from 'svelte/store';
import { locale } from '$lib/i18n';
import { serveFrontendAction } from '$lib/services/frontendManage';
import { apiFetch, apiJson } from '$lib/services/apiClient';

/**
 * @typedef {Object} AacSession
 * @property {string} id
 * @property {number|null} assistant_id
 * @property {string} title
 * @property {string} status
 * @property {string} skill
 * @property {string} created_at
 * @property {string} updated_at
 * @property {Array<{role:string, content:string, tool_calls?:unknown}>} conversation
 * @property {string} [display_title]
 * @property {{ui_language?:string, response_language_policy?:{effective_language:string,requested_language:string,fallback_applied:boolean}, size_recovery?:string, continuation?:{source_id:string,references:SavedReference[]}}} [skill_info]
 * @property {string} [first_message]
 */

/**
 * List available AAC skills.
 * @returns {Promise<Array<{id: string, name: string, description: string, required_context: string[]}>>}
 */
export async function getSkills() {
	return apiJson('/aac/skills');
}

/**
 * List user's AAC sessions.
 * @returns {Promise<AacSession[]>}
 */
export async function getSessions() {
	const rows = await apiJson('/aac/sessions');
	// Both history views filter text and slice dates. An invalid reply must
	// reach their retry controls before a partially usable list is rendered.
	if (!Array.isArray(rows) || !rows.every(row =>
		typeof row?.id === 'string' && row.id.trim() !== '' &&
		[row.display_title, row.title, row.summary, row.created_at, row.updated_at].every(
			value => value == null || typeof value === 'string'
		)
	)) throw new TypeError('Invalid LEGATUS conversation list');
	return rows;
}

/**
 * Get a session with full conversation history.
 * @param {string} sessionId
 * @returns {Promise<AacSession>}
 */
export async function getSession(sessionId) {
	const session = await apiJson('/aac/sessions/' + encodeURIComponent(sessionId));
	// A genuine empty conversation is usable. A partial reply should never
	// become a welcome message for an existing conversation.
	if (!sessionId || session?.id !== sessionId || !Array.isArray(session.conversation) ||
		!session.conversation.every((/** @type {any} */ row) =>
			typeof row?.role === 'string' && typeof row.content === 'string'
		)) throw new TypeError('Invalid LEGATUS conversation');
	return session;
}

/** @typedef {{result_id:string, read_command:string, expires_at:number}} SavedReference */
/**
 * @typedef {Object} ContinuationReview
 * @property {string} revision
 * @property {string} source_id
 * @property {string} ui_language
 * @property {string} effective_language
 * @property {string} mode
 * @property {number|null} assistant_id
 * @property {string|null} learning_scenario_id
 * @property {number|null} scenario_revision
 * @property {string|null} chart_id
 * @property {boolean} pending_in_original
 * @property {boolean} had_workflow
 * @property {string[]} unavailable_selections
 * @property {number} unavailable_references
 * @property {SavedReference[]} references
 */

/** @param {string} id @param {AbortSignal} signal @returns {Promise<ContinuationReview>} */
export function previewContinuation(id, signal) {
	return apiJson(`/aac/sessions/${encodeURIComponent(id)}/continuation`, {signal, cache:'no-store'});
}

/** @param {string} id @param {string} revision @param {AbortSignal} signal
 * @returns {Promise<{id:string, source_id:string, created:boolean}>} */
export function confirmContinuation(id, revision, signal) {
	return apiJson(`/aac/sessions/${encodeURIComponent(id)}/continuation`, {
		method: 'POST', signal, body: JSON.stringify({revision})
	});
}

/**
 * Create a new AAC session, optionally with a skill.
 * @param {Object} params
 * @param {number} [params.assistantId]
 * @param {string} [params.skill]
 * @param {Object} [params.context]
 * @returns {Promise<AacSession>}
 */
export async function createSession({ assistantId, skill, context, learningScenarioId = null, moodleOnboarding = false, chartId = null } = {}) {
	/** @type {Object} */
	const body = { ui_language: get(locale) || "en", learning_scenario_id: learningScenarioId };
	if (moodleOnboarding) body.moodle_onboarding = true;
    if (chartId) body.chart_id = chartId;
	if (assistantId != null) body.assistant_id = assistantId;
	if (skill) {
		body.skill = skill;
		body.context = { ...context };
		if (assistantId != null) body.context.assistant_id = assistantId;
	}
	return apiJson('/aac/sessions', {
		method: 'POST',
		body: JSON.stringify(body),
	});
}

/**
 * Send a message to the AAC agent (non-streaming).
 * @param {string} sessionId
 * @param {string} message
 * @returns {Promise<{response: string, stats: Object}>}
 */
export async function sendMessage(sessionId, message) {
	return apiJson(`/aac/sessions/${sessionId}/message`, {
		method: 'POST',
		body: JSON.stringify({ message, ui_language: get(locale) || "en" }),
	});
}

/**
 * Send a message and stream the response via SSE.
 *
 * Pass `signal` from an `AbortController` so the caller (typically the
 * AAC terminal component) can cancel the stream on unmount. Without this
 * the underlying fetch + reader keeps running in the background after the
 * user navigates away — memory leak + ghost HTTP traffic. (#352)
 *
 * Routed through `apiFetch` so an expired token triggers global session
 * recovery instead of a generic "HTTP 401" surfaced to the user. (#352, M1)
 *
 * @param {string} sessionId
 * @param {string} message
 * @param {(chunk: string) => void} onChunk - called for each text chunk
 * @param {(stats: Object) => void} [onDone] - called when stream completes
 * @param {(error: string) => void} [onError] - called on error
 * @param {(status: Object) => void} [onStatus] - called for tool/status events
 * @param {AbortSignal} [signal] - abort signal to cancel the stream
 */
export async function sendMessageStream(sessionId, message, onChunk, onDone, onError, onStatus, signal, approval = null) {
    const frontendChannel = crypto.randomUUID();
    const frontendAbort = new AbortController();
    const abortFrontend = () => frontendAbort.abort();
    signal?.addEventListener('abort', abortFrontend, { once: true });
    const seenActions = new Set();
    try {
	let res;
	try {
		res = await apiFetch(`/aac/sessions/${sessionId}/message/stream`, {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({ message, frontend_channel: frontendChannel, ui_language: get(locale) || "en", ...(approval ? {approval} : {}) }),
			signal,
		});
	} catch (e) {
		// AbortError on unmount is expected; do not surface as an error.
		if (e?.name === 'AbortError') return;
		// Session-expired errors from apiFetch already triggered a redirect;
		// just exit quietly so we don't paint a duplicate error in the terminal.
		if (e instanceof Error && e.message.startsWith('Session expired')) return;
		throw e;
	}

	if (!res.ok) {
		const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
		if (onError) onError(err.detail || `HTTP ${res.status}`);
		return;
	}

	const reader = res.body?.getReader();
	if (!reader) { onError?.('Empty response stream'); return; }
	const decoder = new TextDecoder();
	let buffer = '';
	let completed = false;
	let failed = false;
	async function consume(line) {
		if (!line.startsWith('data:')) return;
		const payload = line.slice(5).trim();
		if (payload === '[DONE]') { completed = true; return; }
		let data;
		try { data = JSON.parse(payload); } catch (_) { return; }
        if (data.frontend_action && !seenActions.has(data.frontend_action.action_id)) {
            seenActions.add(data.frontend_action.action_id);
            await serveFrontendAction(sessionId, frontendChannel, data.frontend_action, frontendAbort.signal);
        }
		if (data.content) onChunk(data.content);
		if (data.status) onStatus?.(data);
		if (data.error) {
			failed = true;
			if (data.recovery === 'new_conversation' || data.recovery === 'shorter_answer') {
				onStatus?.({status:'size_recovery', recovery:data.recovery});
			}
			onError?.(data.error);
		}
		if (data.done) { completed = true; onDone?.(data.stats || {}); }
	}
	try {
		while (!completed) {
			if (signal?.aborted) return;
			const { done, value } = await reader.read();
			buffer += decoder.decode(value, { stream: !done });
			const lines = buffer.split('\n');
			buffer = lines.pop() || '';
			for (const line of lines) await consume(line);
			if (done) {
				if (buffer) await consume(buffer);
				if (!completed && !failed) onError?.('Response interrupted. Please try again.');
				break;
			}
		}
	} catch (e) {
		if (e?.name !== 'AbortError') throw e;
	} finally {
		try { await reader.cancel(); } catch (_) { /* already closed */ }
		reader.releaseLock();
	}
    } finally {
        frontendAbort.abort();
        signal?.removeEventListener('abort', abortFrontend);
    }

}

/**
 * Delete (archive) a session.
 * @param {string} sessionId
 * @returns {Promise<{success: boolean}>}
 */
export async function deleteSession(sessionId) {
	return apiJson(`/aac/sessions/${sessionId}`, { method: 'DELETE' });
}
