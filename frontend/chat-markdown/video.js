// Markdown has no standard video node. Accept direct video links, image-style embeds,
// and standalone HTML video elements while leaving all other raw HTML disabled.
const formats = /\.(?:mp4|webm|ogv|ogg|m4v)$/i;

function mediaUrl(value, requireExtension = true) {
	if (!value) return null;
	try {
		const url = new URL(value, document.baseURI);
		return ['http:', 'https:'].includes(url.protocol) && (!requireExtension || formats.test(url.pathname))
			? url.href : null;
	} catch { return null; }
}

function video(sources, label) {
	const player = { type: 'element', tagName: 'video', properties: {
		controls: true, playsInline: true, preload: 'metadata', ...(label ? { ariaLabel: label } : {})
	}, children: sources.map(src => ({ type: 'element', tagName: 'source', properties: { src }, children: [] })) };
	if (!label) return player;
	return { type: 'element', tagName: 'figure', properties: { className: ['chat-video'] }, children: [
		player, { type: 'element', tagName: 'figcaption', properties: {}, children: [{ type: 'text', value: label }] }
	] };
}

function htmlVideo(markup) {
	if (!/^\s*<video[\s>]/i.test(markup)) return;
	const template = document.createElement('template');
	template.innerHTML = markup.trim();
	const player = template.content.firstElementChild;
	if (player?.localName !== 'video' || template.content.childElementCount !== 1) return;
	const sources = [player, ...player.querySelectorAll(':scope > source')]
		.map(el => mediaUrl(el.getAttribute('src'), false)).filter(Boolean);
	if (sources.length) return video(sources, player.getAttribute('aria-label') || player.title);
}

export function videoHandlers(defaults) {
	return {
		paragraph(state, node) {
			const item = node.children.length === 1 && node.children[0];
			if (item && ['link','image'].includes(item.type)) {
				const src = mediaUrl(item.url);
				if (src) return video([src], item.alt || item.children?.map(child => child.value || '').join(''));
			}
			// CommonMark can tokenize a video and its source into separate inline HTML nodes.
			if (node.children[0]?.type === 'html' && node.children.every(child =>
				child.type === 'html' || (child.type === 'text' && !child.value.trim()))) {
				const player = htmlVideo(node.children.map(child => child.value).join(''));
				if (player) return player;
			}
			return defaults.paragraph(state, node);
		},
		html(_state, node) { return htmlVideo(node.value); }
	};
}
