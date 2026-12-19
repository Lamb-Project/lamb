import { chatEvent } from './visionInput';

/** HTTP reads can split an event or even one character. Match the saved chat's completion rule. */
export async function* readReply(body: ReadableStream<Uint8Array>, signal: AbortSignal) {
    const reader = body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let finished = false;
    let interrupted = false;
    let text = false;
    let ended = false;
    try {
        while (!signal.aborted) {
            const { done, value } = await reader.read();
            if (done) {
                ended = true;
                buffer += decoder.decode();
                break;
            }
            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split('\n');
            buffer = lines.pop() || '';
            for (const line of lines) {
                if (!line.startsWith('data:')) continue;
                const data = line.slice(5).trim();
                if (data === '[DONE]') {
                    finished = true;
                    continue;
                }
                const event = chatEvent(data);
                if (!event) throw new Error('failed');
                const choice = event.choices?.[0];
                if (choice?.finish_reason != null) {
                    finished = true;
                    if (choice.finish_reason !== 'stop') interrupted = true;
                }
                const content = choice?.delta?.content;
                const delta = typeof content === 'string' ? content : '';
                if (delta.trim()) text = true;
                if (delta || event.chat_id) yield { delta, chatId: event.chat_id };
            }
        }
        if (!signal.aborted && (!finished || interrupted || !text || buffer.trim())) {
            throw new Error('failed');
        }
    } finally {
        if (!ended) await reader.cancel().catch(() => {});
        reader.releaseLock();
    }
}
