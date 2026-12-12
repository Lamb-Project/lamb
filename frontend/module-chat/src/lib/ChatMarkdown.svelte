<script>
	import { tick } from 'svelte';
	import { renderMarkdownWithMath } from '@lamb/chat-markdown';
	import { _ } from './i18n.js';
	import { showDiagrams } from './diagrams.js';

	let { text = '', streaming = false } = $props();
	let root;
	let html = $derived(renderMarkdownWithMath(text, { video: !streaming }));
	$effect(() => {
		const rendered = html;
		const labels = { diagram: $_('studentChat.diagram'), source: $_('studentChat.diagramSource'), error: $_('studentChat.diagramError') };
		if (streaming || !rendered.includes('language-mermaid')) return;
		let current = true;
		tick().then(() => { if (current) showDiagrams(root, labels, () => current); });
		return () => { current = false; };
	});
</script>

<div class="message-body" bind:this={root}>{@html html}</div>
