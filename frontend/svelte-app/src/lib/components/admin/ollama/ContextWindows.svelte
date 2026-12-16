<script lang="ts">
    import { _ } from '$lib/i18n';
    import type { ChoiceList } from './windows';

    let { choices, busy, change }: {
        choices: ChoiceList;
        busy: boolean;
        change: (name: string, value: string) => void;
    } = $props();
</script>

<fieldset class="mt-6 min-w-0 space-y-3 rounded-lg border p-4" disabled={busy}>
    <legend class="px-1 text-lg font-semibold">{$_('ollamaWindows.title')}</legend>
    <p id="ollama-limit-help" class="text-sm text-gray-600">
        {$_('ollamaWindows.help', { values: { tokens: choices.fallback } })}
    </p>
    {#each choices.rows as row, index (row.name)}
        <div class="grid min-w-0 items-center gap-1 sm:grid-cols-[1fr_10rem] sm:gap-4">
            <label for={'ollama-window-' + index} class="min-w-0 break-all text-sm font-medium">
                {row.name}
                {#if !row.active}
                    <span class="block text-xs font-normal text-gray-500">{$_('ollamaWindows.inactive')}</span>
                {/if}
            </label>
            <input id={'ollama-window-' + index} class="w-full rounded-md border border-gray-300 p-2 text-sm"
                type="text" inputmode="numeric" placeholder={String(choices.fallback)}
                aria-invalid={row.invalid}
                aria-describedby={row.invalid ? 'ollama-limit-help ollama-limit-error' : 'ollama-limit-help'}
                value={row.input} oninput={(e) => change(row.name, e.currentTarget.value)} />
        </div>
    {/each}
    {#if choices.invalid}
        <p id="ollama-limit-error" role="alert" class="text-sm text-red-700">{$_('ollamaWindows.invalid')}</p>
    {/if}
</fieldset>
