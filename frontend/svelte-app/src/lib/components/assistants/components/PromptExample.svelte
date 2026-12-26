<!-- What the model receives for a sample question (#217). It is worked out here: no request, no saved change. -->
<script>
	import { _ } from '$lib/i18n';
	import { promptExample } from '../logic/promptExample.js';

	let { systemPrompt = '', promptTemplate = '', rag = 'no_rag', document = '' } = $props();
	/** @type {string | null} */
	let typed = $state(null);
	const question = $derived(typed ?? $_('promptExample.sample'));
	const shown = $derived(promptExample({ systemPrompt, promptTemplate, rag, document, question }));
	const colours = {
		teacher: 'border-gray-400 bg-gray-50',
		question: 'border-blue-500 bg-blue-50',
		passages: 'border-green-600 bg-green-50',
		document: 'border-amber-500 bg-amber-50',
		rubric: 'border-purple-500 bg-purple-50'
	};
</script>

<details class="rounded-md border border-gray-200 p-3 text-sm text-gray-900" data-testid="prompt-example">
	<summary class="cursor-pointer font-medium text-brand">{$_('promptExample.title')}</summary>
	<!-- The question is not part of the assistant. -->
	<div class="mt-3 space-y-3" role="group" aria-label={$_('promptExample.title')}>
		<p class="text-gray-600">{$_('promptExample.help')}</p>
		<div>
			<label for="example-question" class="block font-medium text-gray-700">{$_('promptExample.question')}</label>
			<input id="example-question" type="text" value={question}
				oninput={(event) => { event.stopPropagation(); typed = event.currentTarget.value; }}
				onchange={(event) => event.stopPropagation()}
				onkeydown={(event) => { if (event.key === 'Enter') event.preventDefault(); }}
				class="mt-1 block w-full rounded-md border border-gray-300 bg-white px-3 py-2" />
		</div>
		{#each ['system', 'user'] as message (message)}
			<section data-message={message} class="space-y-2">
				<h5 class="font-medium text-gray-700">{$_(`promptExample.${message}`)}</h5>
				{#each message === 'system' ? shown.system : shown.user as piece, index (index)}
					<div class="border-l-4 px-3 py-2 {colours[piece.kind]}" data-kind={piece.kind}>
						<div class="text-xs font-medium text-gray-600">{$_(`promptExample.kind.${piece.kind}`)}</div>
						<div class="max-h-48 overflow-y-auto whitespace-pre-wrap break-words">
							{#if piece.kind === 'document'}{$_('promptExample.whole', { values: { title: piece.text } })}
							{:else if piece.kind === 'passages'}{$_('promptExample.found')}
							{:else if piece.kind === 'rubric'}{$_('promptExample.rubric')}
							{:else}{piece.text}{/if}
						</div>
					</div>
				{:else}
					<p class="text-gray-600">{$_('promptExample.empty')}</p>
				{/each}
			</section>
		{/each}
	</div>
</details>
