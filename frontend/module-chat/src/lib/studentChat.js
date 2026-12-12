export function activityClient(activity) {
	if (!/^\d+$/.test(activity || '')) throw new Error('invalidActivity');
	const base = '/lamb/v1/modules/chat/student/' + activity;
	async function request(path, method = 'GET', body, signal) {
		const response = await fetch(base + path, {
			method, signal, credentials: 'same-origin', cache: 'no-store',
			headers: body ? { 'Content-Type': 'application/json', 'X-Lamb-Chat': '1' } : {},
			body: body ? JSON.stringify(body) : undefined
		});
		if (!response.ok) {
			const error = new Error(({401:'expired',403:'unavailable',404:'unavailable',409:'conflict',429:'rate'})[response.status] || 'failed');
			throw error;
		}
		return response;
	}
	return {
		attachment(chat, file) { return base + "/chats/" + chat + "/files/" + file; },
		async json(path, method, body) { return (await request(path, method, body)).json(); },
		async turn(id, body, signal, onText) {
			const response = await request('/chats/' + id + '/turn', 'POST', body, signal);
			const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
			let buffer = '';
			try {
				while (true) {
					const {done, value} = await reader.read();
					if (done) throw new Error('interrupted');
					buffer += value;
					const lines = buffer.split('\n');
					buffer = lines.pop();
					for (const line of lines) {
						if (!line.trim()) continue;
						const event = JSON.parse(line);
						if (event.done) return;
						if (typeof event.delta === 'string') onText(event.delta);
					}
				}
			} finally { reader.releaseLock(); }
		}
	};
}
