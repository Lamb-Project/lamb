// Markdown has no standard video node. Accept direct video links, image-style embeds,
// and standalone HTML video elements. All other raw HTML is shown as text by the caller.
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

function htmlVideo(markup, media = null) {
	if (!/^\s*<video[\s>]/i.test(markup)) return;
	const template = document.createElement('template');
	template.innerHTML = markup.trim();
	const player = template.content.firstElementChild;
	if (player?.localName !== 'video' || template.content.childElementCount !== 1) return;
	// A player keeps its sources and nothing else. A comment or another element stays visible as text.
	if (player.querySelector(':not(source)') || document.createTreeWalker(template.content, 128).nextNode()) return;
	const sources = [player, ...player.querySelectorAll(':scope > source')]
		.map(el => mediaUrl(el.getAttribute('src'), false)).filter(src => src && (!media || media.allowed(src)));
	if (sources.length) return video(sources, player.getAttribute('aria-label') || player.title);
}

// Outside sites (access design of 13 December 2026, decisions 20 and 34): pictures and video
// show only from the site's list and the organization's additions; YouTube plays on a click,
// from its cookie-free address. Without a list, nothing changes.
const YOUTUBE_ID = /^[A-Za-z0-9_-]{11}$/;
const YOUTUBE_SITES = ['youtube.com', 'youtu.be', 'youtube-nocookie.com'];

export function youtubeId(value) {
	try {
		const url = new URL(value);
		if (!['http:', 'https:'].includes(url.protocol)) return null;
		const host = url.hostname.toLowerCase().replace(/^(?:www|m)\./, '');
		let id = null;
		if (host === 'youtu.be') id = url.pathname.slice(1).split('/')[0];
		else if (host === 'youtube.com' || host === 'youtube-nocookie.com') {
			if (url.pathname === '/watch') id = url.searchParams.get('v');
			else id = url.pathname.match(/^\/(?:embed|shorts|live)\/([^/]+)/)?.[1] || null;
		}
		return id && YOUTUBE_ID.test(id) ? id : null;
	} catch { return null; }
}

export function mediaPolicy(sites, labels) {
	if (!Array.isArray(sites)) return null;
	const list = sites.map(site => String(site).toLowerCase());
	const allowed = (value) => {
		try {
			const url = new URL(value, document.baseURI);
			if (url.protocol === 'data:' || url.origin === new URL(document.baseURI).origin) return true;
			const host = url.hostname.toLowerCase();
			return url.protocol === 'https:' && list.some(site => host === site || host.endsWith('.' + site));
		} catch { return false; }
	};
	const host = (value) => { try { return new URL(value, document.baseURI).hostname; } catch { return ''; } };
	return { allowed, host, youtube: list.some(site => YOUTUBE_SITES.includes(site)),
		labels: { hidden: 'Picture from {host}, not shown here', play: 'Play the video from YouTube', ...(labels || {}) } };
}

function youtube(id, label, labels) {
	const address = 'https://www.youtube.com/watch?v=' + id;
	return { type: 'element', tagName: 'figure', properties: { className: ['chat-youtube'] }, children: [
		{ type: 'element', tagName: 'button', properties: { type: 'button', className: ['chat-youtube-play'], dataYoutube: id },
			children: [{ type: 'text', value: labels.play }] },
		{ type: 'element', tagName: 'figcaption', properties: {}, children: [
			{ type: 'element', tagName: 'a', properties: { href: address }, children: [{ type: 'text', value: label || address }] }] }
	] };
}

export function hiddenPicture(node, media) {
	const host = media.host(node.url) || node.url;
	return { type: 'element', tagName: 'a', properties: { href: node.url, className: ['chat-hidden-picture'] },
		children: [{ type: 'text', value: media.labels.hidden.replace('{host}', host) + (node.alt ? ': ' + node.alt : '') }] };
}

export function videoHandlers(defaults, media = null) {
	const opened = new WeakSet();
	return {
		paragraph(state, node) {
			const item = node.children.length === 1 && node.children[0];
			if (item && ['link','image'].includes(item.type)) {
				const label = item.alt || item.children?.map(child => child.value || '').join('');
				const src = mediaUrl(item.url);
				if (src && (!media || media.allowed(src))) return video([src], label);
				const id = media?.youtube && youtubeId(item.url);
				if (id) return youtube(id, label, media.labels);
			}
			// CommonMark can tokenize a video and its source into separate inline HTML nodes.
			if (node.children[0]?.type === 'html' && node.children.every(child => ['html','text'].includes(child.type))) {
				const [tags, text] = ['html','text'].map(type =>
					node.children.filter(child => child.type === type).map(child => child.value).join('').trim());
				const player = htmlVideo(tags, media);
				// Text written inside or next to the element went to the model, so the reader sees it too.
				if (player) return text ? [player, { type: 'element', tagName: 'p', properties: {}, children: [{ type: 'text', value: text }] }] : player;
			}
			return defaults.paragraph(state, node);
		},
		html(_state, node, parent) {
			const player = htmlVideo(node.value, media);
			if (player) opened.add(parent);
			// The end tag of a player that opened inside a line of text belongs to that player.
			return player || (/^<\/video\s*>$/i.test(node.value) && opened.delete(parent) ? [] : undefined);
		}
	};
}
