// Match the student Turn.content limit in lamb/modules/chat/student.py.
// Textarea maxlength counts UTF-16 units and silently truncates long pastes.
// Count Unicode code points like the server, stopping at the first one over.
export const messageLimit = 16000;

/** @param {string} text */
export function messageTooLong(text) {
	if (text.length <= messageLimit) return false;
	let size = 0;
	for (let index = 0; index < text.length; index++) {
		if (++size > messageLimit) return true;
		if ((text.codePointAt(index) ?? 0) > 0xffff) index++;
	}
	return false;
}

/** Request correlation only. getRandomValues is also available on a classroom HTTP LAN.
 * @param {Pick<Crypto,'getRandomValues'> & Partial<Pick<Crypto,'randomUUID'>>} [source]
 */
export function turnId(source = globalThis.crypto) {
	if (typeof source?.randomUUID === 'function') return source.randomUUID();
	if (typeof source?.getRandomValues !== 'function') throw new Error('unavailable');
	const bytes = source.getRandomValues(new Uint8Array(16));
	bytes[6] = (bytes[6] & 15) | 64;
	bytes[8] = (bytes[8] & 63) | 128;
	const hex = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
	return [hex.slice(0,8), hex.slice(8,12), hex.slice(12,16), hex.slice(16,20), hex.slice(20)].join('-');
}

/**
 * The question is stored before the model is contacted. Only its corresponding
 * saved assistant reply can supersede an apparent network error.
 * @param {{id:string,role:string,interrupted?:boolean}[]} messages
 * @param {string} id
 */
export function savedTurn(messages, id) {
	const index = messages.findIndex(m => m.id === id && m.role === 'user');
	if (index === -1) return 'missing';
	const next = messages[index + 1];
	if (next?.role !== 'assistant') return 'unanswered';
	return next.interrupted ? 'interrupted' : 'complete';
}

/**
 * Bound the time to read the response body as well as the headers. Each stream
 * chunk renews its own idle timeout. Stop remains a distinct user action.
 * @template T
 * @param {number} ms
 * @param {(signal:AbortSignal, progress:()=>void)=>Promise<T>} run
 * @param {AbortSignal} [stop]
 */
async function bounded(ms, run, stop) {
	const timeout = new AbortController();
	const cancel = () => timeout.abort();
	let timer = setTimeout(cancel, ms);
	const renew = () => {
		clearTimeout(timer);
		timer = setTimeout(cancel, ms);
	};
	if (stop?.aborted) cancel();
	else stop?.addEventListener('abort', cancel, { once: true });
	try {
		return await run(timeout.signal, renew);
	} catch (error) {
		if (timeout.signal.aborted && !stop?.aborted) throw new Error('TimeoutError');
		throw error;
	} finally {
		stop?.removeEventListener('abort', cancel);
		clearTimeout(timer);
	}
}

