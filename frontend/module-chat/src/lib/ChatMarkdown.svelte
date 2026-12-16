<script>
	import { tick } from 'svelte';
	import { renderMarkdownWithMath } from '@lamb/chat-markdown';
	import { _ } from './i18n.js';
	import { showDiagrams } from './diagrams.js';

	// sites: the outside sites whose pictures and video show (decisions 20 and 34); none given, as before.
	/** @type {{text?:string,streaming?:boolean,sites?:string[]}} */
	let { text = '', streaming = false, sites = undefined } = $props();
	/** @type {HTMLDivElement | undefined} */
	let root;
	// The renderer returns escaped text for a message it cannot render. This guard is for a failure
	// outside it: one message must never take the conversation down.
	let html = $derived.by(() => {
		const labels = { play: $_('studentChat.playVideo'), hidden: $_('studentChat.hiddenPicture', { values: { host: '{host}' } }) };
		try { return renderMarkdownWithMath(text, { video: !streaming, sites, labels }); }
		catch { return null; }
	});
	$effect(() => {
		const rendered = html;
		const labels = { diagram: $_('studentChat.diagram'), source: $_('studentChat.diagramSource'), error: $_('studentChat.diagramError') };
		if (streaming || !rendered?.includes('language-mermaid')) return;
		let current = true;
		tick().then(() => { if (current && root) showDiagrams(root, labels, () => current); });
		return () => { current = false; };
	});
	// A YouTube player loads only when the reader asks for it, from YouTube's cookie-free address.
	/** @param {MouseEvent} event */
	function play(event) {
		if (!(event.target instanceof Element)) return;
		const button = event.target.closest('button[data-youtube]');
		if (!(button instanceof HTMLButtonElement)) return;
		const id = button?.dataset.youtube;
		if (!button || !root?.contains(button) || !/^[A-Za-z0-9_-]{11}$/.test(id || '')) return;
		const frame = document.createElement('iframe');
		frame.src = 'https://www.youtube-nocookie.com/embed/' + id + '?autoplay=1';
		frame.title = button.textContent || '';
		frame.className = 'chat-youtube-frame';
		frame.allow = 'autoplay; encrypted-media; picture-in-picture; fullscreen';
		frame.allowFullscreen = true;
		frame.referrerPolicy = 'strict-origin';
		frame.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-presentation allow-popups');
		button.replaceWith(frame);
	}
	$effect(() => {
		const element = root;
		element?.addEventListener('click', play);
		return () => element?.removeEventListener('click', play);
	});
</script>

<div class="message-body" bind:this={root}>{#if html === null}<pre class="chat-markdown-fallback">{text}</pre>{:else}{@html html}{/if}</div>
