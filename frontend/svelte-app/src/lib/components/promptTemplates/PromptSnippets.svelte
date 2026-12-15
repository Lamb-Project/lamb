<script lang="ts">
    import { _ } from '$lib/i18n';

    let { value = $bindable(''), onchange }: { value?: string; onchange?: () => void } = $props();

    let selected = $state('language');
    const examples = $derived([
        { key: 'language', name: $_('promptSnippets.language'), text: $_('promptSnippets.languageText') },
        { key: 'paraphrase', name: $_('promptSnippets.paraphrase'), text: $_('promptSnippets.paraphraseText') },
        { key: 'evidence', name: $_('promptSnippets.evidence'), text: $_('promptSnippets.evidenceText') },
        { key: 'citations', name: $_('promptSnippets.citations'), text: $_('promptSnippets.citationsText') },
        { key: 'hint', name: $_('promptSnippets.hint'), text: $_('promptSnippets.hintText') },
        { key: 'feedback', name: $_('promptSnippets.feedback'), text: $_('promptSnippets.feedbackText') }
    ]);
    const instruction = $derived(examples.find(item => item.key === selected)?.text ?? '');
    const present = $derived(Boolean(instruction && value?.includes(instruction)));

    function appendInstruction() {
        if (!instruction || present) return;
        const prior = value || '';
        const separator = !prior || prior.endsWith('\n\n') ? '' : prior.endsWith('\n') ? '\n' : '\n\n';
        value = prior + separator + instruction;
        onchange?.();
    }
</script>

<details class="mt-2 text-sm text-gray-700" data-testid="prompt-snippets">
    <summary class="cursor-pointer font-medium text-brand hover:underline">
        {$_('promptSnippets.title')}
    </summary>
    <div class="mt-2 space-y-3 rounded-md border border-gray-200 bg-gray-50 p-3">
        <p>{$_('promptSnippets.explain')}</p>
        <label class="block">
            <span class="font-medium">{$_('promptSnippets.choose')}</span>
            <select class="mt-1 block w-full rounded-md border-gray-300 bg-white text-sm" bind:value={selected}>
                {#each examples as example (example.key)}
                    <option value={example.key}>{example.name}</option>
                {/each}
            </select>
        </label>
        <p class="rounded bg-white p-3 text-gray-900" aria-live="polite" data-testid="snippet-preview">{instruction}</p>
        <button type="button" class="rounded-md border border-brand bg-white px-3 py-2 text-sm font-medium text-brand hover:bg-gray-100 disabled:cursor-default disabled:border-gray-300 disabled:text-gray-600"
            onclick={appendInstruction} disabled={!instruction || present}>
            {present ? $_('promptSnippets.added') : $_('promptSnippets.add')}
        </button>
        <p class="text-xs text-gray-600">{$_('promptSnippets.caution')}</p>
    </div>
</details>