/** @param {string | null} activity */
export function activityClient(activity) {
	if (!/^\d+$/.test(activity || '')) throw new Error('invalidActivity');
	const base = '/lamb/v1/modules/chat/student/' + activity;
	/** @param {string} path @param {string} [method] @param {unknown} [body] @param {AbortSignal} [signal] */
	async function request(path, method = 'GET', body, signal) {
		const response = await fetch(base + path, {
			method, signal, credentials: 'same-origin', cache: 'no-store',
			headers: body ? { 'Content-Type': 'application/json', 'X-Lamb-Chat': '1' } : {},
			body: body ? JSON.stringify(body) : undefined
		});
		if (!response.ok) throw await refused(response);
		return response;
	}
	/** @type {Record<number, string>} */
	const statuses = {401:'expired',403:'unavailable',404:'unavailable',409:'conflict',413:'tooLarge',415:'fileType',429:'rate'};
	/** @param {Response} response */
	async function refused(response) {
		let code = '';
		try {
			const detail = (await response.json())?.detail;
			code = detail === 'Image generation is not available' ? 'imageUnavailable' : detail?.code || '';
		} catch { code = ''; }
		return Object.assign(new Error(typeof code === 'string' && code ? code : statuses[response.status] || 'failed'),
			{ status: response.status });
	}
	return {
		/** @param {string} chat @param {string} file */
		attachment(chat, file) { return base + "/chats/" + chat + "/files/" + file; },
		/** @param {string} chat @param {string} code */
		figure(chat, code) { return base + "/chats/" + chat + "/figures/" + code; },
		/** @param {string} chat @param {string} code */
		document(chat, code) { return request('/chats/' + chat + '/documents/' + code); },
		/** @param {string} chat @param {File} file @param {{requestId:string,revision:number}} [receipt] */
		async upload(chat, file, receipt) {
			return bounded(120000, async signal => {
				const form = new FormData();
				form.append('file', file, file.name);
				const response = await fetch(base + '/chats/' + chat + '/files', {
					method: 'POST', signal, credentials: 'same-origin', cache: 'no-store', body: form,
					headers: { 'X-Lamb-Chat': '1',
						...(receipt ? { 'X-Lamb-Upload': receipt.requestId + ':' + receipt.revision } : {}) }
				});
				if (!response.ok) throw await refused(response);
				const result = await response.json();
				if (!result?.id) throw new Error('failed');
				return result;
			});
		},
		/** @param {{chat:string,requestId:string,revision:number}} receipt */
		async discard(receipt) {
			return bounded(20000, async signal => {
				const path = '/chats/' + receipt.chat + '/uploads/' + receipt.requestId + '?revision=' + receipt.revision;
				const response = await fetch(base + path, {
					method: 'DELETE', signal, credentials: 'same-origin', cache: 'no-store', headers: { 'X-Lamb-Chat': '1' }
				});
				if (!response.ok) throw await refused(response);
			});
		},
		/** @param {string} chat @param {string} file */
		async takeBack(chat, file) {
			return bounded(20000, async signal => {
				const response = await fetch(base + '/chats/' + chat + '/files/' + file, {
					method: 'DELETE', signal, credentials: 'same-origin', cache: 'no-store', headers: { 'X-Lamb-Chat': '1' }
				});
				if (!response.ok) throw await refused(response);
			});
		},
		/** @param {string} path @param {string} [method] @param {unknown} [body] */
		async json(path, method = 'GET', body) {
			return bounded(20000, async signal => {
				try {
					const response = await request(path, method, body, signal);
					return await response.json();
				} catch (error) {
					// An idle connection can close while fetching a saved conversation.
					// Retry only a read, once. A write may already have reached the server.
					const read = path === '/history' || /^\/chats\/[^/?#]+$/.test(path);
					if (!read || method !== 'GET' || body !== undefined || !(error instanceof TypeError)) throw error;
					return (await request(path, method, body, signal)).json();
				}
			});
		},
		/** @param {string} id @param {unknown} body @param {AbortSignal} signal @param {(text:string) => void} onText */
		async turn(id, body, signal, onText) {
			return bounded(300000, async (pending, progress) => {
				const response = await request('/chats/' + id + '/turn', 'POST', body, pending);
				if (!response.body) throw new Error('interrupted');
				const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
				let buffer = '';
				try {
					while (true) {
						const {done, value} = await reader.read();
						if (done) throw new Error('interrupted');
						progress();
						buffer += value;
						const lines = buffer.split('\n');
						buffer = lines.pop() ?? '';
						for (const line of lines) {
							if (!line.trim()) continue;
							const event = JSON.parse(line);
							if (event.error) throw new Error(['imageRejected', 'requestTooLong'].includes(event.error) ? event.error : 'interrupted');
							if (event.done) return;
							if (typeof event.delta === 'string') onText(event.delta);
						}
					}
				} finally { reader.releaseLock(); }
			}, signal);
		}
	};
}
