<script lang="ts">
    import { _ } from '$lib/i18n';
    import { imageSettings, modelList, type ImageSettings } from '$lib/services/imageSettings';

    let { orgSlug = null, changed }: { orgSlug?: string | null; changed: () => void } = $props();
    let enabled = $state(false);
    let hasKey = $state(false);
    let defaultAccess = $state(false);
    let key = $state('');
    let remove = $state(false);
    let text = $state('');
    let primary = $state('');
    let ready = $state(false);
    let saving = $state(false);
    let saved = $state(false);
    let error = $state('');
    let retry = $state(0);
    let request: AbortController;
    const models = $derived(modelList(text));

    function fill(settings: ImageSettings) {
        enabled = settings.enabled;
        hasKey = settings.has_key;
        defaultAccess = settings.allow_by_default;
        text = settings.models.join('\n');
        primary = settings.default_model;
        key = '';
        remove = false;
        ready = true;
    }

    $effect(() => {
        retry;
        const controller = request = new AbortController();
        const {signal} = controller;
        ready = saving = saved = false;
        error = key = text = primary = '';
        enabled = hasKey = defaultAccess = remove = false;
        imageSettings(orgSlug, signal)
            .then(data => { if (!signal.aborted) fill(data); })
            .catch(() => { if (!signal.aborted) error = 'failed'; });
        return () => { controller.abort(); key = ''; };
    });

    async function save(event: SubmitEvent) {
        event.preventDefault();
        if (!ready || saving) return;
        const {signal} = request;
        saved = false;
        saving = true;
        error = '';
        try {
            const result = await imageSettings(orgSlug, signal, {
                enabled, models, default_model: models.includes(primary) ? primary : '',
                api_key: key, clear_key: remove, allow_by_default: defaultAccess
            });
            if (signal.aborted) return;
            fill(result);
            saved = true;
            changed();
        } catch (reason) {
            if (signal.aborted) return;
            error = reason instanceof Error && ['invalidModel','chooseDefault','needKey','invalidKey','disableBeforeClear'].includes(reason.message)
                ? reason.message : 'failed';
        } finally {
            if (!signal.aborted) { saving = false; key = ''; }
        }
    }
</script>

<section aria-labelledby="gemini-title" class="bg-white shadow rounded-lg mt-6 p-5 space-y-3" data-testid="image-settings">
    <h3 id="gemini-title" class="text-lg font-medium text-gray-900">{$_('imageSettings.title')}</h3>
    <p class="text-sm text-gray-600">{$_('imageSettings.intro')}</p>
    {#if ready}
        <form onsubmit={save} oninput={() => { saved = false; error = ''; }}>
            <fieldset disabled={saving} class="min-w-0 space-y-4 text-sm">
                <label class="flex items-center gap-2 font-medium">
                    <input type="checkbox" bind:checked={enabled} disabled={remove}/>
                    {$_('imageSettings.enabled')}
                </label>
                <label class="flex items-center gap-2 font-medium">
                    <input type="checkbox" bind:checked={defaultAccess}/>
                    {$_('imageAccess.default')}
                </label>
                <p class="text-gray-600">{$_('imageAccess.hint')}</p>
                <label class="block">
                    <span class="font-medium">{$_('imageSettings.key')}</span>
                    <input type="password" bind:value={key} autocomplete="new-password" spellcheck="false"
                        disabled={remove} class="block mt-1 border rounded p-2 w-full" aria-describedby="image-key-state"/>
                </label>
                <p id="image-key-state" class="text-gray-600">{$_(hasKey ? 'imageSettings.keySaved' : 'imageSettings.noKey')}</p>
                {#if hasKey && !enabled}
                    <label class="flex items-center gap-2">
                        <input type="checkbox" bind:checked={remove} disabled={!!key.trim()}/>
                        {$_('imageSettings.clear')}
                    </label>
                {/if}
                <div class="grid sm:grid-cols-2 gap-3">
                    <label class="block min-w-0">
                        <span class="font-medium">{$_('imageSettings.models')}</span>
                        <textarea rows="3" bind:value={text} class="mt-1 border rounded p-2 w-full" spellcheck="false"></textarea>
                    </label>
                    <label class="block min-w-0">
                        <span class="font-medium">{$_('imageSettings.primary')}</span>
                        <select bind:value={primary} class="block mt-1 border rounded p-2 w-full">
                            <option value="">{$_('imageSettings.choose')}</option>
                            {#each models as name (name)}
                                <option value={name}>{name}</option>
                            {/each}
                        </select>
                    </label>
                </div>
                <button type="submit" class="bg-[#2271b3] text-white rounded px-4 py-2 disabled:opacity-50">{$_('imageSettings.save')}</button>
            </fieldset>
        </form>
    {:else if !error}
        <p role="status">{$_('imageSettings.loading')}</p>
    {/if}
    {#if saved}<p role="status" class="text-green-800">{$_('imageSettings.saved')}</p>{/if}
    {#if error}
        <p role="alert" class="text-red-700">{$_('imageSettings.' + error)}</p>
        {#if !ready}<button class="underline" onclick={() => retry++}>{$_('imageSettings.retry')}</button>{/if}
    {/if}
</section>
