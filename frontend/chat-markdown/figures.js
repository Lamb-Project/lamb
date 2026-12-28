/** A document title inside Markdown. A backslash before a bracket would start a formula. @param {string} text */
const plain = text => text.replace(/[\\`*_<>#$!|~]/g, '\\$&').replace(/[[\]()]/g, sign => '&#' + sign.charCodeAt(0) + ';');

/**
 * An answer shows a figure of the course documents with a link such as ![A filter](figure:3fa9c21b77d0).
 * Give it an address and its source. Without an address, as while the answer arrives, the description stays.
 * @param {string} text
 * @param {{code:string,source:string}[]} [figures] those of the whole conversation
 * @param {(code: string) => string} [address]
 * @param {{code:string,source:string}[]} [documents] originals cited in this saved chat
 */
export function withFigures(text, figures = [], address, documents = []) {
	// A code is never a URL. Only citations saved with this conversation get a click handler.
	const known = new Map(documents.map(item => [item.code, item.source]));
	const citation = (code, label) => known.has(code) ? '[' + label + '](#lamb-document-' + code + ')' : label;
	text = text.replace(/!?\[([^\]\n]*)\]\(document:([0-9a-f]{12})\)/g, (_, label, code) => citation(code, label))
		.replace(/\bdocument:([0-9a-f]{12})\b/g, (_, code) => citation(code, plain(known.get(code) || '')))
		.replace(/\]\(document:[0-9a-f]{0,12}$/, ']');
	if (!address) text = text.replace(/!\[[^\]]*(?:\](?:\((?:f(?:i(?:g(?:u(?:r(?:e(?::[0-9a-f]{0,12})?)?)?)?)?)?)?)?)?$/, '');
	return text.replace(/!\[([^\]]*)\]\(figure:([0-9a-f]{12})\)/g, (_link, words, code) => {
		const figure = address && figures.find(known => known.code === code);
		return figure ? '![' + words + '](' + address(code) + ') (' + plain(figure.source) + ')' : '[' + words + ']';
	});
}

/**
 * Fetch only after a click, inside the authenticated frame. Moodle cookies can be partitioned
 * and Creator adds a session header. Only a PDF may open in a tab. Everything else downloads.
 * @param {HTMLElement} node
 * @param {{read:(code:string)=>Promise<Response>, unavailable:()=>void}} options
 */
export function documentLinks(node, options) {
	/** @param {MouseEvent} event */
	async function open(event) {
		const link = event.target instanceof Element && event.target.closest('a');
		const match = link && /^#lamb-document-([0-9a-f]{12})$/.exec(link.getAttribute('href') || '');
		if (!match) return;
		event.preventDefault();
		// Reserve the tab while the click still counts as a user gesture.
		const tab = window.open('about:blank', '_blank');
		if (tab) tab.opener = null;
		try {
			const response = await options.read(match[1]);
			const type = response.headers.get('content-type');
			if (!response.ok || (type !== 'application/pdf' && type !== 'application/octet-stream')) throw new Error();
			const url = URL.createObjectURL(await response.blob());
			setTimeout(() => URL.revokeObjectURL(url), 60000);
			if (tab && type === 'application/pdf') {
				const page = Number(response.headers.get('x-lamb-page')) || 1;
				tab.location.replace(url + '#page=' + page);
				return;
			}
			tab?.close();
			const file = document.createElement('a');
			const header = response.headers.get('content-disposition') || '';
			const encoded = /filename\*=UTF-8''([^;]+)/i.exec(header);
			file.download = encoded ? decodeURIComponent(encoded[1]) : /filename="([^"]+)"/.exec(header)?.[1] || 'document';
			file.href = url;
			file.click();
		} catch {
			tab?.close();
			options.unavailable();
		}
	}
	node.addEventListener('click', open);
	return () => node.removeEventListener('click', open);
}
