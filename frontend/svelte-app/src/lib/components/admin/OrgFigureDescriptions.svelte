<!-- The model that may see the figures of the Library documents. None until an administrator chooses one. -->
<script>
    import { _ } from '$lib/i18n';
    import { apiJson } from '$lib/services/apiClient';

    /** @typedef {{ chosen: { provider: string, model: string, ready: boolean } | null, providers: Record<string, string[]> }} Setting */
    let { orgSlug = /** @type {string | null} */ (null) } = $props();
    const names = /** @type {Record<string, string>} */ ({ openai: 'OpenAI', ollama: 'Ollama' });
    let setting = $state(/** @type {Setting | null} */ (null));
    let provider = $state('');
    let model = $state('');
    let saving = $state(false);
    let saved = $state(false);
    let error = $state('');
    const list = $props.id();
    const path = $derived(`/admin/org-admin/settings/figure-descriptions${orgSlug ? `?org=${encodeURIComponent(orgSlug)}` : ''}`);

    /** @param {Setting} found */
    function show(found) {
        setting = found;
        provider = found.chosen?.provider ?? '';
        model = found.chosen?.model ?? '';
    }

    /** @param {unknown} problem */
    const explain = (problem) => $_(`figureDescriptions.problem.${problem instanceof Error ? problem.message : ''}`, { default: $_('figureDescriptions.failed') });

    $effect(() => {
        const wanted = path;
        setting = null;
        error = '';
        saved = false;
        apiJson(wanted).then((found) => { if (wanted === path) show(found); })
            .catch((problem) => { if (wanted === path) error = explain(problem); });
    });

    /** @param {SubmitEvent} event */
    async function save(event) {
        event.preventDefault();
        const wanted = path;
        saving = true;
        saved = false;
        error = '';
        try {
            const found = await apiJson(wanted, { method: 'PUT', body: JSON.stringify({ provider, model: provider ? model.trim() : '' }) });
            if (wanted !== path) return;
            show(found);
            saved = true;
        } catch (problem) {
            if (wanted === path) error = explain(problem);
        } finally {
            saving = false;
        }
    }
</script>

<section aria-label={$_('figureDescriptions.title')} class="mb-6 rounded-lg bg-white p-6 shadow">
    <h3 class="text-lg font-medium text-gray-900">{$_('figureDescriptions.title')}</h3>
    <p class="mt-1 text-sm text-gray-600">{$_('figureDescriptions.help')}</p>
    {#if error}<p role="alert" class="mt-3 text-sm text-red-700">{error}</p>{/if}
    {#if setting}
        {#if setting.chosen && !setting.chosen.ready}
            <p class="mt-3 text-sm text-amber-800">{$_('figureDescriptions.problem.not_configured')}</p>
        {/if}
        <form class="mt-4 flex flex-wrap items-end gap-4" onsubmit={save}>
            <label class="text-sm font-medium text-gray-700">{$_('knowledge.setting.provider')}
                <select bind:value={provider} disabled={saving} onchange={() => { model = ''; }}
                    class="mt-1 block rounded-md border border-gray-300 bg-white px-3 py-2 text-sm">
                    <option value="">{$_('figureDescriptions.none')}</option>
                    {#each new Set([...Object.keys(setting.providers), ...(setting.chosen ? [setting.chosen.provider] : [])]) as name (name)}
                        <option value={name}>{names[name]}</option>
                    {/each}
                </select>
            </label>
            {#if provider}
                <label class="text-sm font-medium text-gray-700">{$_('knowledge.setting.model')}
                    <input type="text" bind:value={model} {list} maxlength="200" required disabled={saving}
                        class="mt-1 block w-72 max-w-full rounded-md border border-gray-300 px-3 py-2 text-sm" />
                </label>
                <datalist id={list}>
                    {#each setting.providers[provider] ?? [] as name (name)}<option value={name}></option>{/each}
                </datalist>
            {/if}
            <button type="submit" disabled={saving} class="rounded-md bg-brand px-4 py-2 text-sm font-medium text-white hover:bg-brand-hover disabled:opacity-50">
                {$_(!saving ? 'common.save' : provider ? 'knowledge.setting.trying' : 'common.saving')}
            </button>
            {#if saved}<span role="status" class="text-sm text-green-700">{$_('knowledge.setting.saved')}</span>{/if}
        </form>
    {/if}
</section>
