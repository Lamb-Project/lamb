<!-- The embedding model of the Knowledge Bases inside LAMB. -->
<script>
    import { _ } from '$lib/i18n';
    import { apiJson } from '$lib/services/apiClient';

    /** @typedef {{ chosen: { provider: string, model: string } | null, providers: Record<string, string> }} Setting */
    let { orgSlug = /** @type {string | null} */ (null) } = $props();
    const names = /** @type {Record<string, string>} */ ({ openai: 'OpenAI', ollama: 'Ollama' });
    let setting = $state(/** @type {Setting | null} */ (null));
    let provider = $state('');
    let model = $state('');
    let saving = $state(false);
    let saved = $state(false);
    let error = $state('');
    const path = $derived(`/admin/org-admin/settings/embeddings${orgSlug ? `?org=${encodeURIComponent(orgSlug)}` : ''}`);

    /** @param {Setting} found */
    function show(found) {
        setting = found;
        provider = found.chosen?.provider ?? Object.keys(found.providers)[0] ?? '';
        model = found.chosen?.model ?? found.providers[provider] ?? '';
    }

    /** @param {unknown} problem */
    const explain = (problem) => $_(`knowledge.problem.${problem instanceof Error ? problem.message : ''}`, { default: $_('knowledge.failed') });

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
            const found = await apiJson(wanted, { method: 'PUT', body: JSON.stringify({ provider, model }) });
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

<section aria-label={$_('knowledge.setting.title')} class="mb-6 rounded-lg bg-white p-6 shadow">
    <h3 class="text-lg font-medium text-gray-900">{$_('knowledge.setting.title')}</h3>
    <p class="mt-1 text-sm text-gray-600">{$_('knowledge.setting.help')}</p>
    {#if error}<p role="alert" class="mt-3 text-sm text-red-700">{error}</p>{/if}
    {#if setting && !Object.keys(setting.providers).length}
        <p class="mt-3 text-sm text-amber-800">{$_('knowledge.setting.none')}</p>
    {:else if setting}
        <form class="mt-4 flex flex-wrap items-end gap-4" onsubmit={save}>
            <label class="text-sm font-medium text-gray-700">{$_('knowledge.setting.provider')}
                <select bind:value={provider} disabled={saving} onchange={() => { model = setting?.providers[provider] ?? ''; }}
                    class="mt-1 block rounded-md border border-gray-300 bg-white px-3 py-2 text-sm">
                    {#each Object.keys(setting.providers) as name (name)}<option value={name}>{names[name]}</option>{/each}
                </select>
            </label>
            <label class="text-sm font-medium text-gray-700">{$_('knowledge.setting.model')}
                <input type="text" bind:value={model} maxlength="200" disabled={saving}
                    class="mt-1 block w-72 rounded-md border border-gray-300 px-3 py-2 text-sm" />
            </label>
            <button type="submit" disabled={saving} class="rounded-md bg-brand px-4 py-2 text-sm font-medium text-white hover:bg-brand-hover disabled:opacity-50">
                {$_(saving ? 'knowledge.setting.trying' : 'knowledge.setting.save')}
            </button>
            {#if saved}<span role="status" class="text-sm text-green-700">{$_('knowledge.setting.saved')}</span>{/if}
        </form>
    {/if}
</section>
