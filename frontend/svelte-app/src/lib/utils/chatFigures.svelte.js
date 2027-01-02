import { apiFetch } from '$lib/services/apiClient';

/** The figures that the answers of the open test chat show (#652). They need the teacher's session, so the page reads them. */
export class ChatFigures {
    /** @type {{code: string, source: string, url: string}[]} */
    known = $state.raw([]);
    /** @type {{code: string, source: string}[]} */
    documents = $state.raw([]);
    #life = new AbortController();

    /** @param {string} code */
    address = (code) => this.known.find((figure) => figure.code === code)?.url || '';

    clear() {
        this.#life.abort();
        this.#life = new AbortController();
        for (const figure of this.known) URL.revokeObjectURL(figure.url);
        this.known = [];
        this.documents = [];
    }

    /**
     * After a new answer. A figure that does not open keeps its description.
     * @param {string} chatId
     */
    async read(chatId) {
        const { signal } = this.#life;
        try {
            const response = await apiFetch(`/chats/${chatId}?figures=true`, { signal });
            if (response.ok) await this.show(chatId, (await response.json()).messages, signal);
        } catch { /* The words are already there. */ }
    }

    /**
     * @param {string} chatId
     * @param {{figures?: {code: string, source: string}[] | null, documents?: {code: string, source: string}[] | null}[]} messages
     */
    async show(chatId, messages, signal = this.#life.signal) {
        if (signal.aborted) return;
        this.documents = messages.flatMap(message => message.documents || []);
        const wanted = new Map(messages.flatMap((message) => message.figures || []).map((figure) => [figure.code, figure]));
        await Promise.all([...wanted.values()].map(async (figure) => {
            if (this.address(figure.code)) return;
            try {
                const response = await apiFetch(`/chats/${chatId}/figures/${figure.code}`, { signal });
                const picture = response.ok && await response.blob();
                if (!picture || signal.aborted || this.address(figure.code)) return;
                this.known = [...this.known, { ...figure, url: URL.createObjectURL(picture) }];
            } catch { /* The words are already there. */ }
        }));
    }
}
